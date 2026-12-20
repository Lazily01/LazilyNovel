"""生成任务账本路由：Feed 轮询渲染「进行中/最近完成」的长耗时生成。

GET /api/generation-jobs?limit=20
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db
from app.exceptions import NotFound
from app.models.generation_job import GenerationJob
from app.services import generation_job_service
from shared.models.user import User

logger = get_logger("routers.generation_jobs")

router = APIRouter(
    prefix="/api/generation-jobs",
    tags=["generation_jobs"],
    dependencies=[Depends(get_current_user)],
)


class GenerationJobOut(BaseModel):
    id: int
    kind: str
    title: str
    status: str
    chars: int
    error: str | None = None
    created_at: str

    @classmethod
    def of(cls, job: GenerationJob) -> "GenerationJobOut":
        return cls(
            id=job.id,
            kind=job.kind.value if hasattr(job.kind, "value") else str(job.kind),
            title=job.title,
            status=job.status.value if hasattr(job.status, "value") else str(job.status),
            chars=job.chars,
            error=job.error,
            created_at=job.created_at.isoformat(),
        )


@router.get("")
def list_jobs(
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(get_current_user),
):
    items = generation_job_service.list_recent(user.id, limit=limit)
    out = []
    for j in items:
        d = GenerationJobOut.of(j).model_dump()
        # 僵死任务不再显示「进行中」（2026-09-22，UI 点击测试发现）：
        # 早前失败的规划任务在首页「创作动态」里挂了几天仍写「全书规划生成中」。
        # 判定复用 service.is_stale（与启动回收同一口径），改状态只改这份响应，
        # 不动库里的行：读接口不该有写副作用。
        if generation_job_service.is_stale(j):
            d["status"] = "interrupted"
            d["error"] = d.get("error") or "超时未完成（服务重启或上游中断），可重新发起"
        out.append(d)
    return out


@router.get("/{job_id}", response_model=GenerationJobOut)
def get_job(
    job_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """向导按精确任务 ID 查询状态；不把静默误判为可安全重试。"""
    job = (
        db.query(GenerationJob)
        .filter(GenerationJob.id == job_id, GenerationJob.user_id == user.id)
        .first()
    )
    if job is None:
        raise NotFound("Generation job not found")
    return GenerationJobOut.of(job)
