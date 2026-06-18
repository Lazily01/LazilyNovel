"""漫画图片 + 任务 schema。"""
from __future__ import annotations

import datetime

from pydantic import BaseModel

from app.models.manga import MangaJobStatus


class MangaImageOut(BaseModel):
    id: int
    chapter_id: int
    image_number: int
    image_path: str
    prompt: str | None = None
    created_at: datetime.datetime

    model_config = {"from_attributes": True}


class MangaJobOut(BaseModel):
    id: int
    chapter_id: int
    status: MangaJobStatus
    total: int
    progress: int
    current_image_number: int | None
    error: str | None
    started_at: datetime.datetime
    finished_at: datetime.datetime | None

    model_config = {"from_attributes": True}
