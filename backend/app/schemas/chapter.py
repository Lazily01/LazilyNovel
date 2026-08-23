"""章节 / 聊天消息 schema。"""
from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from app.schemas.manga import MangaImageOut


class ChatMessageIn(BaseModel):
    content: str


class ChatMessageOut(BaseModel):
    id: int
    chapter_id: int
    role: str
    content: str
    created_at: datetime.datetime

    model_config = {"from_attributes": True}


class ChapterOut(BaseModel):
    id: int
    story_id: int
    volume_id: int | None = None
    chapter_number: int
    title: str | None = ""
    novel_content: str | None = None
    content_source: str | None = None
    asset_group_id: int | None = None
    created_at: datetime.datetime
    messages: list[ChatMessageOut] = []
    images: list["MangaImageOut"] = []

    model_config = {"from_attributes": True}


class ChapterUpdate(BaseModel):
    title: str | None = None
    novel_content: str | None = None
    volume_id: int | None = None


class ChapterReorderItem(BaseModel):
    id: int
    volume_id: int
    chapter_number: int


class ChapterReplaceIn(BaseModel):
    """全书章节查找替换请求。

    q 作为字面字符串匹配（大小写不敏感），不做搜索的 AND 词拆分。
    mode: next=逐条替换第一处命中，all=一键全部替换。
    """

    q: str
    replacement: str
    mode: str = "all"


def _resolve_forward_refs() -> None:
    """ChapterOut 引用了 MangaImageOut，必须在 import 后 rebuild。"""
    from app.schemas.manga import MangaImageOut  # noqa: F401

    ChapterOut.model_rebuild()


_resolve_forward_refs()
