"""对话工具依赖（_ConvDeps）。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.text_model import TextModelConfig


@dataclass
class _ConvDeps:
    """对话工具依赖：故事 ID + 作者 ID + 文本模型配置 + 写引擎流式进度回调。"""

    story_id: int
    user_id: int | None = None
    cfg: TextModelConfig | None = None
    progress: Callable[[str], None] | None = None
    # 写完后是否自动抽取该章事实进图谱（联动世界记忆，下一章锚点自动更新）
    auto_sync: bool = True
