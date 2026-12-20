"""百科里的第 0 章是作者设定，不是正文出场，也不是幻觉人物。"""

import pytest


@pytest.mark.asyncio
async def test_planning_entries_remain_visible_without_fake_text_appearance(monkeypatch):
    from src.db import world_structure_store
    from src.extraction import fact_validator
    from src.services import encyclopedia_service, hallucination_filter
    from src.services import alias_resolver, org_alias_resolver

    facts = [{"fact": {
        "chapter_id": 0,
        "characters": [{"name": "秦岚", "appearance": "旧车站清洁工"}],
        "new_concepts": [{"name": "红线", "category": "规则", "definition": "出现后有人失踪"}],
    }}]
    candidates_seen = []

    async def empty_mapping(*args):
        return {}

    async def ungrounded(*args):
        candidates_seen.extend(args[1])
        return set(args[1])

    async def no_world(*args):
        return None

    monkeypatch.setattr(alias_resolver, "build_alias_map", empty_mapping)
    monkeypatch.setattr(org_alias_resolver, "build_org_alias_map", empty_mapping)
    monkeypatch.setattr(hallucination_filter, "get_ungrounded_persons", ungrounded)
    monkeypatch.setattr(world_structure_store, "load", no_world)
    monkeypatch.setattr(fact_validator, "get_name_variant_hint", lambda *args: None)

    async def load_facts(*args):
        return facts

    async def no_overrides(*args):
        return {}, {}, set()

    monkeypatch.setattr(encyclopedia_service, "_load_facts_with_chapter_num", load_facts)
    monkeypatch.setattr(encyclopedia_service, "_load_concept_overrides", no_overrides)

    entries = {entry["name"]: entry for entry in await encyclopedia_service.get_encyclopedia_entries("qa")}
    assert candidates_seen == []
    assert (entries["秦岚"]["chapter_count"], entries["秦岚"]["first_chapter"]) == (0, 0)
    assert (entries["红线"]["chapter_count"], entries["红线"]["first_chapter"]) == (0, 0)

    facts.append({"fact": {
        "chapter_id": 1,
        "characters": [{"name": "秦岚", "appearance": "站在月台"}],
        "new_concepts": [{"name": "红线", "category": "规则", "definition": "出现后有人失踪"}],
    }})
    entries = {entry["name"]: entry for entry in await encyclopedia_service.get_encyclopedia_entries("qa")}
    assert (entries["秦岚"]["chapter_count"], entries["秦岚"]["first_chapter"]) == (1, 1)
    assert (entries["红线"]["chapter_count"], entries["红线"]["first_chapter"]) == (1, 1)
