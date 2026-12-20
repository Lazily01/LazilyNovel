"""ChapterRun 持久预算：跨重试复用、原子扣减、完成后可重新开新 run。"""
from __future__ import annotations

import pytest

from app.core.database import Base, SessionLocal, engine
from app.models.chapter_run import ChapterRun
from app.services import chapter_run
from shared.models.story import Story
from shared.models.user import User, UserRole


@pytest.fixture(autouse=True)
def _clean_runs():
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        db.query(ChapterRun).delete()
        db.query(Story).filter(Story.title == "ChapterRun 预算测试").delete()
        db.commit()
    yield
    with SessionLocal() as db:
        db.query(ChapterRun).delete()
        db.query(Story).filter(Story.title == "ChapterRun 预算测试").delete()
        db.commit()


def _story() -> int:
    with SessionLocal() as db:
        if db.get(User, 1) is None:
            db.add(User(id=1, username="run-admin", password_hash="x", role=UserRole.admin))
            db.commit()
        story = Story(user_id=1, title="ChapterRun 预算测试")
        db.add(story)
        db.commit()
        db.refresh(story)
        return story.id


def test_budget_is_durable_and_reused_across_start_run():
    sid = _story()
    run = chapter_run.start_run(sid, 1, intent="write", budget={"max_revises": 1})
    run_id = run["run_id"]

    assert chapter_run.take_budget(run_id, "revise", max_key="max_revises", count_key="revises")
    assert not chapter_run.take_budget(run_id, "revise", max_key="max_revises", count_key="revises")

    reused = chapter_run.start_run(sid, 1, intent="write")
    assert reused["run_id"] == run_id
    assert reused["budget"]["revises"] == 1


def test_finished_run_does_not_block_a_new_one():
    sid = _story()
    first = chapter_run.start_run(sid, 1, intent="write", budget={"max_revises": 1})
    chapter_run.finish_run(first["run_id"], "succeeded")

    second = chapter_run.start_run(sid, 1, intent="write")
    assert second["run_id"] != first["run_id"]
    assert second["budget"]["revises"] == 0


def test_stages_are_recorded_for_audit():
    sid = _story()
    run = chapter_run.start_run(sid, 1, intent="write")
    chapter_run.record_stage(run["run_id"], "draft", "ok", {"chars": 2000})
    chapter_run.finish_run(run["run_id"], "succeeded")
    stored = chapter_run.get_run(run["run_id"])
    assert stored is not None
    assert stored["status"] == "succeeded"
    assert stored["stages"]["draft"]["status"] == "ok"


def test_latest_run_can_scope_repeat_budget_by_intent_and_age():
    sid = _story()
    run = chapter_run.start_run(sid, 1, intent="repair", budget={"max_revises": 1})
    chapter_run.record_stage(run["run_id"], "repair_request", "started", {"content_version": 0})
    chapter_run.take_budget(run["run_id"], "revise", max_key="max_revises", count_key="revises")
    chapter_run.finish_run(run["run_id"], "succeeded")

    recent = chapter_run.latest_run(sid, 1, intent="repair", within_seconds=120)
    assert recent is not None
    assert recent["run_id"] == run["run_id"]
    assert recent["budget"]["revises"] == 1
    assert recent["stages"]["repair_request"]["detail"]["content_version"] == 0
    assert chapter_run.latest_run(sid, 1, intent="write") is None
