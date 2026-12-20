"""生成任务账本 service：SSE 路由挂钩写入，Feed 轮询读取。

全部操作静默失败（吞异常打日志）——任务追踪绝不能反过来弄断生成流。
session 用独立的 SessionLocal：SSE 生成器生命周期长于请求依赖的 db session。
"""
from __future__ import annotations

import datetime

from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.generation_job import GenerationJob, GenerationJobKind, GenerationJobStatus
from app.utils.helpers import utc_now

logger = get_logger("services.generation_job")

# 进展静默多久算死。SSE 侧每 2000 字刷一次 chars（见 routers/ai.py），
# 900 秒内一次更新都没有，说明上游或进程已经没了。
STALE_AFTER_SECONDS = 900

# 启动回收的门槛比呈现层宽一倍：呈现层只是不显示「进行中」，改状态是写库，
# 不可逆，宁可多留 15 分钟等一个真的慢任务自己写完。
REAP_AFTER_SECONDS = 1800

REAP_ERROR = "服务重启，任务已中断，请重新发起"


def is_stale(
    job: GenerationJob,
    *,
    now: datetime.datetime | None = None,
    after_seconds: int = STALE_AFTER_SECONDS,
) -> bool:
    """running 且超过 after_seconds 没有任何进展更新 → 视为僵死。

    数据库时间按 UTC 读写；兼容尚未经过 ORM 转换的旧 naive UTC 值。
    """
    status = job.status.value if hasattr(job.status, "value") else str(job.status)
    if status not in ("running", "pending"):
        return False
    ts = job.updated_at or job.created_at
    if ts is None:
        return False
    ts = ts.replace(tzinfo=datetime.timezone.utc) if ts.tzinfo is None else ts
    base = now or utc_now()
    if base.tzinfo is None:
        base = base.replace(tzinfo=datetime.timezone.utc)
    return (base - ts).total_seconds() > after_seconds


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


def reap_stale_jobs(*, older_than_seconds: int = REAP_AFTER_SECONDS) -> int:
    """启动时回收僵死任务：把静默超时的 running 改判 failed，返回条数。

    存在的理由：SSE 生成器的收尾写在生成器内部，进程被 kill（部署/重启/OOM）
    就不会执行，running 行会永远留在表里。现网实测有两行卡了 34 小时。
    读路径的 15 分钟判定只是「别显示进行中」，掩盖不了表里的脏状态：
    任务数统计、以后任何按 status 的查询都会把它当成在跑。

    幂等：条件 UPDATE，多 worker 各自启动时重复执行也只生效一次。
    顺带把「已回收」记进 error，让 Feed 能对作者解释为什么没跑完。
    """
    cutoff = utc_now() - datetime.timedelta(seconds=older_than_seconds)
    try:
        with SessionLocal() as db:
            reaped = (
                db.query(GenerationJob)
                .filter(
                    GenerationJob.status == GenerationJobStatus.running,
                    GenerationJob.updated_at < cutoff,
                )
                .update(
                    {
                        GenerationJob.status: GenerationJobStatus.failed,
                        GenerationJob.error: REAP_ERROR,
                        GenerationJob.updated_at: utc_now(),
                    },
                    synchronize_session=False,
                )
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001 回收失败不得阻塞启动
        logger.warning("generation_job 回收失败: %s", exc)
        return 0
    if reaped:
        logger.warning("启动回收僵死生成任务 %s 条（静默超过 %s 秒）", reaped, older_than_seconds)
    return int(reaped or 0)
