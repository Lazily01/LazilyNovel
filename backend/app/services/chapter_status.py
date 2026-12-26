"""区分空白、需要作者确认的占位稿与可用于续写的正文。绝不把草稿当作可覆盖的空章。"""
from __future__ import annotations

import re
from typing import Literal

from sqlalchemy.orm import Session

from app.models.analysis_result import AnalysisResult
from shared.plain_text import html_to_plain

Status = Literal["empty", "draft", "written"]
CONFIRMED = "chapter_confirmed_text"


def content_status(html: str | None) -> Status:
    text = html_to_plain(html).strip()
    if not text:
        return "empty"
    if text in {"（空）", "-", "无"} or re.fullmatch(r"\d{1,10}", text):
        return "draft"
    return "written"


def chapter_statuses(db: Session, rows) -> dict[int, Status]:
    """同一作品的一批章节，只有疑似占位稿才查作者对这一版的确认。"""
    statuses: dict[int, Status] = {}
    candidates = {}
    for row in rows:
        n = row.chapter_number
        statuses[n] = content_status(row.novel_content)
        if statuses[n] == "draft" and getattr(row, "id", None) is not None:
            candidates[row.id] = (n, str(row.content_version))
    if candidates:
        for cid, version in db.query(AnalysisResult.chapter_id, AnalysisResult.payload).filter(
            AnalysisResult.analysis_type == CONFIRMED, AnalysisResult.chapter_id.in_(candidates),
        ):
            n, expected = candidates[cid]
            if version == expected:
                statuses[n] = "written"
    return statuses


def first_unfinished(statuses: dict[int, Status]) -> int:
    number = 1
    while statuses.get(number) == "written":
        number += 1
    return number


def draft_notice(number: int) -> str:
    return f"第{number}章有疑似占位的草稿，已保留原文。请回到稿纸补写后再继续连写。"
