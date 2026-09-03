"""Build a context summary from preceding ChapterFacts for LLM context."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from .builder import ContextSummaryBuilder, _ACTIVE_WINDOW
