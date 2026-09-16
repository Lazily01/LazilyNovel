"""Analysis service: orchestrates chapter-by-chapter analysis with progress broadcasting."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)

from src.extraction.chapter_fact_extractor import ChapterFactExtractor
from src.extraction.context_summary_builder import ContextSummaryBuilder
from src.infra.llm_client import get_llm_client

from .pipeline import PipelineMixin
from .post_analysis import PostAnalysisMixin
from .retry import RetryMixin
from .task_control import TaskControlMixin


class AnalysisService(TaskControlMixin, PipelineMixin, PostAnalysisMixin, RetryMixin):
    """Orchestrate full-novel chapter analysis."""

    def __init__(self):
        self.extractor = ChapterFactExtractor(get_llm_client())
        self.context_builder = ContextSummaryBuilder()
        # 场景抽取（SceneLLMExtractor）不在本服务内 —— 2026-09-15 起改为按需：
        # 入口是 POST /novels/{id}/scenes/{n}/extract（场景库页「用 AI 精修本章」），
        # 它自己建抽取器，不再需要常驻实例与后台任务集合。
        # Track running tasks for pause/cancel
        self._task_signals: dict[str, str] = {}  # task_id -> desired status
        self._active_loops: set[str] = set()  # task_ids with currently-running loops
        # Live timing stats per novel (survives page navigation)
        self._live_timing: dict[str, dict] = {}
        # Retry progress per novel (survives page navigation)
        self._retry_progress: dict[str, dict] = {}  # novel_id -> {total, done, current_chapter}
