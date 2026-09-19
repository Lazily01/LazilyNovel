"""SpatialCompletionAgent: cross-chapter spatial gap detection + LLM completion.

Phase B of the two-phase spatial enhancement:
- Phase A (in visualization_service._enhance_constraints): no-LLM, real-time
- Phase B (this module): LLM-assisted, background task (6-15 min)

Three-stage gap detection:
  B1: Trajectory graph gaps — adjacent locations on character paths missing direction
  B2: Hierarchy neighbor gaps — siblings/parent-child missing direction
  B3: High-frequency co-occurrence gaps — catch-all for remaining high-value pairs

Results stored in WorldStructure.completed_spatial_relations (top 500 cap).
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
from collections import Counter, defaultdict
from pathlib import Path

# ── 公共依赖池 ──
# 同 world_structure_agent：本包从单文件拆出时漏搬了几乎全部 import，导致
# facts_context / gaps / llm_complete / postprocess / agent 里的
#   ChapterFact / Counter / defaultdict / json / get_budget / get_llm_client /
#   world_structure_store
# 在运行时未定义而抛 NameError（生产日志已实证 ChapterFact 一例：
# “Auto spatial completion failed for 96”）。
# 清单照拆分前的原文 `services/spatial_completion_agent.py`（见 abcf121^）恢复。
from src.db import world_structure_store
from src.infra.context_budget import get_budget
from src.infra.llm_client import get_llm_client
from src.models.chapter_fact import ChapterFact

# 注意：原文件的 `from src.db.database import get_connection` 未在此恢复 ——
# 拆分后的代码已改用 async_session，遗留的 get_connection 属旧 API，
# 由 b60afc9 提交记录可知它已被替换。


logger = logging.getLogger("src.services.spatial_completion_agent")

_PROMPTS_DIR = Path(__file__).parent.parent.parent / "extraction" / "prompts"

# Maximum number of completed relations to persist (prevents JSON bloat)
MAX_COMPLETED_RELATIONS = 500

# Maximum LLM batches to prevent runaway costs
MAX_LLM_BATCHES = 10

# Pairs per LLM batch
PAIRS_PER_BATCH = 10

# Direction opposites for contradiction detection
_DIRECTION_OPPOSITES: dict[str, str] = {
    "north_of": "south_of", "south_of": "north_of",
    "east_of": "west_of", "west_of": "east_of",
    "northeast_of": "southwest_of", "southwest_of": "northeast_of",
    "northwest_of": "southeast_of", "southeast_of": "northwest_of",
}

# Tier rank for filtering
_TIER_RANK: dict[str, int] = {
    "world": 0, "continent": 1, "kingdom": 2, "region": 3,
    "city": 4, "site": 5, "building": 6,
}

# LLM output schema for spatial completion
_COMPLETION_SCHEMA = {
    "type": "object",
    "properties": {
        "relations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "target": {"type": "string"},
                    "relation_type": {
                        "type": "string",
                        "enum": ["direction", "distance"],
                    },
                    "value": {"type": "string"},
                    "confidence": {
                        "type": "string",
                        "enum": ["high", "medium", "low"],
                    },
                    "reason": {"type": "string"},
                },
                "required": ["source", "target", "relation_type", "value", "confidence", "reason"],
            },
        },
    },
    "required": ["relations"],
}

# Schema for semantic layer review
_LAYER_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "assignments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "location": {"type": "string"},
                    "layer": {
                        "type": "string",
                        "enum": ["overworld", "celestial", "underworld", "underwater", "pocket"],
                    },
                    "confidence": {
                        "type": "string",
                        "enum": ["high", "medium", "low"],
                    },
                    "reason": {"type": "string"},
                },
                "required": ["location", "layer", "confidence", "reason"],
            },
        },
    },
    "required": ["assignments"],
}



__all__ = [n for n in globals() if not n.startswith("__")]
