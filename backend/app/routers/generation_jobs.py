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
    out = []
    for j in items:
        d = GenerationJobOut.of(j).model_dump()
        # 僵死任务不再显示「进行中」（2026-09-22，UI 点击测试发现）：
        # 早前失败的规划任务在首页「创作动态」里挂了几天仍写「全书规划生成中」。
        # 判定：running/pending 且超过 15 分钟没有任何进展更新 → 呈现为 interrupted。
        if d.get("status") in ("running", "pending"):
            import datetime as _dt

            ts = j.updated_at or j.created_at
            if ts is not None:
                now = _dt.datetime.now(ts.tzinfo) if getattr(ts, "tzinfo", None) else _dt.datetime.now()
                if (now - ts).total_seconds() > 900:
                    d["status"] = "interrupted"
                    d["error"] = d.get("error") or "超时未完成（服务重启或上游中断），可重新发起"
        out.append(d)
    return out
