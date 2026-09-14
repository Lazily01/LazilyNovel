"""生成任务账本 service：SSE 路由挂钩写入，Feed 轮询读取。

全部操作静默失败（吞异常打日志）——任务追踪绝不能反过来弄断生成流。
session 用独立的 SessionLocal：SSE 生成器生命周期长于请求依赖的 db session。
"""
from __future__ import annotations

from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.generation_job import GenerationJob, GenerationJobKind, GenerationJobStatus

logger = get_logger("services.generation_job")


def start_job(kind: GenerationJobKind, user_id: int, title: str = "") -> int | None:
    try:
        with SessionLocal() as db:
            job = GenerationJob(
                user_id=user_id, kind=kind,
                title=(title or "")[:120], status=GenerationJobStatus.running,
            )
            db.add(job)
            db.commit()
            return job.id
    except Exception as exc:
        logger.warning("generation_job start 失败: %s", exc)
        return None


def update_job(job_id: int | None, *, chars: int | None = None) -> None:
    if not job_id:
        return
    try:
        with SessionLocal() as db:
            job = db.get(GenerationJob, job_id)
            if job and job.status == GenerationJobStatus.running:
                if chars is not None:
                    job.chars = chars
                db.commit()
    except Exception as exc:
        logger.warning("generation_job update 失败: %s", exc)


def finish_job(
    job_id: int | None,
    status: GenerationJobStatus,
    *,
    chars: int | None = None,
    error: str | None = None,
) -> None:
    if not job_id:
        return
    try:
        with SessionLocal() as db:
            job = db.get(GenerationJob, job_id)
            if job:
                job.status = status
                if chars is not None:
                    job.chars = chars
                job.error = (error or "")[:2000] or None
                db.commit()
    except Exception as exc:
        logger.warning("generation_job finish 失败: %s", exc)


def list_recent(user_id: int, *, limit: int = 20) -> list[GenerationJob]:
    with SessionLocal() as db:
        return (
            db.query(GenerationJob)
            .filter(GenerationJob.user_id == user_id)
            .order_by(GenerationJob.created_at.desc())
            .limit(limit)
            .all()
        )
