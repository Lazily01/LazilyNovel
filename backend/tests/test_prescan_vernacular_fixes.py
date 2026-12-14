"""Regressions from testing real-world novel extraction (许三观卖血记)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from app.core.config import settings as _settings  # noqa: E402

_settings.database_url = "postgresql+asyncpg://test:test@localhost:5432/test"


def test_get_llm_client_defaults_analysis_thinking_budget_to_zero(monkeypatch):
    from src.db import main_app_bridge
    from src.infra import llm_client

    monkeypatch.delenv("ANALYSIS_THINKING_BUDGET", raising=False)
    llm_client.invalidate_llm_client()
    monkeypatch.setattr(
        main_app_bridge,
        "fetch_active_text_endpoint_sync",
        lambda: {
            "id": 999,
            "base_url": "https://ark.cn-beijing.volces.com/api/coding/v3",
            "api_key": "test-key",
            "model": "deepseek-v4-flash",
            "protocol": "openai",
            "capabilities": {"disable_thinking": True, "thinks_by_default": True},
            "thinking_budget": 2048,
        },
    )
    client = llm_client.get_llm_client()
    assert client.thinking_budget == 0
    llm_client.invalidate_llm_client()


def test_prescan_phase1_filters_vernacular_pronouns_possessives_and_guan_false_locations():
    from src.extraction.entity_pre_scanner import EntityPreScanner

    sample_paragraphs = [
        '许三观回到村里，对一乐说：“我要去喝井水。”',
        '许三观说：“你也常去卖血吗？”',
        '许玉兰说：“我不知道。”许玉兰对许三观说：“别去了。”',
        '那个人说：“我也要跟着去。”',
        '他们几个跟着许三观走过去，看到许三观还站在那儿，指着许三观笑。',
        '二乐的队长说：“你去到医院门口等着。”',
        '在西边的十字路口，有一家名叫解放的饭店。',
    ]
    full_text = "\n".join(sample_paragraphs * 5)
    scanner = EntityPreScanner()
    entries = scanner._phase1_scan(sample_paragraphs * 5, ["第一章"], full_text)
    by_name = {e.name: e for e in entries}

    # Real person names stay present
    assert "许三观" in by_name and by_name["许三观"].entity_type == "person"
    assert "许玉兰" in by_name and by_name["许玉兰"].entity_type == "person"

    # Function-char + name phrases must NOT be classified as Daoist temple "观" locations
    for false_loc in ("着许三观", "到许三观", "是许三观", "了许三观", "到医院"):
        assert false_loc not in by_name, f"{false_loc} should not leak as entity"

    # Vernacular pronouns/prepositions & restaurant naming must NOT become high-confidence persons
    for false_person in ("我要", "你知", "对一乐", "对许玉兰", "那个人", "二乐的队长", "解放"):
        entry = by_name.get(false_person)
        assert entry is None or entry.entity_type != "person", f"{false_person} wrongly tagged as person: {entry}"


@pytest.mark.asyncio
async def test_prescan_skips_front_and_back_matter_prefaces(monkeypatch):
    from src.db import main_app_bridge
    from src.extraction.entity_pre_scanner import EntityPreScanner

    monkeypatch.setattr(main_app_bridge, "to_main_story_id", lambda nid: int(nid))

    async def fake_fetch(_story_id):
        return [
            {"title": "自序", "novel_content": "<p>作者自序提到李孝清。</p>"},
            {"title": "再版自序", "novel_content": "<p>再版自序。</p>"},
            {"title": "", "novel_content": "<p>许三观去城里丝厂做送茧工。</p>"},
            {"title": "德文版自序", "novel_content": "<p>德文版自序。</p>"},
        ]

    monkeypatch.setattr(main_app_bridge, "fetch_chapters", fake_fetch)
    scanner = EntityPreScanner()
    chapters, titles = await scanner._load_chapters("192")
    assert chapters == ["许三观去城里丝厂做送茧工。"]
    assert titles == [""]


def test_ingest_dictionary_blocks_deictics_and_possessives_while_keeping_named_kinship():
    from collections import defaultdict
    from src.services.alias_resolver.ingest_dictionary import ingest_entity_dictionary
    from src.services.alias_resolver.union_find import _UnionFind

    uf = _UnionFind()
    freq = defaultdict(int)
    dict_primary_names = set()
    alias_to_dict_primary = {}
    rows = [
        {"name": "那个人", "entity_type": "person", "frequency": 27, "aliases": []},
        {"name": "二乐的队长", "entity_type": "person", "frequency": 30, "aliases": []},
        {"name": "三叔", "entity_type": "person", "frequency": 40, "aliases": []},
    ]
    ingest_entity_dictionary(rows, uf, freq, dict_primary_names, alias_to_dict_primary, lambda *_: None)

    assert "那个人" not in dict_primary_names
    assert "二乐的队长" not in dict_primary_names
    assert "三叔" in dict_primary_names
