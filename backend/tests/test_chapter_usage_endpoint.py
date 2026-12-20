"""章节用量端点回归（2026-09-22 P2a）。

端点是作者唯一能看到的成本面板，它必须回答三个问题且不能撒谎：
1. 花了多少 —— tokens / cost 按用途（写 / 改 / 助手）拆开，历史无用途的行堆在 unlabeled；
2. 等了多久 —— llm_seconds 是各次调用耗时加总，且分母要说清（timed_calls：多少条真有耗时）；
3. 卡在哪 —— failed_calls 与最慢一次调用（失败行 token=0 也要出现在调用数里）。
"""
from __future__ import annotations

import datetime

import pytest
from fastapi.testclient import TestClient

from app.core.constants import SINGLE_USER_ID
from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.models.usage import UsageLog
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User, UserRole, UserStatus

T0 = datetime.datetime(2026, 9, 22, 10, 0, 0)


@pytest.fixture()
def client():
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.query(UsageLog).delete()
        db.query(Chapter).delete()
        db.query(Story).delete()
        db.query(User).delete()
        db.commit()
        db.add(User(id=SINGLE_USER_ID, username="admin", password_hash="x",
                    role=UserRole.admin, status=UserStatus.active))
        db.add(Story(id=1, user_id=SINGLE_USER_ID, title="测试书"))
        db.commit()
        db.add(Chapter(id=11, user_id=SINGLE_USER_ID, story_id=1, volume_id=1,
                       chapter_number=3, title="冷库", novel_content="<p>正文</p>"))
        db.commit()
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def _add(**kwargs) -> None:
    """落一条用量行；created_at 显式给，避免 SQLite 秒级默认值让墙钟跨度恒为 0。"""
    offset = kwargs.pop("offset_s", 0)
    with SessionLocal() as db:
        db.add(UsageLog(
            user_id=SINGLE_USER_ID, kind="text", provider="deepseek",
            model=kwargs.pop("model", "deepseek-chat"),
            created_at=T0 + datetime.timedelta(seconds=offset),
            **kwargs,
        ))
        db.commit()


def _url(chapter_number: int = 3) -> str:
    return f"/api/stories/1/chapters/{chapter_number}/usage"


def _mixed_rows() -> None:
    # 写正文：成功一次 8000 token / 12.6s，失败一次（0 token，30s 白等）
    _add(chapter_id=11, purpose="draft", tokens=8000, duration_ms=12_600,
         cost_estimate_cents=120, offset_s=0)
    _add(chapter_id=11, purpose="draft", tokens=0, duration_ms=30_000,
         success=False, error="UpstreamError: 429", offset_s=31)
    # 自动修订：成功一次 3000 token / 4.4s
    _add(chapter_id=11, purpose="revise", tokens=3000, duration_ms=4_400,
         cost_estimate_cents=45, offset_s=35)
    # 迁移前的历史行：没有用途、没有耗时
    _add(chapter_id=11, purpose=None, tokens=1000, duration_ms=None, offset_s=90)


def test_summary_splits_cost_by_purpose_and_counts_failures(client):
    _mixed_rows()
    body = client.get(_url()).json()

    assert body["chapter_number"] == 3
    assert body["calls"] == 4, "失败的调用也要算进调用数，否则重试的代价看不见"
    assert body["failed_calls"] == 1
    assert body["tokens"] == 12_000
    assert body["cost_cents"] == 165
    assert body["seconds"] == 90, "墙钟跨度 = 最早到最晚一条"
    # 耗时加总只算有数据的行：12.6 + 30 + 4.4
    assert body["llm_seconds"] == 47.0
    assert body["slowest_ms"] == 30_000
    assert body["timed_calls"] == 3, "分母要说清：4 次调用里只有 3 次留下耗时"
    assert body["models"] == ["deepseek-chat"]

    assert [b["purpose"] for b in body["by_purpose"]] == ["draft", "revise", "unlabeled"]
    draft, revise, legacy = body["by_purpose"]
    assert (draft["calls"], draft["failed"], draft["tokens"]) == (2, 1, 8000)
    assert draft["duration_ms"] == 42_600
    assert (revise["calls"], revise["failed"], revise["duration_ms"]) == (1, 0, 4_400)
    assert legacy["timed_calls"] == 0 and legacy["tokens"] == 1000


def test_chapter_without_usage_returns_zeroed_shape(client):
    body = client.get(_url()).json()
    assert body["calls"] == 0 and body["failed_calls"] == 0
    assert body["llm_seconds"] == 0 and body["timed_calls"] == 0
    assert body["by_purpose"] == [] and body["models"] == []


def test_missing_chapter_is_404(client):
    assert client.get(_url(chapter_number=99)).status_code == 404


def test_usage_of_another_chapter_is_not_mixed_in(client):
    """归属隔离：第 4 章的账不能混进第 3 章。"""
    with SessionLocal() as db:
        db.add(Chapter(id=12, user_id=SINGLE_USER_ID, story_id=1, volume_id=1,
                       chapter_number=4, title="刀", novel_content="<p>正文</p>"))
        db.commit()
    _add(chapter_id=11, purpose="draft", tokens=8000, duration_ms=1_000)
    _add(chapter_id=12, purpose="draft", tokens=99_999, duration_ms=9_999)

    body = client.get(_url(3)).json()
    assert body["tokens"] == 8000
    assert body["calls"] == 1
    assert body["llm_seconds"] == 1.0


def test_story_usage_includes_book_level_calls_without_double_counting_chapters(client):
    with SessionLocal() as db:
        db.add(Story(id=2, user_id=SINGLE_USER_ID, title="另一部书"))
        db.commit()
    _add(chapter_id=11, story_id=1, purpose="draft", tokens=3000, cost_estimate_cents=30)
    _add(chapter_id=None, story_id=1, purpose="bootstrap", tokens=5000, cost_estimate_cents=50)
    _add(chapter_id=None, story_id=2, purpose="bootstrap", tokens=9000, cost_estimate_cents=90)
    _add(chapter_id=None, story_id=None, purpose=None, tokens=7000, cost_estimate_cents=70)

    body = client.get("/api/stories/1/usage").json()

    assert body["total_tokens"] == 8000
    assert body["cost_estimate_cents"] == 80
    assert body["calls"] == 2
    assert body["per_chapter"] == [{
        "chapter_id": 11, "tokens": 3000, "cost_estimate_cents": 30,
        "calls": 1, "failed_calls": 0,
    }]
