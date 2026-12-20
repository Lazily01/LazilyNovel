"""回归测试：main_app_bridge 必须过滤已移入回收站的 Story（deleted_at IS NOT NULL）。

2026-12 修复：此前 fetch_story 与 fetch_all_stories 未过滤 Story.deleted_at，
导致主应用写作书架显示 13 本在写作品，而世界观书架显示 26 本（混入回收站作品）。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.core.database import Base, SessionLocal, engine
from shared.models.chapter import Chapter
from shared.models.story import Story
from src.db import main_app_bridge


class _AsyncSessionAdapter:
    """将 conftest 共享内存 SQLite SessionLocal 适配为 async with 上下文。"""

    def __init__(self) -> None:
        self._db = SessionLocal()

    async def __aenter__(self) -> _AsyncSessionAdapter:
        return self

    async def __aexit__(self, *_args: object) -> None:
        self._db.close()

    async def get(self, model: type, ident: int):
        return self._db.get(model, ident)

    async def execute(self, stmt):
        return self._db.execute(stmt)


@pytest.fixture()
def story_rows():
    import app.main  # noqa: F401  # 确保所有外键关联表（如 prompt_templates）注册到 Base.metadata

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    active = Story(user_id=1, title="在写作品")
    trashed = Story(
        user_id=1,
        title="回收站作品",
        deleted_at=datetime.now(timezone.utc),
    )
    db.add_all([active, trashed])
    db.flush()
    db.add_all([
        Chapter(user_id=1, story_id=active.id, chapter_number=1, title="第一章"),
        Chapter(user_id=1, story_id=trashed.id, chapter_number=1, title="已删第一章"),
    ])
    db.commit()
    ids = {"active_id": active.id, "trashed_id": trashed.id}
    db.close()
    yield ids


async def test_fetch_all_stories_excludes_soft_deleted(monkeypatch, story_rows):
    monkeypatch.setattr(main_app_bridge, "async_session", _AsyncSessionAdapter)

    stories = await main_app_bridge.fetch_all_stories()
    returned_ids = {row["id"] for row in stories}

    assert story_rows["active_id"] in returned_ids
    assert story_rows["trashed_id"] not in returned_ids


async def test_fetch_story_returns_none_for_soft_deleted(monkeypatch, story_rows):
    monkeypatch.setattr(main_app_bridge, "async_session", _AsyncSessionAdapter)

    active = await main_app_bridge.fetch_story(story_rows["active_id"])
    trashed = await main_app_bridge.fetch_story(story_rows["trashed_id"])

    assert active is not None
    assert active["title"] == "在写作品"
    assert active["total_chapters"] == 1
    assert trashed is None
