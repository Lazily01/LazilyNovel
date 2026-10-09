"""同名但不同实物的道具不能在抽取与校验阶段被抹成一条。"""

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()
from src.extraction.chapter_fact_extractor.extractor import ChapterFactExtractor
from src.extraction.fact_validator import FactValidator
from src.models.chapter_fact import ChapterFact, ItemEventFact
from src.services.entity_aggregator import entity_list, item


def _two_tickets():
    return ChapterFact(
        novel_id="item-identity-test", chapter_id=1,
        item_events=[
            ItemEventFact(
                item_name="车票", item_type="车票", action="发现", actor="秦岚",
                description="今晚从排水沟捡到的干爽新票，放在口袋里",
            ),
            ItemEventFact(
                item_name="旧车票", item_type="车票", action="保存", actor="秦岚",
                description="三年前找到的湿旧票，放在床头柜抽屉里",
            ),
        ],
    )


def test_extraction_prompt_requests_physical_item_distinction():
    extractor = ChapterFactExtractor(llm=object())
    prompt = extractor._build_user_prompt(1, "新票在口袋，旧票在抽屉。", "")
    assert "同名但不同实物分别提取" in prompt
    assert "同名但来源、时间、状态或存放位置不同的实物" in extractor.system_template


def test_item_validator_preserves_distinct_tickets_and_actions():
    validated = FactValidator().validate(_two_tickets())
    assert [(event.item_name, event.action) for event in validated.item_events] == [
        ("车票", "发现"), ("旧车票", "保存"),
    ]


@pytest.mark.asyncio
async def test_entity_list_keeps_tickets_with_distinct_names(monkeypatch):
    fact = _two_tickets()

    async def facts(*_args, **_kwargs):
        return [fact]

    async def no_aliases(*_args, **_kwargs):
        return {}

    async def no_edit_markers(*_args):
        return None

    monkeypatch.setattr(entity_list, "_load_chapter_facts", facts)
    monkeypatch.setattr(entity_list, "build_alias_map", no_aliases)
    monkeypatch.setattr(item, "_load_chapter_facts", facts)
    monkeypatch.setattr(item, "build_alias_map", no_aliases)
    monkeypatch.setattr(item, "_apply_edit_markers", no_edit_markers)

    entities = await entity_list.get_all_entities("item-identity-test")
    assert {entity.name for entity in entities if entity.type == "item"} == {"车票", "旧车票"}

    new_ticket = await item.aggregate_item("item-identity-test", "车票")
    old_ticket = await item.aggregate_item("item-identity-test", "旧车票")
    assert "排水沟" in new_ticket.flow[0].description
    assert "床头柜" in old_ticket.flow[0].description
