"""异步任务进度查询子路由。

从 prediction.py 拆分出，与业务逻辑完全解耦。
任务归属 user_id：查询按当前用户过滤（admin 可见全部）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import get_current_user
from app.models.user import User

router = APIRouter(prefix="/api", tags=["tasks"], dependencies=[Depends(get_current_user)])


@router.get("/tasks/{task_id}")
async def get_task_status(task_id: str, user: User = Depends(get_current_user)):
    """查询异步任务进度。"""
    from app.services.task_manager import TaskManager

    tm = TaskManager()
    task = tm.get_task(task_id)
    if not task or (not user.is_admin and task.user_id != str(user.id)):
        from app.exceptions import NotFound
        raise NotFound(f"任务 {task_id} 不存在")
    return task.to_dict()


@router.get("/tasks")
async def list_tasks(
    task_type: str = "",
    limit: int = 50,
    user: User = Depends(get_current_user),
):
    """列出任务（非 admin 仅见本人任务）。"""
    from app.services.task_manager import TaskManager

    tm = TaskManager()
    tasks = tm.list_tasks(
        task_type=task_type,
        limit=limit,
        user_id=None if user.is_admin else str(user.id),
    )
    return {"tasks": [t.to_dict() for t in tasks], "count": len(tasks)}
