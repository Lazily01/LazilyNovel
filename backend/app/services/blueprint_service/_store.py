"""蓝图持久化：单一事实源 analysis_results(analysis_type="story_blueprint")。"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.core.logging import get_logger

from ._schema import normalize_blueprint

logger = get_logger("services.blueprint.store")


# ─── 蓝图持久化：单一事实源存 analysis_results(analysis_type="story_blueprint") ──
# 写作锚点优先读蓝图、图谱事实做最小集配菜；卷末抽取回填蓝图进度。
BLUEPRINT_TYPE = "story_blueprint"


def get_story_blueprint(db: Session, story_id: int) -> dict | None:
    """读最新创作蓝图，无则 None。"""

    from app.models.analysis_result import AnalysisResult

    row = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == BLUEPRINT_TYPE,
        )
        .order_by(AnalysisResult.id.desc())
        .first()
    )
    if not row or not row.payload:
        return None
    try:
        data = json.loads(row.payload)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    # 读取时归一契约形态（long 旧数据 acts[].chapters -> volumes，DB 不迁移）
    out = normalize_blueprint(data)

    # 读时投影「节拍」：蓝图契约里的 beats 字段一直没被填过（实际节拍表在
    # craft_docs(kind="beats")，见 _sync.beats_from_markdown 的注释）。
    # **无条件覆盖**：craft_docs 是源 —— 这样即使某处把投影结果写回蓝图，
    # 下次读仍会刷新，不会把旧节拍固化进去。craft_docs 没有内容时保留原值。
    from ._sync import beats_from_craft_doc

    projection = beats_from_craft_doc(db, story_id)
    if projection:
        out["beats"] = projection

    return out


def save_story_blueprint(
    db: Session, story_id: int, blueprint: dict, *, base_version: int | None = None
) -> int:
    """保存创作蓝图：更新当前最新行（单行原地，version 递增）。

    旧实现每次新增版本行——并发写（生成/补全/滚动）各请求基于不同旧基线
    整行覆盖，会互相丢字段（实测：第32章 story 被并发保存清掉）。
    单行更新 + 调用方事务内 get-latest，消除版本竞态；version 仍递增供锚点判断。

    base_version = 作者编辑器回传的「我编辑的是哪一版」。给了就先对本行加锁再比对，
    不匹配抛 Conflict（409，一个字都不写）——规划页手里那版过期时停手，而不是把
    AI 滚动/补全刚落进去的字段整行顶掉。不给 = 无条件覆盖（服务端自己生成/补全/
    滚动/导入都走这条，与旧行为一致）。

    返回落库后的新 version，供调用方回给客户端当下一轮 base_version。
    """

    from app.exceptions import Conflict
    from app.models.analysis_result import AnalysisResult

    query = db.query(AnalysisResult).filter(
        AnalysisResult.story_id == story_id,
        AnalysisResult.analysis_type == BLUEPRINT_TYPE,
    )
    if base_version is not None:
        # 条件更新必须串行：并发的两个条件写若都读到同一旧版本，会各自 +1 后覆盖，
        # 冲突检测就形同虚设（后到者该拿到 409）。SQLite 忽略 FOR UPDATE，
        # 它本来就是库级写锁，语义等价。
        query = query.with_for_update()
    latest = query.order_by(AnalysisResult.id.desc()).first()

    prev_version = 0
    if latest:
        try:
            prev_version = int((json.loads(latest.payload) or {}).get("version") or 0)
        except (json.JSONDecodeError, TypeError, ValueError):
            prev_version = 0
    if base_version is not None and base_version != prev_version:
        raise Conflict(
            "蓝图已在别处被更新，本地这一版没有保存",
            detail={"current_version": prev_version},
        )
    blueprint["version"] = prev_version + 1

    if latest:
        latest.summary = str(blueprint.get("premise") or "创作蓝图")[:80]
        latest.payload = json.dumps(blueprint, ensure_ascii=False)
    else:
        db.add(
            AnalysisResult(
                story_id=story_id,
                analysis_type=BLUEPRINT_TYPE,
                summary=str(blueprint.get("premise") or "创作蓝图")[:80],
                payload=json.dumps(blueprint, ensure_ascii=False),
            )
        )
    db.flush()
    return blueprint["version"]


def update_story_blueprint_inplace(db: Session, story_id: int, blueprint: dict) -> None:
    """原地更新最新蓝图版本（roll 等高频滚动用，不堆版本历史）。"""

    from app.models.analysis_result import AnalysisResult

    row = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == BLUEPRINT_TYPE,
        )
        .order_by(AnalysisResult.id.desc())
        .first()
    )
    if row is None:
        save_story_blueprint(db, story_id, blueprint)
        return
    row.payload = json.dumps(blueprint, ensure_ascii=False)
    row.summary = str(blueprint.get("premise") or "创作蓝图")[:80]
