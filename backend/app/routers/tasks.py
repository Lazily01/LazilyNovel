"""异步任务进度查询子路由。

从 prediction.py 拆分出，与业务逻辑完全解耦。
任务归属 user_id：查询按当前用户过滤（admin 可见全部）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import get_current_user
from shared.models.user import User

router = APIRouter(prefix="/api", tags=["tasks"], dependencies=[Depends(get_current_user)])


@router.get("/tasks/{task_id}")
def get_task_status(task_id: str, user: User = Depends(get_current_user)):
    """查询异步任务进度。"""
    from app.services.task_manager import TaskManager

    tm = TaskManager()
    task = tm.get_task(task_id)
    if not task or (not user.is_admin and task.user_id != str(user.id)):
        from app.exceptions import NotFound
        raise NotFound(f"任务 {task_id} 不存在")
    return task.to_dict()


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str, user: User = Depends(get_current_user)):
    """取消一个 pending/processing 的后台任务。

    两步走：① 尽力而为地 cancel 对应 spawn 协程（名字约定见 TaskManager.spawn_name）；
    ② 状态标记为 failed（error=取消原因）。即便协程没被立即终止，其后的
    complete_task 也不会覆盖已取消状态，结果会被丢弃。
    """
    from app.core.background import cancel_by_name
    from app.exceptions import NotFound
    from app.services.task_manager import TaskManager

    tm = TaskManager()
    task = tm.get_task(task_id)
    if not task or (not user.is_admin and task.user_id != str(user.id)):
        raise NotFound(f"任务 {task_id} 不存在")
    if task.status.value not in ("pending", "processing"):
        return {"task_id": task_id, "status": task.status.value, "cancelled": False,
                "message": "任务已结束，无需取消"}

    cancelled = cancel_by_name(tm.spawn_name(task))
    tm.cancel_task(task_id, reason="已取消")
    return {"task_id": task_id, "status": "failed", "cancelled": True,
            "coroutine_cancelled": cancelled > 0}


@router.get("/tasks")
def list_tasks(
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
