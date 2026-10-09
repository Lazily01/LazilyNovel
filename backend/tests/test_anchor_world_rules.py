"""写前固定规则直接来自作者蓝图/圣经，不依赖图谱概念抽取。"""

import pytest

from app.core import database
from app.services import blueprint_service, memory_facts, story_service
from app.services.conversation_tools.anchors import (
    _build_blueprint_anchor,
    _build_writing_anchors,
)


class _ReadOnlySession:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None


def _stub_sources(monkeypatch, blueprint, bible):
    monkeypatch.setattr(database, "SessionLocal", _ReadOnlySession)
    monkeypatch.setattr(blueprint_service, "get_story_blueprint", lambda _db, _id: blueprint)
    monkeypatch.setattr(story_service, "get_story_bible", lambda _db, _id: bible)


@pytest.mark.asyncio
async def test_blueprint_rules_reach_prewrite_anchor_verbatim_and_take_precedence(monkeypatch):
    clock = "车站的时钟永远停在3点17分，但月台广播会报时，两者冲突。"
    _stub_sources(
        monkeypatch,
        {"version": 5, "rules": [clock, clock, "红线一旦出现，就预示着某人会消失。"]},
        {"world_rules": ["挂钟会走针。"]},
    )

    lines = await _build_blueprint_anchor(130, None)

    assert clock in "\n".join(lines)
    assert "蓝图原文" in lines[0]
    assert "挂钟会走针" not in "\n".join(lines)
    assert "\n".join(lines).count(clock) == 1


@pytest.mark.asyncio
async def test_author_original_rules_precede_blueprint_even_when_its_rules_are_nonempty(monkeypatch):
    source = (
        "两票绝非同一张。\n"
        "旧票B始终在家中床头柜抽屉，若要在车站出现，必须先写回家取出。\n"
        "挂钟永远停在3点17分，指针不再走动。"
    )
    _stub_sources(
        monkeypatch,
        {"rules": ["挂钟停在3点17分。", "广播整点报时。", "票券不会自动转移。"]},
        {"author_prompt": source, "world_rules": ["广播整点报时。"]},
    )

    lines = await _build_blueprint_anchor(131, 1)
    rendered = "\n".join(lines)

    assert "两票绝非同一张。" in rendered
    assert "旧票B始终在家中床头柜抽屉，若要在车站出现，必须先写回家取出。" in rendered
    assert rendered.index("两票绝非同一张。") < rendered.index("挂钟停在3点17分。")
    assert "作者原始输入" in lines[0]


@pytest.mark.asyncio
async def test_author_rules_reach_chapter_prewrite_context_without_graph(monkeypatch):
    _stub_sources(
        monkeypatch,
        {"rules": ["广播整点报时。"]},
        {"author_prompt": "两票绝非同一张。旧票B始终在家中床头柜抽屉。"},
    )

    async def empty_world(*_args, **_kwargs):
        return {}

    async def empty_people(*_args, **_kwargs):
        return set()

    async def empty_conditions(*_args, **_kwargs):
        return []

    monkeypatch.setattr(memory_facts, "get_story_world_state", empty_world)
    monkeypatch.setattr(memory_facts, "get_chapter_participants", empty_people)
    monkeypatch.setattr(memory_facts, "get_character_conditions", empty_conditions)

    _core, main = await _build_writing_anchors(131, "车站", "", chapter_number=4)

    assert "两票绝非同一张。" in main
    assert "旧票B始终在家中床头柜抽屉。" in main
    assert main.index("两票绝非同一张。") < main.index("广播整点报时。")


