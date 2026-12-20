"""usage_tracker 单测：扣费落库语义。

被测设计（有意为之，测试锁定语义防退化）：
- record_usage 是 fire-and-forget 审计写入：自开独立短事务，**不挂**请求
  事务——请求回滚不回滚计费；失败只记日志，绝不打断写作主链路。
- provider/model 落库前截断（20/80），零 token 调用不落库。
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core import database
from app.models.usage import UsageKind, UsageLog
from app.services import usage_tracker as ut
from app.services.conversation_tools.writing._commit import commit_chapter_html
from shared.database import Base
from shared.models.chapter import Chapter
from shared.models.story import Story


@pytest.fixture()
def db():
    Base.metadata.create_all(bind=database.engine)
    session = database.SessionLocal()
    yield session
    session.close()
    # 单连接内存库：测试间清数据，保证用例独立
    cleanup = database.SessionLocal()
    for t in reversed(Base.metadata.sorted_tables):
        cleanup.execute(t.delete())
    cleanup.commit()
    cleanup.close()


def _logs(db) -> list[UsageLog]:
    return list(db.scalars(select(UsageLog)).all())


def test_record_usage_persists_fields(db):
    ut.record_usage(provider="deepseek", model="deepseek-chat", prompt_tokens=100_000, completion_tokens=50_000)
    rows = _logs(db)
    assert len(rows) == 1
    row = rows[0]
    assert row.user_id == 1
    assert row.kind == UsageKind.text
    assert row.provider == "deepseek"
    assert row.model == "deepseek-chat"
    assert row.tokens == 150_000
    assert row.success is True
    assert row.chapter_id is None
    # deepseek-chat 在定价表内（0.27/1.10 USD per 1M）：15 万 token ≈ 0.13 USD ≈ 90 分
    assert row.cost_estimate_cents > 0


def test_record_usage_skips_zero_tokens(db):
    ut.record_usage(provider="p", model="m", prompt_tokens=0, completion_tokens=0)
    assert _logs(db) == []


def test_record_usage_truncates_provider_and_model(db):
    ut.record_usage(provider="p" * 50, model="m" * 120, prompt_tokens=10, completion_tokens=10)
    row = _logs(db)[0]
    assert len(row.provider) == 20
    assert len(row.model) == 80


def test_record_usage_resolves_chapter_id(db):
    story = Story(title="测试书")
    db.add(story)
    db.flush()
    ch = Chapter(story_id=story.id, chapter_number=3)
    db.add(ch)
    db.commit()

    token = ut.usage_scope_ctx.set(ut.UsageScope(story_id=story.id, chapter_number=3))
    try:
        ut.record_usage(provider="p", model="m", prompt_tokens=10, completion_tokens=5)
    finally:
        ut.usage_scope_ctx.reset(token)

    row = _logs(db)[0]
    assert row.chapter_id == ch.id


def test_record_usage_book_scope_without_chapter(db):
    story = Story(title="只有作品归属的规划任务")
    db.add(story)
    db.commit()

    token = ut.usage_scope_ctx.set(ut.UsageScope(story_id=story.id, purpose="bootstrap"))
    try:
        ut.record_usage(provider="p", model="m", prompt_tokens=10, completion_tokens=5)
    finally:
        ut.usage_scope_ctx.reset(token)

    row = _logs(db)[0]
    assert row.story_id == story.id
    assert row.chapter_id is None
    assert row.purpose == "bootstrap"


def test_invalid_story_scope_keeps_unattributed_usage(db):
    token = ut.usage_scope_ctx.set(ut.UsageScope(story_id=99999, purpose="bootstrap"))
    try:
        ut.record_usage(provider="p", model="m", prompt_tokens=10, completion_tokens=5)
    finally:
        ut.usage_scope_ctx.reset(token)

    row = _logs(db)[0]
    assert row.story_id is None
    assert row.chapter_id is None


def test_record_usage_missing_chapter_resolves_none(db):
    """scope 指向不存在的章号：解析为 None，不抛、不落错 id。"""
    token = ut.usage_scope_ctx.set(ut.UsageScope(story_id=99999, chapter_number=42))
    try:
        ut.record_usage(provider="p", model="m", prompt_tokens=10, completion_tokens=5)
    finally:
        ut.usage_scope_ctx.reset(token)
    row = _logs(db)[0]
    assert row.chapter_id is None
    assert row.pending_chapter_number is None


def test_usage_before_chapter_creation_is_attached_on_write(db):
    story = Story(title="新章写作")
    db.add(story)
    db.commit()

    token = ut.usage_scope_ctx.set(ut.UsageScope(story_id=story.id, chapter_number=3))
    try:
        ut.record_usage(provider="p", model="m", prompt_tokens=100, completion_tokens=50)
    finally:
        ut.usage_scope_ctx.reset(token)
    row = _logs(db)[0]
    assert row.story_id == story.id
    assert row.chapter_id is None
    assert row.pending_chapter_number == 3

    chapter = Chapter(story_id=story.id, chapter_number=3)
    db.add(chapter)
    db.commit()
    commit_chapter_html(
        story_id=story.id, user_id=1, chapter_number=3,
        html="<p>第3章正文。</p>", title="新章", expected_content_version=1,
    )

    db.expire_all()
    row = _logs(db)[0]
    assert row.chapter_id == chapter.id
    assert row.pending_chapter_number is None


def test_record_usage_never_raises_on_db_failure(db, monkeypatch):
    """扣费失败绝不能打断主链路：任何数据库异常都被吞成日志。"""
    def boom(*a, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(database, "SessionLocal", boom)
    # 不应抛出
    ut.record_usage(provider="p", model="m", prompt_tokens=10, completion_tokens=5)
    assert _logs(db) == []


def test_record_usage_never_raises_on_resolve_failure(db, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("resolve down")

    monkeypatch.setattr(ut, "_resolve_chapter_id", boom)
    token = ut.usage_scope_ctx.set(ut.UsageScope(story_id=1, chapter_number=1))
    try:
        ut.record_usage(provider="p", model="m", prompt_tokens=10, completion_tokens=5)
    finally:
        ut.usage_scope_ctx.reset(token)
    # resolve 失败 → 整条记录放弃（try 包住了 resolve），但不抛
    assert _logs(db) == []


def test_record_usage_image_kind(db):
    ut.record_usage(provider="p", model="img-model", prompt_tokens=0, completion_tokens=1, kind=UsageKind.image)
    row = _logs(db)[0]
    assert row.kind == UsageKind.image


def test_record_usage_persists_purpose_and_duration(db):
    """用途与耗时落库：只有它们能让「这章为什么花了这么久」可回答。"""
    ut.record_usage(
        provider="p", model="m", prompt_tokens=10, completion_tokens=5,
        purpose="draft", duration_ms=12_345,
    )
    row = _logs(db)[0]
    assert row.purpose == "draft"
    assert row.duration_ms == 12_345


def test_scope_purpose_used_when_caller_omits_it(db):
    token = ut.usage_scope_ctx.set(
        ut.UsageScope(story_id=None, chapter_number=None, purpose="assist")
    )
    try:
        ut.record_usage(provider="p", model="m", prompt_tokens=10, completion_tokens=5)
    finally:
        ut.usage_scope_ctx.reset(token)
    assert _logs(db)[0].purpose == "assist"


def test_explicit_purpose_beats_scope_purpose(db):
    token = ut.usage_scope_ctx.set(
        ut.UsageScope(story_id=None, chapter_number=None, purpose="draft")
    )
    try:
        ut.record_usage(
            provider="p", model="m", prompt_tokens=10, completion_tokens=5, purpose="revise"
        )
    finally:
        ut.usage_scope_ctx.reset(token)
    assert _logs(db)[0].purpose == "revise"


def test_zero_token_failure_is_still_recorded(db):
    """失败必须落库：上游 429/超时一个 token 都没吐，但作者的时间真花了。"""
    ut.record_usage(
        provider="p", model="m", prompt_tokens=0, completion_tokens=0,
        success=False, error="UpstreamError: 429", duration_ms=4_000,
    )
    row = _logs(db)[0]
    assert row.tokens == 0
    assert row.success is False
    assert row.error == "UpstreamError: 429"
    assert row.duration_ms == 4_000


def test_zero_token_success_is_not_recorded(db):
    """对照组：没有计费意义的空成功行不落库（否则失败率与调用次数都会被稀释）。"""
    ut.record_usage(
        provider="p", model="m", prompt_tokens=0, completion_tokens=0,
        success=True, duration_ms=4_000,
    )
    assert _logs(db) == []


def test_usage_purpose_nests_and_restores():
    """usage_purpose 只改用途、不动归属，且退出后恢复外层用途。"""
    token = ut.usage_scope_ctx.set(
        ut.UsageScope(story_id=7, chapter_number=3, purpose="draft")
    )
    try:
        with ut.usage_purpose("revise"):
            inner = ut.usage_scope_ctx.get()
            assert inner.purpose == "revise"
            assert (inner.story_id, inner.chapter_number) == (7, 3)  # 归属不变
        assert ut.usage_scope_ctx.get().purpose == "draft"  # 退出即还原
    finally:
        ut.usage_scope_ctx.reset(token)


def test_usage_purpose_works_without_scope(db):
    """没有章节归属时也能标用途（例如无章节上下文的助手调用）。"""
    assert ut.usage_scope_ctx.get() is None
    with ut.usage_purpose("chat"):
        scope = ut.usage_scope_ctx.get()
        assert scope is not None
        assert (scope.story_id, scope.chapter_number) == (None, None)
        assert scope.purpose == "chat"
    assert ut.usage_scope_ctx.get() is None
