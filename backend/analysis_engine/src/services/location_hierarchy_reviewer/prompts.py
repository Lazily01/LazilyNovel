
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from pathlib import Path


logger = logging.getLogger("src.services.location_hierarchy_reviewer")

_PROMPTS_DIR = Path(__file__).parent.parent.parent / "extraction" / "prompts"

# Confidence → vote weight mapping
_CONFIDENCE_WEIGHT = {"high": 5, "medium": 3, "low": 1}

# LLM output schema for structured output
_REVIEW_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "child": {"type": "string"},
                    "parent": {"type": "string"},
                    "confidence": {
                        "type": "string",
                        "enum": ["high", "medium", "low"],
                    },
                    "reason": {"type": "string"},
                },
                "required": ["child", "parent", "confidence"],
            },
        },
    },
    "required": ["suggestions"],
}


def _load_review_prompt_template() -> str:
    from src.extraction.prompt_registry import get_prompt
    return get_prompt("hierarchy_review")
