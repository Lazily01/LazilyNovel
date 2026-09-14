"""伏笔状态单一事实源：图谱手动状态 ↔ 蓝图伏笔账本互通。

两个存储各司其职：蓝图存作者规划（seed/埋收章/payoff），图谱存 AI 抽取事实；
但「已埋/已收」状态两边必须一致，否则写作锚点会同时注入两套矛盾的伏笔清单
（作者在蓝图标了已收，图谱还按未收提醒；或在追踪面板手动收了，蓝图不动）。

互通策略：
- 读时对账（reconcile_with_blueprint）：聚合图谱伏笔时，蓝图里已标 resolved
  的条目即使图谱还是 pending，也按已收呈现——写路径（anchors/面板/开写状态卡）
  无需各自处理。
- 写时回写（sync_status_to_blueprint）：作者在追踪面板手动改状态时，同步更新
  蓝图对应条目，蓝图状态不再落后。

匹配规则：名称互相包含（蓝图 seed 是作者短语、图谱 name 是抽取短语，无 ID 关联），
两边都去掉标点空白后比较；太短的串（<4 字）不做包含判断防误匹配。
"""
from __future__ import annotations

from app.core.logging import get_logger

logger = get_logger("services.foreshadow_sync")

# 图谱状态 → 蓝图状态。dropped 不映射：蓝图契约没有「已弃」。
_GRAPH_TO_BP = {"paid_off": "resolved", "pending": "live"}


def _normalize_name(text: str | None) -> str:
    import re

    return re.sub(r"[，。！？、；：\s\n,.!?;:'\"(){}\[\]【】《》“”‘’]", "", text or "")


def _names_match(seed: str | None, name: str | None) -> bool:
    a, b = _normalize_name(seed), _normalize_name(name)
    if not a or not b:
        return False
    if len(a) < 4 or len(b) < 4:
        return a == b
    return a in b or b in a


def load_blueprint_foreshadowing(story_id: int) -> list[dict]:
    """读蓝图伏笔账本（同步短会话；读不到/异常返回空，绝不阻塞调用方）。"""
    try:
        from shared.database import SessionLocal

        from app.services.blueprint_service import get_story_blueprint

        db = SessionLocal()
        try:
            bp = get_story_blueprint(db, story_id)
            return list((bp or {}).get("foreshadowing") or [])
        finally:
            db.close()
    except Exception as exc:
        logger.warning("读蓝图伏笔失败 story=%s: %s", story_id, exc)
        return []


def reconcile_with_blueprint(story_id: int, foreshadowing: list[dict]) -> list[dict]:
    """读时对账：蓝图已 resolved 的伏笔，图谱侧按已收（paid_off）呈现。

    只把 pending 提升为 paid_off，不反向覆盖（作者手动「未收」判定优先于蓝图）。
    """
    resolved_seeds = [
        f.get("seed") or ""
        for f in load_blueprint_foreshadowing(story_id)
        if (f.get("status") or "") == "resolved"
    ]
    if not resolved_seeds:
        return foreshadowing
    for item in foreshadowing:
        if item.get("latest_status") != "pending":
            continue
        if any(_names_match(seed, item.get("name")) for seed in resolved_seeds):
            item["latest_status"] = "paid_off"
            attrs = item.get("attributes")
            if isinstance(attrs, dict):
                attrs["status"] = "paid_off"
    return foreshadowing


def sync_status_to_blueprint(story_id: int, fs_name: str, graph_status: str) -> bool:
    """写时回写：图谱手动状态同步到蓝图对应条目。返回是否发生了更新。

    - paid_off → resolved（回收事实成立，蓝图收账）
    - pending  → live（已埋事实成立；不降级 resolved，作者手动回收不因改回被撤销）
    """
    bp_status = _GRAPH_TO_BP.get(graph_status)
    if bp_status is None:
        return False
    try:
        from shared.database import SessionLocal

        from app.services.blueprint_service import (
            get_story_blueprint,
            update_story_blueprint_inplace,
        )

        db = SessionLocal()
        try:
            bp = get_story_blueprint(db, story_id)
            entries = (bp or {}).get("foreshadowing") or []
            changed = False
            for entry in entries:
                if not _names_match(entry.get("seed"), fs_name):
                    continue
                if entry.get("status") == bp_status:
                    continue
                # 回写只升级：pending→live 不覆盖 resolved；resolved→resolved 跳过
                if entry.get("status") == "resolved" and bp_status != "resolved":
                    continue
                entry["status"] = bp_status
                changed = True
            if changed and bp is not None:
                update_story_blueprint_inplace(db, story_id, bp)
                db.commit()
            return changed
        finally:
            db.close()
    except Exception as exc:
        logger.warning("伏笔状态回写蓝图失败 story=%s name=%s: %s", story_id, fs_name, exc)
        return False
