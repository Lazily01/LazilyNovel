"""抽取埋点：按章统计 LLM 调用次数、token、耗时。

没有这组数据时，「抽一章要 20~40 次调用」只是按代码结构猜的；
埋点落地后才能决定要不要分层抽取。
"""
from __future__ import annotations

import time

import pytest


def test_analysis_scope_counts_calls_and_attributes_usage(monkeypatch):
    from app.services import usage_tracker
    from src.infra import llm_client

    recorded = []

    def fake_record_usage(**kwargs):
        recorded.append(kwargs)

    monkeypatch.setattr(usage_tracker, "record_usage", fake_record_usage)

    state = llm_client.enter_analysis_scope(7, 3)
    try:
        llm_client._record_analysis_usage(
            "openai", "m",
            llm_client.LlmUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            time.monotonic(),
        )
        llm_client._record_analysis_usage(
            "openai", "m", llm_client.LlmUsage(), time.monotonic(),
            success=False, error="timeout",
        )
        assert state[0][0] == 2, "每次 LLM 调用都应计数，失败调用也算"
        scope = usage_tracker.usage_scope_ctx.get()
        assert scope is not None
        assert (scope.story_id, scope.chapter_number, scope.purpose) == (7, 3, "extract")
        assert len(recorded) == 2
    finally:
        llm_client.exit_analysis_scope(state)

    assert usage_tracker.usage_scope_ctx.get() is None
    assert llm_client._call_counter_ctx.get() is None


def test_extraction_metrics_groups_by_chapter():
    import app.models  # noqa: F401 注册建表所需模型
    from app.core.database import Base, SessionLocal, engine
    from app.models.usage import UsageKind, UsageLog
    from app.routers.graph import extraction_metrics
    from shared.models.chapter import Chapter
    from shared.models.story import Story

    Base.metadata.create_all(engine)
    try:
        with SessionLocal() as db:
            db.add(Story(id=65001, user_id=1, title="埋点测试书"))
            db.flush()
            ch1 = Chapter(user_id=1, story_id=65001, chapter_number=1)
            ch2 = Chapter(user_id=1, story_id=65001, chapter_number=2)
            db.add_all([ch1, ch2])
            db.flush()
            db.add_all([
                UsageLog(
                    user_id=1, kind=UsageKind.text, provider="openai", model="m",
                    tokens=100, chapter_id=ch1.id, story_id=65001,
                    purpose="extract", duration_ms=1000, success=True,
                ),
                UsageLog(
                    user_id=1, kind=UsageKind.text, provider="openai", model="m",
                    tokens=50, chapter_id=ch1.id, story_id=65001,
                    purpose="extract", duration_ms=500, success=False, error="timeout",
                ),
                UsageLog(
                    user_id=1, kind=UsageKind.text, provider="openai", model="m",
                    tokens=200, chapter_id=ch2.id, story_id=65001,
                    purpose="extract", duration_ms=2000, success=True,
                ),
                # 写作调用不应混进抽取统计
                UsageLog(
                    user_id=1, kind=UsageKind.text, provider="openai", model="m",
                    tokens=999, chapter_id=ch1.id, story_id=65001,
                    purpose="draft", duration_ms=9999, success=True,
                ),
            ])
            db.commit()
            story = db.get(Story, 65001)
            result = extraction_metrics(story=story, db=db)

        assert result["total"] == {
            "calls": 3, "tokens": 350, "duration_ms": 3500, "failed_calls": 1,
        }
        assert [item["chapter_number"] for item in result["chapters"]] == [1, 2]
        assert result["chapters"][0] == {
            "chapter_number": 1, "calls": 2, "tokens": 150,
            "duration_ms": 1500, "failed_calls": 1,
        }
        assert result["chapters"][1]["calls"] == 1
    finally:
        Base.metadata.drop_all(engine)
