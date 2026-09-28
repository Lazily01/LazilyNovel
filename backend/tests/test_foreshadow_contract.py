"""伏笔回收证据合同与稳定键测试 (FORESHADOW_PAYOFF_CONTRACT.md)."""
import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.db import entity_override_store
from src.models.chapter_fact import ChapterFact, ForeshadowingFact
from src.services import foreshadowing_service


@pytest.mark.asyncio
async def test_stable_canonical_id_and_source_chapter_assigned(monkeypatch):
    """验证为伏笔生成唯一的稳定标识 (story_id:source_chapter:canonical_name)。"""
    facts = [
        ChapterFact(
            novel_id="201", chapter_id=1,
            foreshadowing=[
                ForeshadowingFact(name="神秘铁盒的秘密", content="床底下有一个锁着的铁盒", status="pending"),
            ],
        ),
        ChapterFact(
            novel_id="201", chapter_id=2,
            foreshadowing=[
                ForeshadowingFact(name="神秘铁盒", content="铁盒上的符文若隐若现", status="pending"),
            ],
        ),
    ]

    async def load_facts(*_args, chapter_end=None):
        return [f for f in facts if chapter_end is None or f.chapter_id <= chapter_end]

    async def no_overrides(*_args):
        return []

    monkeypatch.setattr(foreshadowing_service, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(entity_override_store, "load_overrides", no_overrides)
    foreshadowing_service.invalidate_fs_cache("201")

    items = await foreshadowing_service.get_foreshadowing_list("201", include_planned=False)
    assert len(items) == 1
    item = items[0]
    assert item["canonical_name"] == "神秘铁盒"
    assert item["source_chapter"] == 1
    assert item["canonical_id"] == "201:1:神秘铁盒"
    assert item["status"] == "pending"


@pytest.mark.asyncio
async def test_premature_same_chapter_payoff_is_held_as_pending(monkeypatch):
    """契约：同章首次出现的伏笔声称 paid_off，因无更早章节正文埋设，一律保守保留为 pending。"""
    facts = [
        ChapterFact(
            novel_id="202", chapter_id=2,
            foreshadowing=[
                ForeshadowingFact(
                    name="古剑剑灵",
                    content="拔出古剑发现剑灵已苏醒",
                    status="paid_off",
                    payoff_evidence="剑身震颤，青光大作",
                ),
            ],
        ),
    ]

    async def load_facts(*_args, chapter_end=None):
        return facts

    async def no_overrides(*_args):
        return []

    monkeypatch.setattr(foreshadowing_service, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(entity_override_store, "load_overrides", no_overrides)
    foreshadowing_service.invalidate_fs_cache("202")

    items = await foreshadowing_service.get_foreshadowing_list("202", include_planned=False)
    assert len(items) == 1
    assert items[0]["status"] == "pending"  # 降级为待回收，拒绝未埋即收


@pytest.mark.asyncio
async def test_valid_cross_chapter_payoff_carries_evidence_and_canonical_id(monkeypatch):
    """跨章正当回收：早章埋设（章1），后章回收（章3），正确标记为 paid_off 并保留引句。"""
    facts = [
        ChapterFact(
            novel_id="203", chapter_id=1,
            foreshadowing=[
                ForeshadowingFact(name="密信的内容", content="父亲留下一封泛黄密信", status="pending"),
            ],
        ),
        ChapterFact(
            novel_id="203", chapter_id=3,
            foreshadowing=[
                ForeshadowingFact(
                    name="密信的内容",
                    content="拆开密信，得知身世真相",
                    status="paid_off",
                    payoff_evidence="信上墨迹写道：吾儿非凡骨，乃天界遗孤",
                    resolution="解开主角身世之谜",
                ),
            ],
        ),
    ]

    async def load_facts(*_args, chapter_end=None):
        return facts

    async def no_overrides(*_args):
        return []

    monkeypatch.setattr(foreshadowing_service, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(entity_override_store, "load_overrides", no_overrides)
    foreshadowing_service.invalidate_fs_cache("203")

    items = await foreshadowing_service.get_foreshadowing_list("203", include_planned=False)
    assert len(items) == 1
    item = items[0]
    assert item["status"] == "paid_off"
    assert item["source_chapter"] == 1
    assert item["canonical_id"] == "203:1:密信"
    assert "天界遗孤" in item["payoff_evidence"]
    assert item["resolution"] == "解开主角身世之谜"
