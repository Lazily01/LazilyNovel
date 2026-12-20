"""stories 路由包的共享 router 实例。

所有子模块从这里 import `router` 挂载 endpoint；__init__.py 按**原
stories.py 的声明顺序** import 子模块 —— FastAPI 按注册顺序匹配，
静态路径（/extract-style、/import-novel）必须先于 /{story_id} 参数路由。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.logging import get_logger
from app.deps import get_current_user

logger = get_logger("routers.stories")

router = APIRouter(prefix="/api/stories", tags=["stories"], dependencies=[Depends(get_current_user)])
