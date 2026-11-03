"""ChapterRun：每章写作运行的持久账本（阶段、预算、结果）。

预算不是 per-turn 的临时计数器：同一章在进程重启、换 worker、或长任务重试后，
仍共用这一行；`take_budget` 用行锁原子扣减，超限即拒绝。作者显式要求修订
应使用新的 intent/run，不占自动打磨预算。
"""
from __future__ import annotations

import datetime
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.core.database import SessionLocal
from app.models.chapter_run import ChapterRun
from app.utils.helpers import utc_now

DEFAULT_BUDGET = {
    "checks": 0,
    "revises": 0,
    "rewrites": 0,
    "max_checks": 1,
    "max_revises": 1,  # 默认只允许一次定向修复；再次修改由作者显式发起
    "max_rewrites": 1,
}

_STALE_RUN_HOURS = 2


def _as_dict(run: ChapterRun) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "story_id": run.story_id,
        "chapter_number": run.chapter_number,
        "intent": run.intent,
        "status": run.status,
        "stages": dict(run.stages or {}),
        "budget": dict(run.budget or {}),
        "canon_version": run.canon_version,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }


def _missing_table(exc: Exception) -> bool:
    text = str(exc).lower()
    return "no such table" in text or "does not exist" in text


def _transient_run(
    story_id: int, chapter_number: int, intent: str,
    canon_version: str | None, budget: dict[str, int] | None,
) -> dict[str, Any]:
    merged = dict(DEFAULT_BUDGET)
    if budget:
        merged.update({key: int(value) for key, value in budget.items()})
    return {
        "run_id": "transient-" + uuid.uuid4().hex,
        "story_id": story_id,
        "chapter_number": chapter_number,
        "intent": intent,
        "status": "running",
        "stages": {},
        "budget": merged,
        "canon_version": canon_version,
        "error": None,
    }


def _start_run_db(
    story_id: int,
    chapter_number: int,
    *,
    intent: str = "write",
    canon_version: str | None = None,
    budget: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Reuse a live run for the same chapter/intent; otherwise create one.

    Reusing is what prevents a restarted process from paying for the same
    chapter twice: the row still carries the budget already consumed.
    """
    with SessionLocal() as db:
        existing = db.execute(
            select(ChapterRun)
            .where(
                ChapterRun.story_id == story_id,
                ChapterRun.chapter_number == chapter_number,
                ChapterRun.intent == intent,
                ChapterRun.status == "running",
            )
            .order_by(ChapterRun.id.desc())
        ).scalars().first()
        if existing is not None:
            age = utc_now() - (existing.updated_at or existing.created_at)
            if age < datetime.timedelta(hours=_STALE_RUN_HOURS):
                return _as_dict(existing)
            existing.status = "failed"
            existing.error = "stale run superseded"
            db.commit()

        merged = dict(DEFAULT_BUDGET)
        if budget:
            merged.update({key: int(value) for key, value in budget.items()})
        run = ChapterRun(
            story_id=story_id,
            chapter_number=chapter_number,
            intent=intent,
            status="running",
            stages={},
            budget=merged,
            canon_version=canon_version,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return _as_dict(run)


def start_run(
    story_id: int,
    chapter_number: int,
    *,
    intent: str = "write",
    canon_version: str | None = None,
    budget: dict[str, int] | None = None,
) -> dict[str, Any]:
    """持久账本入口；表还没迁移（老库/单测沙盒）时退化为 transient run。"""
    try:
        return _start_run_db(
            story_id, chapter_number, intent=intent,
            canon_version=canon_version, budget=budget,
        )
    except (OperationalError, ProgrammingError) as exc:
        if not _missing_table(exc):
            raise
        return _transient_run(story_id, chapter_number, intent, canon_version, budget)


def record_stage(run_id: str, stage: str, status: str, detail: Any = None) -> None:
    if run_id.startswith("transient-"):
        return
    try:
        with SessionLocal() as db:
            run = db.execute(
                select(ChapterRun).where(ChapterRun.run_id == run_id).with_for_update()
            ).scalars().first()
            if run is None:
                return
            stages = dict(run.stages or {})
            stages[stage] = {"status": status, "detail": detail} if detail is not None else status
            run.stages = stages
            db.commit()
    except (OperationalError, ProgrammingError) as exc:
        if not _missing_table(exc):
            raise


def take_budget(run_id: str, kind: str, *, max_key: str, count_key: str) -> bool:
    """Atomically reserve one unit; False means the chapter budget is exhausted."""
    if run_id.startswith("transient-"):
        return True
    try:
        with SessionLocal() as db:
            run = db.execute(
                select(ChapterRun).where(ChapterRun.run_id == run_id).with_for_update()
            ).scalars().first()
            if run is None:
                return False
            budget = dict(run.budget or {})
            used = int(budget.get(count_key, 0))
            limit = int(budget.get(max_key, 0))
            if limit and used >= limit:
                return False
            budget[count_key] = used + 1
            run.budget = budget
            db.commit()
            return True
    except (OperationalError, ProgrammingError) as exc:
        if not _missing_table(exc):
            raise
        return True


def finish_run(run_id: str, status: str, error: str | None = None) -> None:
    if run_id.startswith("transient-"):
        return
    try:
        with SessionLocal() as db:
            run = db.execute(
                select(ChapterRun).where(ChapterRun.run_id == run_id).with_for_update()
            ).scalars().first()
            if run is None:
                return
            run.status = status
            run.error = error
            db.commit()
    except (OperationalError, ProgrammingError) as exc:
        if not _missing_table(exc):
            raise


def get_run(run_id: str) -> dict[str, Any] | None:
    if run_id.startswith("transient-"):
        return None
    try:
        with SessionLocal() as db:
            run = db.execute(
                select(ChapterRun).where(ChapterRun.run_id == run_id)
            ).scalars().first()
            return _as_dict(run) if run else None
    except (OperationalError, ProgrammingError) as exc:
        if not _missing_table(exc):
            raise
        return None


def latest_run(
    story_id: int,
    chapter_number: int,
    *,
    intent: str,
    within_seconds: int | None = None,
) -> dict[str, Any] | None:
    """按章/意图取最近一次运行；用于跨 HTTP 请求的重复修复冷却。"""
    try:
        with SessionLocal() as db:
            query = select(ChapterRun).where(
                ChapterRun.story_id == story_id,
                ChapterRun.chapter_number == chapter_number,
                ChapterRun.intent == intent,
            )
            if within_seconds is not None:
                cutoff = (
                    utc_now() - datetime.timedelta(seconds=max(1, within_seconds))
                ).replace(tzinfo=None)
                query = query.where(ChapterRun.updated_at >= cutoff)
            run = db.execute(query.order_by(ChapterRun.id.desc())).scalars().first()
            return _as_dict(run) if run else None
    except (OperationalError, ProgrammingError) as exc:
        if not _missing_table(exc):
            raise
        return None
