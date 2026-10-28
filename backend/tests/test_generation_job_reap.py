"""生成任务账本的僵死判定与启动回收。

背景（现网 2026-09-23 实测）：SSE 生成器的收尾写在生成器内部，进程被 kill
就不会执行，generation_jobs 里留下两行 running/chars=0，静默 34 小时。
读路径的 15 分钟判定只把响应改成 interrupted，表里仍是 running。
这里锁住两件事：
- is_stale 只认 running/pending 且静默超时，完成态永不 stale；
- reap_stale_jobs 只回收静默超时的 running，且是条件 UPDATE（幂等）。
"""
from __future__ import annotations

import datetime

import pytest

from app.core.database import Base, SessionLocal, engine
from app.models.generation_job import GenerationJob, GenerationJobKind, GenerationJobStatus
from app.services import generation_job_service
from shared.models.user import User, UserRole, UserStatus


@pytest.fixture()
def db():
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    try:
        session.query(GenerationJob).delete()
        session.query(User).filter(User.id == 1).delete()
        session.commit()
        session.add(
            User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active)
        )
        session.commit()
        yield session
    finally:
        session.close()


def mk_job(
    db,
    *,
    status: GenerationJobStatus = GenerationJobStatus.running,
    age_seconds: int = 0,
    chars: int = 0,
) -> GenerationJob:
    """造一条 created_at/updated_at 停在 age_seconds 之前的任务。"""
    ts = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age_seconds)
    job = GenerationJob(
        user_id=1, kind=GenerationJobKind.plan_novel, title="测试任务",
        status=status, chars=chars, created_at=ts, updated_at=ts,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def test_stale_only_for_running_and_silent(db):
    """静默超时才算僵死；新鲜的在跑不算，已完结的永远不算。"""
    stale = mk_job(db, age_seconds=generation_job_service.STALE_AFTER_SECONDS + 60)
    fresh = mk_job(db, age_seconds=5)
    done = mk_job(db, status=GenerationJobStatus.succeeded, age_seconds=86400)
    cancelled = mk_job(db, status=GenerationJobStatus.cancelled, age_seconds=86400)
    already_failed = mk_job(db, status=GenerationJobStatus.failed, age_seconds=86400)

    assert generation_job_service.is_stale(stale) is True
    assert generation_job_service.is_stale(fresh) is False
    assert generation_job_service.is_stale(done) is False
    assert generation_job_service.is_stale(cancelled) is False
    assert generation_job_service.is_stale(already_failed) is False


def test_stale_boundary_is_strictly_greater(db):
    """边界取「严格大于」：正好等于阈值不算超时，多一秒才算。

    必须注入 now —— 用真实当前时间去量一个刚写进库的时间戳，
    中间经过的微秒会让「正好等于」这个点根本落不到。
    """
    job = mk_job(db, age_seconds=60)
    base = job.updated_at
    assert generation_job_service.is_stale(job, now=base + datetime.timedelta(seconds=900)) is False
    assert (
        generation_job_service.is_stale(job, now=base + datetime.timedelta(seconds=901)) is True
    )


def test_reap_flips_only_stale_running(db):
    """回收只动静默超时的 running，其余行原样不动。"""
    zombie = mk_job(db, age_seconds=3600 * 34)          # 现网那两行的样子：卡了 34 小时
    fresh = mk_job(db, age_seconds=30)                  # 真的在跑，别误杀
    done = mk_job(db, status=GenerationJobStatus.succeeded, age_seconds=86400)

    reaped = generation_job_service.reap_stale_jobs()
    assert reaped == 1

    db.expire_all()
    assert db.get(GenerationJob, zombie.id).status == GenerationJobStatus.failed
    assert db.get(GenerationJob, zombie.id).error == generation_job_service.REAP_ERROR
    assert db.get(GenerationJob, fresh.id).status == GenerationJobStatus.running
    assert db.get(GenerationJob, done.id).status == GenerationJobStatus.succeeded


def test_reap_is_idempotent(db):
    """启动回收会被多 worker 各跑一次：第二次必须是空操作。"""
    mk_job(db, age_seconds=7200)
    assert generation_job_service.reap_stale_jobs() == 1
    assert generation_job_service.reap_stale_jobs() == 0


def test_reaped_job_cannot_be_revived_by_late_progress(db):
    """收回来的任务不能再被迟到的进度更新改回 running（update_job 只看 running）。"""
    zombie = mk_job(db, age_seconds=7200)
    generation_job_service.reap_stale_jobs()

    generation_job_service.update_job(zombie.id, chars=12345)

    db.expire_all()
    row = db.get(GenerationJob, zombie.id)
    assert row.status == GenerationJobStatus.failed
    assert row.chars == 0


def test_endpoint_reports_stale_running_as_interrupted(db):
    """Feed 读到的僵死任务显示 interrupted + 可读原因，库里仍保持 running（读接口无写副作用）。

    用 20 分钟卡顿：过了呈现层 15 分钟、没过回收层 30 分钟，于是 TestClient 启动时
    的回收不会先把它改成 failed，真正测到的是「读路径转换」这一段。
    """
    from fastapi.testclient import TestClient

    from app.main import app

    zombie = mk_job(db, age_seconds=1200)
    with TestClient(app) as client:
        resp = client.get("/api/generation-jobs")
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["id"] == zombie.id)
    assert row["status"] == "interrupted"
    assert "重新发起" in row["error"]

    db.expire_all()
    assert db.get(GenerationJob, zombie.id).status == GenerationJobStatus.running


def test_job_detail_reports_real_status_only_to_owner(db):
    """向导按 ID 接活，不能把一次静默误报当成已停止，也不能跨用户读取。"""
    from fastapi.testclient import TestClient
    from app.main import app

    job = mk_job(db, age_seconds=1200)
    other = GenerationJob(
        user_id=999, kind=GenerationJobKind.plan_novel, title="别人的任务",
        status=GenerationJobStatus.running,
    )
    db.add(other)
    db.commit()

    with TestClient(app) as client:
        response = client.get(f"/api/generation-jobs/{job.id}")
        hidden = client.get(f"/api/generation-jobs/{other.id}")

    assert response.status_code == 200
    assert response.json()["id"] == job.id
    assert response.json()["status"] == "running"
    assert hidden.status_code == 404


def test_outline_stream_identifies_its_generation_job(monkeypatch):
    """前端必须拿到精确 job ID，不能靠书名或全局最近任务猜测。"""
    import asyncio
    from types import SimpleNamespace
    from app.routers import ai

    async def fake_stream(*args, **kwargs):
        yield "规划正文"

    monkeypatch.setattr(ai, "stream_with_system", fake_stream)
    monkeypatch.setattr(ai.generation_job_service, "start_job", lambda *args, **kwargs: 42)
    monkeypatch.setattr(ai.generation_job_service, "finish_job", lambda *args, **kwargs: None)

    response = ai.gen_outline(ai.GenOutlineIn(prompt="测试"), object(), SimpleNamespace(id=1))

    async def collect():
        return [event async for event in response.body_iterator]

    events = asyncio.run(collect())
    assert events[0] == {"event": "job", "data": "42"}
    assert any(event == {"event": "delta", "data": "规划正文"} for event in events)
