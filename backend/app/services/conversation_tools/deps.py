"""对话工具依赖（_ConvDeps）。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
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
    turn_id: int | None = None
    # 当前章写作运行的持久账本 id（ChapterRun）；预算/阶段跨重启仍有效。
    chapter_run_id: str | None = None
    cfg: TextModelConfig | None = None
    cfg_map: dict[str, TextModelConfig] | None = None
    progress: Callable[[str], None] | None = None
    # 写完后是否自动抽取该章事实进图谱（联动世界记忆，下一章锚点自动更新）
    auto_sync: bool = True
    # 0/1=每章抽取；5=每5章按范围抽取一次，降低长批次 Token 与任务开销。
    fact_sync_every: int = 5
    # 确定性批量写作检查点：每章落库后等待事实同步，再继续下一章。
    wait_for_fact_sync: bool = False
    # 恢复后台连写时，先补齐前序已写章缺失/失败的事实抽取再继续下一章（PR #1366 模式）。
    resume_fact_catchup: bool = False
    # 本轮用户消息原文（意图闸用：check/plan 这类「作者驱动的工具」只有
    # 作者明确要求时才可用，agent 不能自作主张反复调 —— 2026-09-22 架构收口）
    user_message: str = ""
    # 单轮自主打磨预算计数（_ConvDeps 每轮用户消息新建一次 → 天然按轮计；
    # 见 _guard._TURN_BUDGET_FIELD。跨轮即新预算 —— 作者主权不受限）
    turn_checks_used: int = 0
    turn_revises_used: int = 0
    turn_rewrites_used: int = 0
    turn_reads_used: int = 0
    # 仅本轮 write_chapter 已对“这份入库正文”完成内置语义检查时，才拒绝重复自检。
    # 改稿后正文不同，自然失效；不把 rewrite/revise 误当作内置检查已运行。
    turn_builtin_checked_content: dict[tuple[int, int], str] = field(default_factory=dict)
    # 仅本轮明确读取的完整章节可用于整章重写；下一轮创建新 deps 后自然失效。
    chapter_read_receipts: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)
    # 本轮已写过的章节号（同一章一轮只写一次，防「写完再写一遍」）
    turn_written_chapters: list[int] | None = None
    # 仅正文事务成功提交后登记；尝试写入的占位不能授权读取未来章。
    turn_committed_chapters: set[int] = field(default_factory=set)
    # 质量门拒绝正式入库的最佳稿；由工具事件持久化，下一次打开对话可恢复。
    turn_retained_drafts: dict[int, str] = field(default_factory=dict)
    turn_draft_reasons: dict[int, str] = field(default_factory=dict)
    # 仅确定性的「写到第 N 章 / 写 N 章」流水线放宽到 10；普通 agent 仍最多写 5 章。
    turn_write_limit: int = 5
    chapter_end: int | None = None

    def cfg_for(self, task: str) -> TextModelConfig | None:
        """取任务槽位的模型配置，未配置回退默认。"""
        if self.cfg_map:
            routed = self.cfg_map.get(task)
            if routed is not None:
                return routed
        return self.cfg
