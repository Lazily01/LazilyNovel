"""伏笔状态互通：蓝图存计划，图谱存正文抽取/作者判定的事实。

蓝图的埋收章号是计划，旧版滚动曾仅凭章号把 status 标为 resolved。
因此蓝图 resolved 不能反过来证明正文已回收；写作锚点须以图谱为准。
作者在图谱追踪面板手动修改状态时，仍回写蓝图供规划页参考。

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


def reconcile_with_blueprint(
    story_id: int, foreshadowing: list[dict], *, chapter_end: int | None = None,
) -> list[dict]:
    """兼容现有调用点；不再把蓝图规划状态冒充正文事实。"""
    return foreshadowing


def sync_status_to_blueprint(
    story_id: int,
    fs_name: str,
    graph_status: str,
    *,
    foreshadow_id: str | None = None,
) -> bool:
    """写时回写：图谱手动状态同步到蓝图对应条目。返回是否发生了更新。

    - paid_off → resolved（回收事实成立，蓝图收账）
    - pending  → live（作者明确把已收改回已埋时，也要同步撤销蓝图的已收状态）
    图谱覆盖层已先保存；蓝图写失败时须显式报告部分成功，不能假装两边一致。
    """
    bp_status = _GRAPH_TO_BP.get(graph_status)
    if bp_status is None:
        return False
    # 图谱手动状态接口沿用 uuid 参数；建书契约 ID 以 fs_ 开头，可直接作为
    # 蓝图身份匹配，不需要再猜名称。
    if not foreshadow_id and str(fs_name or "").startswith("fs_"):
        foreshadow_id = str(fs_name)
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
                same_identity = bool(
                    foreshadow_id
                    and str(entry.get("foreshadow_id") or "") == foreshadow_id
                )
                # 旧图谱/旧前端只传名称；新链路优先用计划伏笔 ID。
                if not same_identity and not _names_match(entry.get("seed"), fs_name):
                    continue
                if entry.get("status") == bp_status:
                    continue
                entry["status"] = bp_status
                changed = True
            if changed and bp is not None:
                update_story_blueprint_inplace(
                    db, story_id, bp, base_version=int(bp.get("version") or 0),
                )
                db.commit()
            return changed
        finally:
            db.close()
    except Exception as exc:
        logger.warning("伏笔状态回写蓝图失败 story=%s name=%s: %s", story_id, fs_name, exc)
        from app.exceptions import Conflict, StorageError

        detail = {
            "partial_sync": True,
            "graph_status_saved": True,
            "blueprint_synced": False,
        }
        if isinstance(exc, Conflict):
            raise Conflict(
                "伏笔事实状态已保存，但蓝图同时被修改；请刷新蓝图后核对并重试",
                detail={**exc.detail, **detail, "blueprint_sync": "conflict"},
            ) from exc
        raise StorageError(
            "伏笔事实状态已保存，但蓝图同步失败；请刷新后核对并重试",
            detail={**detail, "blueprint_sync": "failed"},
        ) from exc
