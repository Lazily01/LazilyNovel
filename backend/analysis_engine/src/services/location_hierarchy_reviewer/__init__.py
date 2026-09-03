"""LocationHierarchyReviewer: single LLM call to review and fix orphan root nodes.

Post-analysis step that globally reviews the location hierarchy tree and
suggests parent assignments for orphan root nodes (locations without parents
that are not top-level tiers like world/continent).
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.infra.llm_client import get_llm_client

from .reflection import ReflectionMixin
from .review import ReviewMixin
from .validation import ValidationMixin


class LocationHierarchyReviewer(ReflectionMixin, ReviewMixin, ValidationMixin):
    """Single LLM call to globally review location hierarchy."""
    def __init__(self, llm=None):
        self.llm = llm or get_llm_client()


__all__ = ["LocationHierarchyReviewer"]
