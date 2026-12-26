"""蓝图持久化：单一事实源 analysis_results(analysis_type="story_blueprint")。"""
from __future__ import annotations

import json
from copy import deepcopy

from sqlalchemy.orm import Session

from app.core.logging import get_logger

from ._schema import normalize_blueprint

logger = get_logger("services.blueprint.store")


# ─── 蓝图持久化：单一事实源存 analysis_results(analysis_type="story_blueprint") ──
# 写作锚点优先读蓝图、图谱事实做最小集配菜；卷末抽取回填蓝图进度。
BLUEPRINT_TYPE = "story_blueprint"


def plan_signature(blueprint: dict | None) -> str:
    """只忽略从正文派生的游标与窗口；作者的限制、目标、人物和章节必须一致。"""
    data = normalize_blueprint(deepcopy(blueprint or {}))
    data.pop("version", None)
    data.pop("_debug", None)
    progress = data.setdefault("progress", {})
    for key in ("written_chapters", "latest_chapter", "next_chapter", "recent_chapters",
                "current_volume", "current_act", "next_entry"):
        progress.pop(key, None)
    data.setdefault("spec", {}).pop("planned_chapters", None)
    return json.dumps(data, sort_keys=True, ensure_ascii=False)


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
    # 无条件的后台写也必须参与同一行的版本串行化，否则它会绕过前端的条件保存。
    # populate_existing 避免本 Session 之前读过的旧 payload 留在 identity map。
    latest = (
        query.order_by(AnalysisResult.id.desc())
        .populate_existing()
        .with_for_update()
        .first()
    )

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


def update_story_blueprint_inplace(
    db: Session, story_id: int, blueprint: dict, *, base_version: int | None = None,
) -> None:
    """滚动/伏笔回写走统一版本入口；旧快照可用 base_version 防覆盖。"""
    save_story_blueprint(db, story_id, blueprint, base_version=base_version)
