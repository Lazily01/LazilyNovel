"""对话工具依赖（_ConvDeps）。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.text_model import TextModelConfig


@dataclass
class _ConvDeps:
    """对话工具依赖：故事 ID + 作者 ID + 文本模型配置 + 写引擎流式进度回调。

    cfg：默认文本配置（激活端点 / 对话槽位）；
    cfg_map：任务槽位 → 模型配置（agent/beats/write/revise/check），
    写作工具按各自槽位取用，未配置时回退 cfg。
    """

    story_id: int
    user_id: int | None = None
    cfg: TextModelConfig | None = None
    cfg_map: dict[str, TextModelConfig] | None = None
    progress: Callable[[str], None] | None = None
    # 写完后是否自动抽取该章事实进图谱（联动世界记忆，下一章锚点自动更新）
    auto_sync: bool = True
    # 本轮用户消息原文（意图闸用：check/plan 这类「作者驱动的工具」只有
    # 作者明确要求时才可用，agent 不能自作主张反复调 —— 2026-09-22 架构收口）
    user_message: str = ""
    # 单轮自主打磨预算计数（_ConvDeps 每轮用户消息新建一次 → 天然按轮计；
    # 见 _guard._TURN_BUDGET_FIELD。跨轮即新预算 —— 作者主权不受限）
    turn_checks_used: int = 0
    turn_revises_used: int = 0
    turn_rewrites_used: int = 0
    turn_reads_used: int = 0
    # 本轮已写过的章节号（同一章一轮只写一次，防「写完再写一遍」）
    turn_written_chapters: list[int] | None = None

    def cfg_for(self, task: str) -> TextModelConfig | None:
        """取任务槽位的模型配置，未配置回退默认。"""
        if self.cfg_map:
            routed = self.cfg_map.get(task)
            if routed is not None:
                return routed
        return self.cfg
