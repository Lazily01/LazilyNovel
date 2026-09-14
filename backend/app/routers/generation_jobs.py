"""生成任务账本路由：Feed 轮询渲染「进行中/最近完成」的长耗时生成。

GET /api/generation-jobs?limit=20
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.core.logging import get_logger
from app.deps import get_current_user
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
    return [GenerationJobOut.of(j).model_dump() for j in items]
