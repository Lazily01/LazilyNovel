"""Tests for extraction quality improvements: schema enum + character roster."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

# analysis_engine's async engine is created at import time from
# settings.database_url; test env defaults to sync sqlite which asyncpg
# can't use. Point it at an async URL — the engine is lazy, never connects.
from app.core.config import settings  # noqa: E402
settings.database_url = "postgresql+asyncpg://test:test@localhost:5432/test"

from src.extraction.chapter_fact_extractor import (  # noqa: E402
    RELATION_TYPE_VOCABULARY,
    _build_extraction_schema,
)
from src.extraction.context_summary_builder import (  # noqa: E402
    ContextSummaryBuilder,
)
from src.models.chapter_fact import ChapterFact  # noqa: E402


def test_schema_relation_type_enum():
    schema = _build_extraction_schema()
    defs = schema["$defs"]
    enum = defs["RelationshipFact"]["properties"]["relation_type"]["enum"]
    assert set(enum) == set(RELATION_TYPE_VOCABULARY)
    assert "父子" in enum and "医患" in enum


def test_character_roster_section():
    builder = ContextSummaryBuilder()
    facts = [
        ChapterFact.model_validate({
            "chapter_id": 1, "novel_id": "n",
            "characters": [
                {"name": "王二", "new_aliases": ["我", "李麻子"]},
                {"name": "陈清扬", "new_aliases": []},
            ],
        }),
        ChapterFact.model_validate({
            "chapter_id": 2, "novel_id": "n",
            "characters": [
                {"name": "王二", "new_aliases": ["李麻子"]},
                {"name": "陈清扬", "new_aliases": ["陈医生"]},
            ],
        }),
    ]
    section = builder._build_character_roster_section(facts)
    assert "已登记人物" in section
    assert "王二（别名：我、李麻子）" in section
    assert "陈清扬（别名：陈医生）" in section


def test_character_roster_empty():
    builder = ContextSummaryBuilder()
    assert builder._build_character_roster_section([]) == ""


def test_foreshadowing_ledger_pending_only():
    builder = ContextSummaryBuilder()
    facts = [
        ChapterFact.model_validate({
            "chapter_id": 3, "novel_id": "n",
            "foreshadowing": [
                {"name": "玉佩来历", "content": "神秘玉佩", "status": "pending"},
                {"name": "旧事", "content": "已回收", "status": "paid_off"},
            ],
        }),
        ChapterFact.model_validate({
            "chapter_id": 5, "novel_id": "n",
            "foreshadowing": [
                {"name": "玉佩来历", "content": "玉佩仍在", "status": "pending"},
            ],
        }),
    ]
    section = builder._build_foreshadowing_ledger_section(facts)
    assert "未回收伏笔" in section
    assert "玉佩来历" in section
    assert "旧事" not in section  # paid_off 不注入


def test_foreshadowing_ledger_empty():
    builder = ContextSummaryBuilder()
    assert builder._build_foreshadowing_ledger_section([]) == ""


def test_organization_ledger_section():
    builder = ContextSummaryBuilder()
    facts = [
        ChapterFact.model_validate({
            "chapter_id": 2, "novel_id": "n",
            "org_events": [
                {"org_name": "萧家", "org_type": "家族"},
                {"org_name": "云岚宗", "org_type": "宗门"},
            ],
        }),
        ChapterFact.model_validate({
            "chapter_id": 5, "novel_id": "n",
            "org_events": [
                {"org_name": "萧家", "org_type": "家族"},
            ],
        }),
    ]
    section = builder._build_organization_ledger_section(facts)
    assert "已登记组织" in section
    assert "萧家（家族）" in section
    assert "云岚宗（宗门）" in section


def test_organization_ledger_empty():
    builder = ContextSummaryBuilder()
    assert builder._build_organization_ledger_section([]) == ""
