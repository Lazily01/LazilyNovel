"""设定冲突检测：LLM 一致性检查（统一入口，替代旧的规则检测）。

按章节 / 全书 / 区间三种范围，同一套 LLM 检查。
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from fastapi import APIRouter
from shared.exceptions import NotFound
from pydantic import BaseModel

from src.db import chapter_store, novel_store
from src.services.consistency_service import check_chapter_consistency, load_world_state

router = APIRouter(prefix="/novels/{novel_id}/conflicts", tags=["conflicts"])


class ConflictCheckRequest(BaseModel):
    chapter_start: int | None = None
    chapter_end: int | None = None


@router.post("/check")
async def run_conflict_check(novel_id: str, body: ConflictCheckRequest | None = None):
    """对章节范围跑 LLM 一致性检查，返回发现的冲突。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    chapters = await chapter_store.list_chapters(novel_id)
    if not chapters:
        return _empty_result()

    start = body.chapter_start if body and body.chapter_start else 1
    # novel 是 dict（novel_store.get_novel 返回），不是 ORM 对象。
    # 兜底到已查出的最大章节号，避免 total_chapters 为空时再炸。
    default_end = novel.get("total_chapters") or max(ch["chapter_num"] for ch in chapters)
    end = body.chapter_end if body and body.chapter_end else default_end

    conflicts: list[dict] = []
    unverified: list[dict] = []
    checked: list[int] = []
    for ch in chapters:
        num = ch["chapter_num"]
        if num < start or num > end:
            continue
        content = await chapter_store.get_chapter_content(novel_id, num)
        text = (content or {}).get("content", "") or ""
        world_state = await load_world_state(novel_id, chapter_end=num - 1, focus_text=text)
        findings = await check_chapter_consistency(text, world_state=world_state)
        checked.append(num)
        for f in findings:
            item = {
                "type": "consistency",
                "severity": {"high": "严重", "medium": "一般", "low": "提示"}.get(f.get("severity", ""), "提示"),
                "description": f"{f.get('sentence', '')}：{f.get('issue', '')}",
                "chapters": [num],
                "entity": f.get("evidence", "") or "",
                "details": {
                    "sentence": f.get("sentence", ""),
                    "issue": f.get("issue", ""),
                    "evidence": f.get("evidence", ""),
                    "verification_note": f.get("verification_note", ""),
                },
            }
            if f.get("status") == "confirmed":
                conflicts.append(item)
            else:
                item["severity"] = "待核"
                unverified.append(item)

    result = _result(conflicts, checked)
    result["unverified"] = unverified
    result["unverified_total"] = len(unverified)
    return result


@router.get("")
async def get_conflicts(novel_id: str):
    """兼容旧前端：返回空结果，实际检查走 POST /check。"""
    return _empty_result()


def _empty_result() -> dict:
    return {
        "conflicts": [],
        "total": 0,
        "severity_counts": {"严重": 0, "一般": 0, "提示": 0},
        "type_counts": {},
        "checked_chapters": [],
        "unverified": [],
        "unverified_total": 0,
    }


def _result(conflicts: list[dict], checked: list[int]) -> dict:
    severity_counts = {"严重": 0, "一般": 0, "提示": 0}
    for c in conflicts:
        severity_counts[c.get("severity", "")] = severity_counts.get(c.get("severity", ""), 0) + 1
    return {
        "conflicts": conflicts,
        "total": len(conflicts),
        "severity_counts": severity_counts,
        "type_counts": {"consistency": len(conflicts)},
        "checked_chapters": checked,
    }
