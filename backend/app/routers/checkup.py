"""章节体检：编辑器内一键机械检查（字数 / AI 味 / 视角 / 节奏）。"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.deps import get_current_user
from app.services.chapter_check_service import run_checkup

router = APIRouter(prefix="/api/checkup", tags=["checkup"], dependencies=[Depends(get_current_user)])

_HTML_TAG_RE = re.compile(r"<[^>]+>")


class CheckupIn(BaseModel):
    """html：Tiptap 富文本；target：目标字数（±200）；hero：主角名（可选，附加感知统计）。"""
    html: str
    target: int | None = None
    hero: str = ""


def _html_to_plain(html: str) -> str:
    if not html:
        return ""
    text = re.sub(r"</(?:p|div|h[1-6]|li|blockquote)>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = _HTML_TAG_RE.sub("", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&amp;", "&")
    )
    return re.sub(r"\n{3,}", "\n\n", text).strip()


@router.post("")
async def checkup(body: CheckupIn):
    text = _html_to_plain(body.html)
    if len(text) < 50:
        from app.exceptions import BadRequest
        raise BadRequest("正文太短，不足以体检（至少 50 字）")
    if body.target is not None and not 500 <= body.target <= 10000:
        from app.exceptions import BadRequest
        raise BadRequest("目标字数范围 500~10000")
    return run_checkup(text, target=body.target, hero=body.hero)