@pytest.mark.asyncio
async def test_bible_rules_survive_without_blueprint_or_graph_concepts(monkeypatch):
    rule = "候车厅只在车票日期对应的时刻开放。"
    _stub_sources(monkeypatch, None, {"world_rules": [rule]})

    async def empty_world(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(memory_facts, "get_story_world_state", empty_world)

    _core, main = await _build_writing_anchors(130, "候车厅", "", chapter_number=None)

    assert rule in main
    assert "故事圣经原文" in main


@pytest.mark.asyncio
async def test_rules_survive_graph_read_failure_and_invalid_blueprint_rule_shape(monkeypatch):
    rule = "红线一旦出现，就预示着某人会消失。"
    _stub_sources(monkeypatch, {"rules": "不是规则列表"}, {"world_rules": [rule]})

    async def broken_world(*_args, **_kwargs):
        raise RuntimeError("图谱暂不可用")

    monkeypatch.setattr(memory_facts, "get_story_world_state", broken_world)

    _core, main = await _build_writing_anchors(130, "红线", "", chapter_number=None)

    assert rule in main
    assert "故事圣经原文" in main


@pytest.mark.asyncio
async def test_bible_read_failure_does_not_discard_other_blueprint_anchors(monkeypatch):
    _stub_sources(monkeypatch, {"version": 7}, {})

    def broken_bible(_db, _id):
        raise RuntimeError("圣经暂不可用")

    monkeypatch.setattr(story_service, "get_story_bible", broken_bible)

    lines = await _build_blueprint_anchor(130, None)

    assert "蓝图版本：v7" in "\n".join(lines)


@pytest.mark.asyncio
async def test_rule_anchor_has_explicit_budget_and_does_not_drop_first_rule(monkeypatch):
    first = "时钟永远停在3点17分。"
    rules = [first] + [f"第{i}条：" + "不可改变的设定。" * 20 for i in range(1, 10)]
    _stub_sources(monkeypatch, {"rules": rules}, {})

    lines = await _build_blueprint_anchor(130, None)
    rule_lines = [line for line in lines if "固定世界规则" in line]

    assert first in rule_lines[0]
    assert len("\n".join(rule_lines)) <= 650
    assert "未全部注入" in "\n".join(rule_lines)


@pytest.mark.asyncio
async def test_oversized_rule_is_not_injected_as_a_misleading_fragment(monkeypatch):
    rule = "甲" * 539 + "时钟永远停在3点17分，不得走针。"
    _stub_sources(monkeypatch, {"rules": [rule]}, {})

    lines = await _build_blueprint_anchor(130, None)

    assert not any(line.startswith("固定世界规则（蓝图原文）：") for line in lines)
    assert "未全部注入" in "\n".join(lines)
    assert "原文节选" not in "\n".join(lines)


@pytest.mark.asyncio
async def test_later_act_chapter_receives_its_own_story_goal_and_beats(monkeypatch):
    blueprint = {
        "length_type": "long",
        "acts": [
            {"name": "第一篇", "volumes": [{
                "name": "第一卷", "range": [1, 5], "goal": "第一卷目标",
                "chapters": [{"number": 5, "story": "第一篇结局"}],
            }]},
            {"name": "第二篇", "volumes": [{
                "name": "第二卷", "range": [6, 10], "goal": "第二卷独有目标",
                "chapters": [{"number": 10, "story": "第十章独有故事"}],
            }]},
        ],
    }
    _stub_sources(monkeypatch, blueprint, {})
    async def no_conditions(*_args, **_kwargs):
        return []
    monkeypatch.setattr(memory_facts, "get_character_conditions", no_conditions)

    rendered = "\n".join(await _build_blueprint_anchor(131, 10))

    assert "本章要讲的故事：第十章独有故事" in rendered
    assert "本卷目标：第二卷独有目标" in rendered
    assert "第一篇结局" not in rendered


@pytest.mark.asyncio
@pytest.mark.parametrize("world", [{}, {"characters": [{"name": "林夏"}]}])
async def test_chapter_observations_reach_writer_without_blueprint_or_bible(monkeypatch, world):
    from app.services.conversation_tools import anchors

    _stub_sources(monkeypatch, None, {})
    monkeypatch.setattr(anchors, "_linked_draft_author_prompt", lambda *_args: "")
    reads = []

    async def previous_participants(*_args, **_kwargs):
        return {"林夏"}

    async def saved_world(*_args, **_kwargs):
        return world

    async def no_conditions(*_args, **_kwargs):
        return []

    async def no_profile(*_args, **_kwargs):
        return None

    async def previous_affect(story_id, chapter, *, verified_only):
        assert verified_only
        reads.append(("affect", story_id, chapter))
        return [{"name": "林夏", "chapter": chapter, "emotions": [], "attitudes": [{
            "target": "乔然", "label": "戒备", "basis": "behavior",
            "evidence": "林夏没有把钥匙交给乔然。",
        }]}]

    async def previous_local(story_id, chapter, *, verified_only):
        assert verified_only
        reads.append(("local", story_id, chapter))
        return [{"name": "司机", "chapter": chapter, "evidence": "司机靠在车门边等候。"}]

    monkeypatch.setattr(memory_facts, "get_chapter_participants", previous_participants)
    monkeypatch.setattr(memory_facts, "get_story_world_state", saved_world)
    monkeypatch.setattr(memory_facts, "get_character_conditions", no_conditions)
    monkeypatch.setattr(memory_facts, "get_character_profile", no_profile)
    monkeypatch.setattr(memory_facts, "get_character_event_history", no_conditions)
    monkeypatch.setattr(memory_facts, "get_chapter_affect_hints", previous_affect)
    monkeypatch.setattr(memory_facts, "get_local_participant_hints", previous_local)

    _core, main = await _build_writing_anchors(9999, "林夏等候", "", "林夏", chapter_number=5)

    assert "第4章 林夏 对乔然：戒备" in main
    assert "林夏没有把钥匙交给乔然。" in main
    assert "第4章 司机；原句：司机靠在车门边等候。" in main
    assert "不是永久性格或善恶规则" in main
    assert "不因同职业/称呼就认定跨章同一人" in main
    assert reads == [("affect", 9999, 4), ("local", 9999, 4)]
