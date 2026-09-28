"""正文时间线不能把第 0 章创作规划当作已经发生的剧情。"""

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.db import chapter_fact_store  # noqa: E402
from src.models.chapter_fact import ChapterFact  # noqa: E402
from src.services.visualization_service import timeline  # noqa: E402


@pytest.mark.asyncio
async def test_timeline_contains_only_written_events(monkeypatch):
    facts = [
        ChapterFact(
            novel_id="130", chapter_id=0,
            events=[{"summary": "结局规划", "type": "规划", "participants": ["秦岚"]}],
            relationships=[{"person_a": "秦岚", "person_b": "秦川", "relation_type": "亲属"}],
        ),
        ChapterFact(
            novel_id="130", chapter_id=1,
            events=[{"summary": "秦岚捡到车票", "type": "其他", "participants": ["秦岚"]}],
            relationships=[
                {"person_a": "秦岚", "person_b": "秦川", "relation_type": "兄妹"},
                {"person_a": "秦岚", "person_b": "老陈", "relation_type": "熟人"},
            ],
        ),
    ]

    async def load_facts(*_args):
        return facts

    async def load_scenes(*_args):
        return []

    monkeypatch.setattr(timeline, "_load_facts_in_range", load_facts)
    monkeypatch.setattr(chapter_fact_store, "get_all_scenes", load_scenes)

    data = await timeline.get_timeline_data("130", 1, 1)
    assert [(event["chapter"], event["summary"]) for event in data["events"]] == [
        (1, "秦岚捡到车票"),
        (1, "秦岚 与 老陈 建立熟人关系"),
    ]
