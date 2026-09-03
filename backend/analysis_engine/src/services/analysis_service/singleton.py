"""Module-level service singleton."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.extraction.chapter_fact_extractor import ChapterFactExtractor
from src.extraction.scene_llm_extractor import SceneLLMExtractor
from src.infra.llm_client import get_llm_client

from .service import AnalysisService


# Module-level singleton
_service: AnalysisService | None = None


def get_analysis_service() -> AnalysisService:
    """Return module-level singleton AnalysisService."""
    global _service
    if _service is None:
        _service = AnalysisService()
    return _service


def refresh_service_clients() -> None:
    """Rebuild LLM clients in the singleton so new tasks use the updated config.

    Running tasks keep their existing client references (won't be interrupted).
    """
    if _service is None:
        return
    _service.extractor = ChapterFactExtractor(get_llm_client())
    _service.scene_extractor = SceneLLMExtractor(get_llm_client())
