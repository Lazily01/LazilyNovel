"""短篇轻量模式：默认不自动抽取作品记忆，手动同步仍可用。

短篇一次成稿，逐章跑主抽取 + 多段 grounding 复核的成本远大于收益；
策略只挂在两个自动触发点上，`sync_chapter_facts` 本身仍是纯同步原语。
"""
from __future__ import annotations

import pytest


def _make_story(story_id: int, length_type: str) -> None:
    import app.models  # noqa: F401 注册建表所需模型
    from app.core import database
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title=f"{length_type}测试书", length_type=length_type))
        db.commit()


@pytest.fixture
def cleanup_db():
    import app.models  # noqa: F401
    from app.core import database

    yield
    database.Base.metadata.drop_all(database.engine)


def test_short_story_skips_auto_fact_extraction(monkeypatch, cleanup_db):
    from app.core import background
    from app.routers import chapters as chapters_router
    from app.services import memory_facts

    _make_story(64001, "short")
    spawned = []
    monkeypatch.setattr(background, "spawn", lambda coro, **kwargs: spawned.append(coro))

    chapters_router._schedule_chapter_facts(64001, 1)

    assert spawned == [], "短篇不应自动排抽取任务"
    assert memory_facts.is_short_story(64001) is True


def test_long_story_still_schedules_fact_extraction(monkeypatch, cleanup_db):
    from app.core import background
    from app.routers import chapters as chapters_router
    from app.services import memory_facts

    _make_story(64002, "long")
    spawned = []
    monkeypatch.setattr(background, "spawn", lambda coro, **kwargs: spawned.append(coro))

    chapters_router._schedule_chapter_facts(64002, 1)

    assert len(spawned) == 1, "长篇的自动抽取不能被短篇策略误伤"
    assert memory_facts.is_short_story(64002) is False
    for coro in spawned:
        coro.close()


def test_missing_story_defaults_to_long(cleanup_db):
    from app.services import memory_facts

    # 读不到作品时按长篇处理，保持旧行为，绝不静默关闭抽取
    assert memory_facts.is_short_story(999999) is False
