"""任务模型路由：写作任务槽位 → LLM 端点。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db
from app.exceptions import BadRequest
from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
from app.models.task_model import TASK_LABELS, WRITING_TASKS, UserTaskModel
from shared.models.user import User

logger = get_logger("routers.task_models")

router = APIRouter(
    prefix="/api/users/me/task-models",
    tags=["task-models"],
    dependencies=[Depends(get_current_user)],
)


class TaskModelOut(BaseModel):
    task: str
    label: str
    endpoint_id: int | None  # null = 跟随激活端点


class TaskModelSetIn(BaseModel):
    task: str = Field(..., max_length=20)
    endpoint_id: int | None = None


@router.get("", response_model=list[TaskModelOut])
def list_task_models(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """全部任务槽位的路由配置（未配置的返回 endpoint_id=null）。"""
    rows = {
        r.task: r.endpoint_id
        for r in db.query(UserTaskModel).filter(UserTaskModel.user_id == user.id).all()
    }
    return [
        TaskModelOut(task=task, label=TASK_LABELS[task], endpoint_id=rows.get(task))
        for task in WRITING_TASKS
    ]


@router.put("", response_model=TaskModelOut)
def set_task_model(
    body: TaskModelSetIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """为任务槽位指定端点；endpoint_id=null 清除路由（跟随激活端点）。"""
    if body.task not in WRITING_TASKS:
        raise BadRequest(f"未知任务槽位：{body.task}")
    if body.endpoint_id is not None:
        ep = db.get(LLMEndpoint, body.endpoint_id)
        if not ep or ep.user_id != user.id or ep.kind != LLMEndpointKind.text:
            raise BadRequest("端点不存在或不是文本端点")

    row = (
        db.query(UserTaskModel)
        .filter(UserTaskModel.user_id == user.id, UserTaskModel.task == body.task)
        .first()
    )
    if body.endpoint_id is None:
        if row:
            db.delete(row)
    elif row:
        row.endpoint_id = body.endpoint_id
    else:
        db.add(UserTaskModel(user_id=user.id, task=body.task, endpoint_id=body.endpoint_id))
    db.commit()
    if body.task == "analysis":
        from app.routers.llm_endpoints import _invalidate_analyzer_llm
        _invalidate_analyzer_llm()
    return TaskModelOut(
        task=body.task,
        label=TASK_LABELS[body.task],
        endpoint_id=body.endpoint_id,
    )
