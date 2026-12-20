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
    assert "待核伏笔候选" in section
    assert "玉佩来历" in section
    assert "旧事" not in section  # 孤立的 paid_off 不制造新的待回收问题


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


# ── 抽取调用链的回归守卫（2026-09-20）──────────────────────────────────
# 教训：引文块过滤加进 post_validate 后，直接单测 post_validate 是绿的，
# 但真跑抽取时 `_call_and_parse` 里那个参数名不存在 → 每章两次尝试全挂、
# 报 "name 'chapter_text' is not defined"。所以这里必须**穿过抽取器**测。

_VERSE_CHAPTER = """却说黛玉同姊妹们至王夫人处，见王夫人与兄嫂处的来使计议家务．
    贾不假，白玉为堂金作马．
    阿房宫，三百里，住不下金陵一个史．
    东海缺少白玉床，龙王来请金陵王．
"""


class _FakeLLM:
    """只回一个固定 JSON 的假客户端（不联网），用来走通调用链。"""

    def __init__(self, payload: dict):
        self.payload = payload
        self.calls = 0

    async def generate(self, **kwargs):
        self.calls += 1
        from src.infra.llm_client import LlmUsage

        # 结构化输出路径直接吃 dict（返回 JSON 字符串会被判为「非 dict」）
        return dict(self.payload), LlmUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2)


def test_extractor_call_path_drops_verse_only_location():
    import asyncio

    from src.extraction.chapter_fact_extractor import ChapterFactExtractor

    llm = _FakeLLM({
        "characters": [{"name": "黛玉"}, {"name": "王夫人"}],
        "locations": [
            {"name": "王夫人处", "type": "房间"},
            {"name": "阿房宫", "type": "建筑"},
            {"name": "东海", "type": "海域"},
        ],
    })
    extractor = ChapterFactExtractor(llm)
    fact, _usage, _meta = asyncio.run(
        extractor.extract(novel_id="n1", chapter_id=4, chapter_text=_VERSE_CHAPTER)
    )
    assert llm.calls == 1  # 一次成功，没有走重试
    assert sorted(loc.name for loc in fact.locations) == ["王夫人处"]
