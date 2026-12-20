"""架构级连续性与质量保障回归测试（覆盖真实跨章闭环缺陷）."""
from __future__ import annotations

import copy
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.services.outline_service import serialize_outline
from shared.models.chapter import Chapter, FACTS_SYNC_PENDING_HASH
from shared.models.story import Story, Volume
from shared.models.user import User, UserRole, UserStatus


@pytest.fixture()
def isolated_db():
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


def _seed_story(*, story_id: int, length_type: str, planned_chapters: int) -> int:
    with SessionLocal() as db:
        if not db.get(User, 1):
            db.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active))
            db.flush()
        nodes = [{"id": "v1", "text": "第一卷", "order": 0, "parentId": None}]
        for idx in range(1, planned_chapters + 1):
            nodes.append({"id": f"c{idx}", "text": f"第{idx}章：节点{idx}", "order": idx, "parentId": "v1"})
        story = Story(
            id=story_id,
            user_id=1,
            title=f"{length_type}-{planned_chapters}",
            length_type=length_type,
            plots=serialize_outline(nodes) if planned_chapters else None,
        )
        db.add(story)
        db.commit()
    return story_id


def test_short_story_policy_distinguishes_single_vs_multichapter(isolated_db, monkeypatch):
    from app.core import background
    from app.routers import chapters as chapters_router
    from app.services import memory_facts
    from app.services.conversation_tools.writing._commit import commit_chapter_html

    single_id = _seed_story(story_id=71001, length_type="short", planned_chapters=1)
    multi_id = _seed_story(story_id=71002, length_type="short", planned_chapters=6)

    assert memory_facts.should_skip_auto_fact_extraction(single_id) is True
    assert memory_facts.should_skip_auto_fact_extraction(multi_id) is False
    assert "默认未开启" in memory_facts.sync_receipt_message(single_id, auto_sync=True)
    assert "记忆同步已排入后台" in memory_facts.sync_receipt_message(multi_id, auto_sync=True)

    commit_chapter_html(
        story_id=single_id, user_id=1, chapter_number=1,
        html="<p>单章短篇正文。</p>", expected_content_version=0, auto_sync=True,
    )
    commit_chapter_html(
        story_id=multi_id, user_id=1, chapter_number=1,
        html="<p>八章短篇首章正文。</p>", expected_content_version=0, auto_sync=True,
    )
    with SessionLocal() as db:
        single_ch = db.query(Chapter).filter_by(story_id=single_id, chapter_number=1).one()
        multi_ch = db.query(Chapter).filter_by(story_id=multi_id, chapter_number=1).one()
        assert single_ch.facts_content_hash is None
        assert multi_ch.facts_content_hash == FACTS_SYNC_PENDING_HASH

    spawned: list = []
    monkeypatch.setattr(background, "spawn", lambda coro, **_kw: spawned.append(coro))
    chapters_router._schedule_chapter_facts(single_id, 1)
    assert spawned == []
    chapters_router._schedule_chapter_facts(multi_id, 1)
    assert len(spawned) == 1
    for coro in spawned:
        coro.close()


def test_graph_routes_default_to_light_review_and_allow_explicit_deep(isolated_db):
    story_id = _seed_story(story_id=71003, length_type="short", planned_chapters=2)
    with SessionLocal() as db:
        vol = Volume(story_id=story_id, volume_number=1, title="第一卷")
        db.add(vol)
        db.flush()
        ch = Chapter(
            story_id=story_id, user_id=1, volume_id=vol.id, chapter_number=1,
            title="第1章", novel_content="<p>林澈离开地铁站。</p>",
        )
        db.add(ch)
        db.commit()
        ch_id = ch.id

    calls: list[dict] = []

    async def fake_start(sid, **kwargs):
        calls.append({"story_id": sid, **kwargs})
        return "task-x", ""

    client = TestClient(app)
    with patch("app.routers.graph.memory_facts.start_fact_extraction", fake_start):
        r1 = client.post(f"/api/stories/{story_id}/build-graph?force=true")
        r2 = client.post(f"/api/stories/{story_id}/chapters/{ch_id}/build-graph")
        r3 = client.post(f"/api/stories/{story_id}/chapters/{ch_id}/build-graph?deep_review=true")
        r4 = client.post(f"/api/stories/{story_id}/memory-chain/backfill")

    assert all(r.status_code == 200 for r in (r1, r2, r3, r4))
    assert calls[0]["deep_review"] is False
    assert calls[1]["deep_review"] is False and calls[1]["force"] is True
    assert calls[2]["deep_review"] is True
    assert calls[3]["deep_review"] is False and calls[3]["target_chapters"] == [1]


@pytest.mark.asyncio
async def test_start_fact_extraction_registers_missing_analyzer_chapters_before_backfill(monkeypatch):
    from app.services import memory_facts
    from src.db import chapter_store, novel_store
    from src.services import analysis_service as asvc

    events: list[str] = []

    async def ok_novel(_nid):
        events.append("novel")
        return True

    async def no_plan(_sid):
        events.append("plan")

    async def fake_list(_nid):
        events.append("list")
        return [{"chapter_num": 1}, {"chapter_num": 2}]

    async def fake_register(nid, nums):
        events.append(f"register:{nid}:{nums}")
        return 2

    class FakeService:
        async def start(self, novel_id, start, end, **_kw):
            events.append(f"start:{novel_id}:{start}:{end}")
            return "task-ok"

    monkeypatch.setattr(novel_store, "ensure_novel_row", ok_novel)
    monkeypatch.setattr(memory_facts, "sync_author_plan_to_analyzer", no_plan)
    monkeypatch.setattr(chapter_store, "list_chapters", fake_list)
    monkeypatch.setattr(chapter_store, "ensure_chapters_registered", fake_register)
    monkeypatch.setattr(asvc, "get_analysis_service", lambda: FakeService())

    tid, err = await memory_facts.start_fact_extraction(
        195, chapter_start=1, chapter_end=2, force=True, target_chapters=[1, 2], deep_review=False,
    )
    assert tid == "task-ok" and err == ""
    assert events.index("register:195:[1, 2]") < events.index("start:195:1:2")


def test_prescan_merge_drops_unclassified_unknown_tail_outside_sent_batch():
    from src.extraction.entity_pre_scanner import EntityPreScanner
    from src.models.entity_dict import EntityDictEntry

    scanner = EntityPreScanner()
    cands = [
        EntityDictEntry(name="林澈", entity_type="unknown", frequency=30, source="dialogue"),
        EntityDictEntry(name="塞进", entity_type="unknown", frequency=4, source="freq"),
        EntityDictEntry(name="脚步", entity_type="unknown", frequency=4, source="freq"),
        EntityDictEntry(name="沈老板", entity_type="unknown", frequency=2, source="naming"),
    ]
    merged = scanner._merge_llm_results(
        cands,
        {"entities": [{"name": "林澈", "type": "person", "confidence": "high"}], "alias_groups": []},
        sent_names={"林澈"},
    )
    assert [c.name for c in merged] == ["林澈", "沈老板"]


def test_post_validate_fixes_adjacent_and_vertical_spatial_errors():
    from src.extraction.post_validate import apply_deterministic_fixes
    from src.models.chapter_fact import ChapterFact, LocationFact, SpatialRelationship

    fact = ChapterFact(
        chapter_id=6,
        novel_id="195",
        locations=[
            LocationFact(name="维修通道", type="通道"),
            LocationFact(name="核心机房", type="机房"),
            LocationFact(name="监控室", type="房间"),
            LocationFact(name="地铁站", type="建筑"),
            LocationFact(name="旧变电站", type="建筑"),
            LocationFact(name="地下室", type="地下室"),
            LocationFact(name="西厢", type="建筑"),
            LocationFact(name="地下二层", type="楼层"),
            LocationFact(name="核心室D-07", type="房间"),
            LocationFact(name="档案间", type="房间"),
        ],
        spatial_relationships=[
            SpatialRelationship(
                source="维修通道", target="核心机房", relation_type="contains",
                value="维修通道位于核心机房边上", narrative_evidence="核心机房边上有一条维修通道",
            ),
            SpatialRelationship(
                source="监控室", target="核心机房", relation_type="direction",
                value="south_of", narrative_evidence="核心在底下，电最密的地方",
            ),
            SpatialRelationship(
                source="地铁站", target="旧变电站", relation_type="direction",
                value="north_of", narrative_evidence="地铁站南边是旧变电站",
            ),
            SpatialRelationship(
                source="地下室", target="西厢", relation_type="contains",
                value="地下室在西厢偏门下方", narrative_evidence="木楼梯烧塌的残架斜靠在地下室口",
            ),
            SpatialRelationship(
                source="地下二层", target="核心室D-07", relation_type="contains",
                value="核心室D-07位于地下二层", narrative_evidence="库房编号D-07，在核心室隔壁",
            ),
            SpatialRelationship(
                source="地下二层", target="档案间", relation_type="contains",
                value="档案间位于地下二层", narrative_evidence="地下二层，档案间的。",
            ),
        ],
    )
    apply_deterministic_fixes(fact)
    by_pair = {(sr.source, sr.target): sr for sr in fact.spatial_relationships}
    assert by_pair[("维修通道", "核心机房")].relation_type == "adjacent"
    assert by_pair[("监控室", "核心机房")].value == "below"
    assert by_pair[("地铁站", "旧变电站")].value == "north_of"
    assert by_pair[("地下室", "西厢")].relation_type == "direction"
    assert by_pair[("地下室", "西厢")].value == "below"
    assert by_pair[("地下二层", "核心室D-07")].relation_type == "contains"
    assert by_pair[("地下二层", "档案间")].relation_type == "contains"


def test_build_item_alias_map_merges_unique_cross_chapter_shortening_without_collapsing_distinct():
    from src.models.chapter_fact import ChapterFact, ItemEventFact
    from src.services.alias_resolver.cleaning import build_item_alias_map

    merged = build_item_alias_map([
        ChapterFact(chapter_id=1, novel_id="195", item_events=[ItemEventFact(item_name="旧手表", item_type="手表", action="赠予")]),
        ChapterFact(chapter_id=4, novel_id="195", item_events=[ItemEventFact(item_name="手表", item_type="手表", action="使用")]),
    ])
    assert merged == {"手表": "旧手表"}

    distinct_same_ch = build_item_alias_map([
        ChapterFact(chapter_id=1, novel_id="130", item_events=[
            ItemEventFact(item_name="车票", item_type="车票", action="发现"),
            ItemEventFact(item_name="旧车票", item_type="车票", action="保存"),
        ]),
    ])
    assert distinct_same_ch == {}

    contrasting_modifiers = build_item_alias_map([
        ChapterFact(chapter_id=1, novel_id="130", item_events=[ItemEventFact(item_name="旧车票", item_type="车票", action="保存")]),
        ChapterFact(chapter_id=2, novel_id="130", item_events=[ItemEventFact(item_name="新车票", item_type="车票", action="获得")]),
        ChapterFact(chapter_id=3, novel_id="130", item_events=[ItemEventFact(item_name="车票", item_type="车票", action="使用")]),
    ])
    assert contrasting_modifiers == {}


@pytest.mark.asyncio
async def test_consistency_world_state_dedups_relations_tracks_custody_and_normalizes_quotes(monkeypatch):
    from src.models.chapter_fact import ChapterFact, EventFact, ItemEventFact, RelationshipFact
    from src.services import consistency_service as cs

    facts = [
        ChapterFact(
            chapter_id=1, novel_id="195",
            events=[EventFact(type="其他", summary="林澈把旧手表戴到妹妹腕上后离开", actor="林澈", evidence="从口袋里掏出那只旧表，戴到她腕子上")],
            relationships=[RelationshipFact(person_a="林澈", person_b="白露", relation_type="熟人")],
            item_events=[ItemEventFact(item_name="旧手表", item_type="手表", action="赠予", actor="林澈", recipient="林小雨", description="戴到小雨腕上，秒针还在走")],
        ),
        ChapterFact(
            chapter_id=2, novel_id="195",
            events=[EventFact(type="其他", summary="同行前往电台", actor="林澈", evidence="两个人沿着墙根走")],
            relationships=[RelationshipFact(person_a="白露", person_b="林澈", relation_type="熟人")],
        ),
    ]

    async def empty_entities(*_args, **_kwargs):
        return []

    async def empty_fs(*_args, **_kwargs):
        return []

    async def load_facts(*_args, **_kwargs):
        return facts

    monkeypatch.setattr(cs, "get_all_entities", empty_entities)
    monkeypatch.setattr(cs, "get_foreshadowing_list", empty_fs)
    monkeypatch.setattr(cs, "_load_chapter_facts", load_facts)

    ws = await cs.load_world_state("195", chapter_end=2, focus_text="他低头看了眼腕上的手表。")
    assert ws.count("↔") == 1
    assert "当前转交→林小雨" in ws
    assert "重要道具最新归属与状态账本" in ws
    assert "上一章末现状" in ws

    # 即使第2章完全不提道具名或换用泛称，只要涉及交接/接收角色也要弹出关键保管账本
    ws_by_actor = await cs.load_world_state("195", chapter_end=2, focus_text="林澈推开走廊的木门。")
    assert "重要道具最新归属与状态账本" in ws_by_actor
    assert "旧手表（第1章）：赠予→林小雨" in ws_by_actor

    body = "电梯门合拢的瞬间，她的声音传进来：“你爸在——铁皮屋，第二间——”"
    raw = (
        '[{"sentence":"白露说：“你爸在——铁皮屋，第二间——”",'
        '"issue":"信息权限矛盾",'
        '"evidence":"第1章原文：“从口袋里掏出那只旧表，戴到她腕子上”；正文：“无关”",'
        '"severity":"high"},'
        '{"sentence":"电梯门合拢的瞬间","issue":"无冲突，故不报。","severity":"low"}]'
    )
    parsed = cs._parse_findings(raw, body, ws)
    assert len(parsed) == 1
    assert parsed[0]["sentence"] == "“你爸在——铁皮屋，第二间——”"
    assert parsed[0]["evidence"] == "从口袋里掏出那只旧表，戴到她腕子上"
    assert "verification_note" not in parsed[0]

    # 结构化 JSON 对象输出（先写核查结论再给 findings 数组）与截断对象报错均应兼容
    wrapped = (
        '{"custody_and_state_scan":"旧手表已赠予林小雨却重回林澈腕上",'
        '"findings":[{"sentence":"“你爸在——铁皮屋，第二间——”","issue":"归属冲突",'
        '"evidence":"旧手表（第1章）：赠予→林小雨","severity":"high"}]}'
    )
    wrapped_parsed = cs._parse_findings(wrapped, body, ws)
    assert len(wrapped_parsed) == 1
    assert wrapped_parsed[0]["evidence"] == "旧手表（第1章）：赠予→林小雨"
    with pytest.raises(ValueError):
        cs._parse_findings('{"custody_and_state_scan":"未完成', body, ws)


def test_tier_b_triggers_on_custody_risk_without_changing_ordinary_default():
    from app.services.chapter_tier_b import semantic_check_reason

    assert semantic_check_reason(chapter_number=2, hard_failed=0, key_chapters={1, 8}) is None
    reason = semantic_check_reason(chapter_number=2, hard_failed=0, key_chapters={1, 8}, has_custody_risk=True)
    assert reason is not None and "离手" in reason


def test_brick_paragraph_normalization_and_objective_slop_code():
    from app.services.chapter_quality_controller import ChapterQualitySnapshot, QualityItem, objective_slop_items
    from app.services.chapter_text import normalize_brick_paragraphs

    brick = ("“你到底是什么人。”林澈没答。他盯着白露看了一会儿，左手按在刀柄上，指节微微泛白。" * 10)
    full = "\n\n".join([brick, brick, brick])
    assert len(full) > 900
    fixed, count = normalize_brick_paragraphs(full)
    assert count == 3
    paras = [p for p in fixed.split("\n\n") if p.strip()]
    assert len(paras) >= 12
    assert max(len(p) for p in paras) <= 180
    assert fixed.replace("\n", "") == full.replace("\n", "")

    short_fixture = "另一个人推门走进档案室，取走了封存的物证。" * 12
    untouched, c2 = normalize_brick_paragraphs(short_fixture)
    assert c2 == 0 and untouched == short_fixture

    snap = ChapterQualitySnapshot(
        text="样本",
        items=(
            QualityItem(code="longest_paragraph", severity="style", message="最长段过长"),
            QualityItem(code="style_para_max", severity="style", message="超过120字"),
        ),
    )
    assert len(objective_slop_items(snap)) == 2


@pytest.mark.asyncio
async def test_stream_chapter_body_collapses_remaining_chunks_after_front_overshoot(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import stream_chapter_body

    requests = []

    async def fake_stream(messages, _cfg, **kwargs):
        idx = len(requests)
        requests.append((copy.deepcopy(messages), kwargs))
        if idx == 0:
            yield "林澈在废墟下破门推进剧情。" * 120  # 1560 字 > target 2000 的大半，触发剩余 2 段合并为 1 段收尾
        else:
            yield "核心崩溃后他背起父亲冲出通道。" * 12  # 180 字收尾

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    body = await stream_chapter_body(
        object(), chapter_title="信号炸裂", chapter_summary="摧毁核心",
        target_words=2000, run_quality_gate=False,
    )
    assert len(requests) == 2
    assert "【连续初稿 2/2】" in requests[1][0][-1]["content"]
    assert 1700 <= len(body.replace("\n", "")) <= 1850

    requests.clear()

    async def fake_stream_tight(messages, _cfg, **kwargs):
        idx = len(requests)
        requests.append((copy.deepcopy(messages), kwargs))
        if idx == 0:
            yield "林澈在废墟下破门推进剧情。" * 148  # 1924 字，触发极简收尾提示
        else:
            yield "核心崩溃后他背起父亲冲出通道。" * 6

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream_tight)
    body2 = await stream_chapter_body(
        object(), chapter_title="信号炸裂", chapter_summary="摧毁核心",
        target_words=2000, run_quality_gate=False,
    )
    assert len(requests) == 2
    assert "关键收尾控字" in requests[1][0][-1]["content"]
    assert len(body2.replace("\n", "")) <= 2100


def test_write_through_recognizes_from_chapter_to_chapter_phrases():
    from app.services.conversation_tools import write_through
    from app.services.conversation_tools.writing._guard import _author_write_intent

    for msg, expected_targets, expected_through in (
        ("请从第1章写到第8章", set(range(1, 9)), 8),
        ("从第3章开始写到第8章", set(range(3, 9)), 8),
        ("请写到第8章", set(range(1, 9)), 8),
    ):
        draft, edit, targets = _author_write_intent(msg)
        assert draft and not edit
        assert targets == expected_targets
        assert write_through.parse_write_through_target(msg) == expected_through

    assert write_through.parse_write_through_target("只分析从第1章写到第8章会怎样") is None


def test_hard_length_repair_not_blocked_by_advisory_style_contract_regression(monkeypatch):
    from app.services.chapter_contract import ContractResult
    from app.services.chapter_quality import QualityItem
    from app.services.chapter_quality_controller import ChapterQualitySnapshot, judge_auto_repair

    monkeypatch.setattr("app.services.chapter_quality_controller.paired_drift", lambda *_a: 0.0)
    before = ChapterQualitySnapshot(
        text="甲。\n\n乙。\n\n丙。",
        items=(QualityItem("length", "hard", "字数=2336，要求 1800~2200"),),
        contract_results=(
            ContractResult("length", "hard", False, "字数=2336"),
            ContractResult("pov", "style", True, "第三人称"),
        ),
    )
    after = ChapterQualitySnapshot(
        text="甲。\n\n乙。\n\n丙精简。",
        items=(QualityItem("pov", "style", "第三人称叙述里对白外出现较多「我」"),),
        contract_results=(
            ContractResult("length", "hard", True, "字数=2050"),
            ContractResult("pov", "style", False, "第三人称叙述里对白外出现较多「我」"),
        ),
    )
    decision = judge_auto_repair(before, after, target_words=2000)
    assert decision.accepted is True
    # 真正新增的机械质量瑕疵（如 dash）仍应照常拦截
    after_with_dash = ChapterQualitySnapshot(
        text="甲。\n\n乙。\n\n丙精简。",
        items=(QualityItem("dash", "style", "破折号过多"),),
        contract_results=(ContractResult("length", "hard", True, "字数=2050"),),
    )
    blocked = judge_auto_repair(before, after_with_dash, target_words=2000)
    assert blocked.accepted is False and "dash" in blocked.regressions


@pytest.mark.asyncio
async def test_final_chapter_review_disables_reasoning_and_requests_json(monkeypatch):
    import json
    from app.services import final_chapter_review as review

    seen_kwargs = []

    async def fake_chat(messages, _cfg, **kwargs):
        seen_kwargs.append(kwargs)
        if len(seen_kwargs) == 1:
            return json.dumps({
                "checks": [{"index": 1, "status": "confirmed", "evidence": ["停钟依旧静止。"]}]
            }, ensure_ascii=False)
        return json.dumps({"checks": [{"index": 1, "status": "confirmed"}]}, ensure_ascii=False)

    monkeypatch.setattr(review, "complete_chat", fake_chat)
    res = await review.review_final_chapter("终章：停钟依旧静止", "停钟依旧静止。" * 5, object())
    assert res.confirmed is True
    assert len(seen_kwargs) == 2
    assert all(kw.get("disable_reasoning") is True for kw in seen_kwargs)
    assert all(kw.get("response_format") == {"type": "json_object"} for kw in seen_kwargs)


def test_post_validate_fixes_backward_contains_and_ungrounded_compass():
    from src.extraction.post_validate import apply_deterministic_fixes
    from src.models.chapter_fact import ChapterFact, LocationFact, SpatialRelationship

    fact = ChapterFact(
        chapter_id=5,
        novel_id="n_spatial_edge",
        locations=[
            LocationFact(name="货场", type="建筑"),
            LocationFact(name="码头", type="建筑"),
            LocationFact(name="灯塔顶层", type="建筑"),
            LocationFact(name="地下室", type="房间"),
        ],
        spatial_relationships=[
            SpatialRelationship(
                source="货场", target="码头", relation_type="contains",
                value="货场在码头内", confidence="low",
                narrative_evidence="绕过货场能直接到镇上",
            ),
            SpatialRelationship(
                source="灯塔顶层", target="码头", relation_type="direction",
                value="south_of", confidence="medium",
                narrative_evidence="海面上，一艘新船正靠向码头。",
            ),
            SpatialRelationship(
                source="灯塔顶层", target="码头", relation_type="direction",
                value="north_of", confidence="medium",
                narrative_evidence="码头南边小路上亮起车灯，灯塔顶层在北头",
            ),
            SpatialRelationship(
                source="地下室", target="码头", relation_type="direction",
                value="north_of", confidence="medium",
                narrative_evidence="",
            ),
        ],
    )
    apply_deterministic_fixes(fact)
    # 1. Backward contains flipped to container=码头 -> target=货场
    contains_rels = [sr for sr in fact.spatial_relationships if sr.relation_type == "contains"]
    assert len(contains_rels) == 1
    assert contains_rels[0].source == "码头"
    assert contains_rels[0].target == "货场"
    # 2. Ungrounded compass direction with non-empty non-compass evidence dropped; compass & bare schema kept
    dir_rels = [sr for sr in fact.spatial_relationships if sr.relation_type == "direction"]
    assert len(dir_rels) == 2
    assert all(sr.value != "south_of" for sr in dir_rels)


@pytest.mark.asyncio
async def test_consistency_persistent_facility_ledger_dedup_and_unrelated_short_evidence(monkeypatch):
    import json
    from src.models.chapter_fact import ChapterFact, EventFact
    from src.services import consistency_service

    # Build 10 chapters of facts where Ch4 disabled 西侧货运升降井 + 3号柴油机, plus many filler events
    facts = []
    for ch in range(1, 10):
        evs = [
            EventFact(
                actor="顾淮", action="巡查", type="日常",
                summary=f"第{ch}章常规巡查{i}", evidence=f"第{ch}章日常记录{i}。",
            )
            for i in range(4)
        ]
        if ch == 4:
            evs.append(EventFact(
                actor="顾淮",
                action="引爆",
                type="冲突",
                summary="3号备用柴油机爆炸烧毁，西侧货运升降井钢缆熔断坠毁",
                evidence="西侧货运升降井钢缆熔断坠毁，彻底无法使用。",
            ))
        facts.append(ChapterFact(chapter_id=ch, novel_id="n_fac", events=evs))

    monkeypatch.setattr(consistency_service, "get_all_entities", lambda *_a, **_kw: _async_val([]))
    monkeypatch.setattr(consistency_service, "get_foreshadowing_list", lambda *_a, **_kw: _async_val([]))
    monkeypatch.setattr(consistency_service, "_load_chapter_facts", lambda *_a, **_kw: _async_val(facts))

    ws = await consistency_service.load_world_state(
        "n_fac", chapter_end=9, focus_text="他乘坐西侧电梯下井。",
    )
    assert "已毁坏 / 封禁 / 停运设施长期约束账本" in ws
    assert "西侧货运升降井" in ws
    assert "3号备用柴油机" in ws

    # When recovered in Ch9, recovered facility clears while unrecovered stays
    facts_recovered = list(facts[:-1]) + [
        ChapterFact(
            chapter_id=9,
            novel_id="n_fac",
            events=[EventFact(
                actor="顾淮",
                action="修复",
                type="修复",
                summary="顾淮抢修并重新启用了3号备用柴油机",
                evidence="顾淮抢修并重新启用了3号备用柴油机。",
            )],
        )
    ]
    monkeypatch.setattr(consistency_service, "_load_chapter_facts", lambda *_a, **_kw: _async_val(facts_recovered))
    ws_rec = await consistency_service.load_world_state("n_fac", chapter_end=9, focus_text="电梯与机房。")
    ledger_part = ws_rec.split("# 已毁坏 / 封禁 / 停运设施长期约束账本")[1].split("\n# ")[0]
    assert "西侧货运升降井" in ledger_part
    assert "3号备用柴油机" not in ledger_part

    # Dedup same sentence + reject unrelated 5-char filler ("他在钓鱼。") for magnet tape conflict
    chapter_body = ("他在钓鱼。苏砚弯腰把磁带塞进包里。" * 4)

    class FakeModel:
        calls = 0

        async def generate(self, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return json.dumps({
                    "custody_and_state_scan": "磁带归属冲突",
                    "findings": [
                        {
                            "sentence": "苏砚弯腰把磁带塞进包里。",
                            "issue": "磁带在第5章仍留潮汐站，本章直接掏出冲突",
                            "evidence": "他在钓鱼。",
                            "severity": "medium",
                        },
                        {
                            "sentence": "苏砚弯腰把磁带塞进包里。",
                            "issue": "磁带未交代取回经过",
                            "evidence": "第3章 磁带：留置于潮汐站档案柜。",
                            "severity": "high",
                        },
                    ],
                }, ensure_ascii=False), None
            if self.calls == 2:
                return json.dumps([{"index": 0, "evidence": "他在钓鱼。"}], ensure_ascii=False), None
            return json.dumps([{"index": 1, "verdict": "confirmed", "reason": "磁带未交代取回"}], ensure_ascii=False), None

    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: FakeModel())
    out = await consistency_service.check_chapter_consistency(
        chapter_body, "第3章 磁带：留置于潮汐站档案柜。",
    )
    assert len(out) == 1
    assert out[0]["status"] == "confirmed"
    assert "他在钓鱼" not in out[0].get("evidence", "")


async def _async_val(value):
    return value


def test_quote_unification_and_replay_dedup_hygiene():
    from app.services.chapter_text import (
        dedup_repeated_paragraphs,
        detect_dominant_quote_corner,
        unify_dialogue_quotes,
    )
    from app.services.chapter_writer import _trim_chunk_overlap

    corner_sample = "「先检查门锁。」\n\n「别急。」" * 3
    assert detect_dominant_quote_corner(corner_sample) is True
    assert detect_dominant_quote_corner("“先检查门锁。”\n\n“别急。”" * 3) is False

    mixed = "“你是海事调查员。”顾淮说。\n\n「我只想要钥匙。」\n\n" + ("夜雾压在海面上，潮水撞击防波堤，灯塔微弱地闪着红灯。" * 30)
    unified_corner, chg = unify_dialogue_quotes(mixed, prefer_corner=True)
    assert chg == 1
    assert "“" not in unified_corner and "”" not in unified_corner
    assert "「你是海事调查员。」" in unified_corner

    # Synthetic loops must stay untouched; genuine multi-paragraph confrontation replay must be removed
    synthetic = "\n\n".join(["甲" * 20] * 85)
    same_syn, removed_syn = dedup_repeated_paragraphs(synthetic)
    assert removed_syn == 0 and same_syn == synthetic

    p1 = "「你是海事调查员。」顾淮说，「调查员见了黑匣子，第一反应是取证。你倒好，先要钥匙。」"
    p2 = "陆哲把烟塞进嘴里，没点，咬着烟嘴嚼了一下。"
    p3 = "「顾淮。」他声音放低了一截，「我也不跟你兜圈子了。那个黑匣子里的东西不能让它露出来。」"
    p3_comma = "「顾淮。」他声音放低了一截，「我也不跟你兜圈子了。那个黑匣子里的东西，不能让它露出来。」"
    filler = "\n\n".join([f"第{i}轮海浪拍打防波堤的铁桩，雾气顺着裂缝灌进灯塔外廊，木门吱呀摇晃不止。" for i in range(25)])
    replayed_text = "\n\n".join([filler, p1, p2, p3, p1, p2, p3_comma, "「你是来销毁的。」顾淮往前走了一步。"])
    cleaned, removed = dedup_repeated_paragraphs(replayed_text)
    assert removed == 3
    assert cleaned.count("你是海事调查员") == 1
    assert cleaned.count("咬着烟嘴嚼了一下") == 1

    trimmed = _trim_chunk_overlap("\n\n".join([p1, p2, p3]), "\n\n".join([p1, p2, p3_comma, "新推进动作。"]))
    assert trimmed == "新推进动作。"


@pytest.mark.asyncio
async def test_prewrite_item_anchor_persists_long_range_custody_and_tier_b(monkeypatch):
    from src.models.chapter_fact import ChapterFact, EventFact, ItemEventFact
    from app.services.chapter_tier_b import semantic_check_reason
    from app.services.conversation_tools.anchors import _planned_identity_lines
    from app.services.conversation_tools.writing._context import _prewrite_item_anchor

    facts = [
        ChapterFact(
            chapter_id=1,
            novel_id="n_cust",
            item_events=[ItemEventFact(
                actor="顾淮", action="赠予", recipient="顾念", item_name="铜壳怀表", item_type="怀表",
                description="表蒙有裂纹，指针卡死在3点17分，顾淮交顾念保管",
            )],
        ),
        ChapterFact(
            chapter_id=4,
            novel_id="n_cust",
            events=[EventFact(
                actor="顾淮", action="引爆", type="冲突",
                summary="3号柴油机炸毁，西侧货运升降井钢缆熔断坠毁",
                evidence="西侧货运升降井钢缆熔断坠毁。",
            )],
        ),
        ChapterFact(
            chapter_id=6,
            novel_id="n_cust",
            item_events=[ItemEventFact(
                actor="顾念", action="保存", recipient=None, item_name="铜壳怀表", item_type="怀表",
                description="顾念贴身收好表蒙裂了斜纹的怀表",
            )],
        ),
    ]
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))
    from src.services import entity_aggregator

    monkeypatch.setattr(entity_aggregator, "_load_chapter_facts", lambda *_a, **_kw: _async_val(facts))
    anchor_ch8 = await _prewrite_item_anchor(1, 8, "第8章陆哲堵住沉箱外廊出口")
    assert "【当前在顾念处/离手】" in anchor_ch8
    assert "设施限制·西侧货运升降井" in anchor_ch8

    # Neutral chapter stays None; custody/facility risk or info confrontation triggers Tier B
    assert semantic_check_reason(chapter_number=8, hard_failed=0, key_chapters={1, 10}) is None
    assert semantic_check_reason(chapter_number=8, hard_failed=0, key_chapters={1, 10}, has_custody_risk=True) is not None
    assert semantic_check_reason(chapter_number=8, hard_failed=0, key_chapters={1, 10}, has_info_risk=True) is not None

    voice_lines = _planned_identity_lines(
        {
            "protagonist": {"name": "顾淮", "personality": "冷静克制", "speech": "短句直给"},
            "supporting_cast": [{"name": "陆哲", "role": "反派", "speech": "微笑反问带压迫感"}],
        },
        "顾淮",
        "陆哲堵门",
        {"顾淮", "陆哲"},
    )
    joined = "\n".join(voice_lines)
    assert "说话腔调：短句直给" in joined
    assert "说话腔调：微笑反问带压迫感" in joined


def test_chapter_gated_rules_pronoun_lock_and_multi_genre_craft():
    from app.services.chapter_writer import _chunk_style_guidance, _render_beats
    from app.services.conversation_tools.anchors import (
        _fixed_rule_lines,
        _planned_identity_lines,
        _scan_text_pronoun,
    )
    from app.services.planning_guard import filter_rule_by_chapter
    from app.services.quality_metrics import analyze_text

    gated = "雾港废弃潮汐站早年停航，第4章后3号备用柴油机完全炸毁断电、西侧升降井熔断坍塌，再不能运转。"
    before_ch4 = filter_rule_by_chapter(gated, 1)
    assert "雾港废弃潮汐站早年停航" in before_ch4
    assert "3号备用柴油机" not in before_ch4
    after_ch4 = filter_rule_by_chapter(gated, 4)
    assert "第4章后3号备用柴油机完全炸毁断电" in after_ch4

    # 「第9章前…」必须在前8章持续生效
    until_ch9 = "祖传铜壳怀表全书只有一只，第1章交由顾念保管，第9章前顾淮身上绝无此表。"
    assert "第9章前顾淮身上绝无此表" in filter_rule_by_chapter(until_ch9, 1)

    bp = {"rules": [gated]}
    assert not any("3号备用柴油机" in ln for ln in _fixed_rule_lines(bp, {}, chapter_number=1))
    assert any("3号备用柴油机" in ln for ln in _fixed_rule_lines(bp, {}, chapter_number=5))

    # Gender/pronoun lock in identity lines + text scan
    he, she = _scan_text_pronoun("苏砚走过去，她蹲下身拧开铁皮盖板。苏砚站起来，她皱起眉。", "苏砚")
    assert she == 2 and he == 0
    id_lines = _planned_identity_lines(
        {
            "protagonist": {"name": "顾淮", "gender": "男"},
            "supporting_cast": [
                {"name": "苏砚", "role": "前工程副手"},
                {"name": "顾念", "role": "主角妹妹"},
            ],
        },
        "顾淮",
        "苏砚和顾念都在场",
        {"顾淮", "苏砚", "顾念"},
        pronoun_map={"顾淮": "他", "苏砚": "她", "顾念": "她"},
    )
    id_blob = "\n".join(id_lines)
    assert "苏砚" in id_blob and "全书代词锁定：必须统一用「她」" in id_blob

    # Variant body tic detection + genre craft routing (dialogue_ratio=0.2-0.35 must not block genre rules)
    m = analyze_text("他握住扳手，指节压得发白。")
    assert m["template_phrase"] >= 1

    inf_guide = _chunk_style_guidance(
        literary=False,
        genre="无限流",
        style_profile="dialogue_ratio=0.2-0.35；cold-restraint",
    )
    xuanhuan_guide = _chunk_style_guidance(
        literary=False,
        genre="玄幻",
        style_profile="dialogue_ratio=0.2-0.35；hardcore-procedural",
    )
    # 2026-12-14：分段提示不再按题材硬编码（悬疑不再强制「先立光线冷暖」、玄幻不再
    # 强制「天地气机」），统一提醒遵守已选文风；否则会覆盖用户选中的文风包。
    assert inf_guide == xuanhuan_guide
    assert "严格贴合前文指定的文风参数" in inf_guide
    for legacy in ("实时算计", "世界机制", "突然爆发", "先立光线冷暖", "天地气机", "62%-78%"):
        assert legacy not in inf_guide, legacy

    beats_text = _render_beats({
        "timeline": "密室苏醒第10分钟",
        "atmosphere_and_appearance": "暖黄灯光下，花臂男光着膀子，脸上汗油发亮",
        "action_choreography": "齐夏斜踏半步按住桌沿木刺，反手压回铜币，周围众人呼吸齐停",
        "mental_deduction": "齐夏算清十个人抽到的可能都是说谎者牌",
        "supporting_disruption": "花臂男因偏见指责陪酒女用假名并挑起内讧",
    })
    assert "环境氛围与人物立象：暖黄灯光下" in beats_text
    assert "连贯动作链与场面反馈：齐夏斜踏半步" in beats_text
    assert "心理推演：齐夏算清" in beats_text
    assert "配角搅局与张力：花臂男因偏见" in beats_text


def test_oldbook_craft_balance_and_truncation_cleanup():
    from app.services import chapter_writer, narrative_rules, style_families

    assert "禁止「外貌" not in narrative_rules.NARRATIVE_RULES
    assert "人物立象入画" in narrative_rules.NARRATIVE_RULES
    from app.services.deai_rules import STYLE_RULES_BASE, STYLE_RULES_LONGFORM

    # 2026-12-14：去AI底线只留跨文风指纹；人味零件清单/硬性配比从全局移除，交给声线。
    assert "去AI味底线" in STYLE_RULES_BASE
    assert "禁AI模板套语" in STYLE_RULES_BASE
    assert "人味零件" not in STYLE_RULES_BASE
    assert "28%-38%" not in STYLE_RULES_BASE
    assert "人味零件" not in STYLE_RULES_LONGFORM
    assert "{deai_style}" in chapter_writer._WRITER_SYSTEM
    assert "严禁打破第四面墙" in chapter_writer._WRITER_SYSTEM

    style_families._load.cache_clear()
    families = style_families.list_families()
    assert len(families) == 8
    for fam in families:
        vec = fam["voice_vector"]
        assert 0.15 <= vec["dialogue_ratio"][1] <= 0.5, fam["id"]
        assert 12 <= vec["avg_sentence_len"][1] <= 20, fam["id"]
    # 2026-12-14：A/B 发现 8 个家族数值几乎一致导致换声线无差别；现在必须拉开：
    # 冷峻/文学/古典偏中长段、低对话；热爽/甜宠偏碎段、高对话。
    cold = style_families.get_family("cold-restraint")["voice_vector"]
    hot = style_families.get_family("hot-short-burst")["voice_vector"]
    assert cold["paragraph_len_median"][0] >= 35, cold
    assert hot["paragraph_len_median"][1] <= 30, hot
    assert cold["short_para_ratio"][1] <= 0.4, cold
    assert hot["short_para_ratio"][0] >= 0.5, hot
    spans = {tuple(vec["paragraph_len_median"]) for vec in (f["voice_vector"] for f in families)}
    assert len(spans) >= 5

    # Truncated mid-clause ending trims cleanly to previous terminal punctuation
    truncated = "铁门合拢时发出一声沉闷的巨响，水珠从顶灯边缘滴落。“沈砚。”他说，声音不大"
    cleaned = chapter_writer._cleanup_truncated_tail(truncated)
    assert cleaned.endswith("。”") or cleaned.endswith("。")
    assert not cleaned.endswith("声音不大")

    # Complete endings stay untouched
    complete = "“别回头。”他说，说完合上了灯。"
    assert chapter_writer._cleanup_truncated_tail(complete) == complete



def test_narrative_dash_cap_keeps_dialogue_interruptions():
    from app.services.chapter_text import cap_narrative_dashes

    body = (
        "他知道两种可能——他撒谎，或者他真的不知道。\n\n"
        "周秉坤——一个退休外科医生——把话咽了回去。\n\n"
        "“你他妈——”陈彪骂到一半，被那声脆响打断。\n\n"
        "声音断在这里——\n\n"
        "剩下的人按顺序报名字。"
    )
    fixed, count = cap_narrative_dashes(body, limit=2, min_chapter_chars=0)
    assert count == 1, fixed
    assert "“你他妈——”" in fixed
    assert "声音断在这里——" in fixed  # 段尾截断保留
    assert "他知道两种可能——他撒谎" in fixed  # 前两处叙述破折号保留
    assert "周秉坤——一个退休外科医生，把话咽了回去" in fixed

    # 短文本/无标点测试桩不动
    stub = "甲" * 20
    assert cap_narrative_dashes(stub) == (stub, 0)


def test_cross_chapter_mannerism_repeat_warning():
    from app.services.conversation_tools.anchors import (
        _mannerism_hit_paragraphs,
        _planned_identity_lines,
    )

    recent = (
        "周秉坤把眼镜摘下来擦了擦，慢条斯理地开口。\n\n"
        "周秉坤摘下眼镜，用指腹擦了擦镜片，重新架回鼻梁。"
    )
    assert _mannerism_hit_paragraphs(recent, "摘下眼镜擦镜片") == 2

    bible = {
        "protagonist": {"name": "沈砚"},
        "supporting_cast": [{"name": "周秉坤", "mannerism": "摘下眼镜擦镜片"}],
    }
    lines = _planned_identity_lines(
        bible, "沈砚", "周秉坤坐在桌边", {"周秉坤"}, recent_text=recent,
    )
    blob = "\n".join(lines)
    assert "重复动作警戒" in blob and "已出现 2 次" in blob

    # 只出现一次不告警
    once = _planned_identity_lines(
        bible, "沈砚", "周秉坤坐在桌边", {"周秉坤"},
        recent_text="周秉坤摘下眼镜，用指腹擦了擦镜片。",
    )
    assert "重复动作警戒" not in "\n".join(once)


def test_repeated_sentence_metric_and_slop_trigger():
    from app.services.chapter_quality import check_chapter_quality_items
    from app.services.chapter_quality_controller import (
        evaluate_chapter_quality,
        objective_slop_items,
    )
    from app.services.quality_metrics import analyze_text

    reveal = "程勇死因——他报出的名字不属于尸体。"
    body = (
        f"沈砚低头看牌。牌面小字写着：{reveal}\n\n"
        f"他默念了一遍。{reveal}\n\n"
        f"周秉坤极轻地念出来：“{reveal}”\n\n"
        + "厅里安静得只剩灯管的嗡声，几个人都没接话，各自盯着自己的牌面。"
    )
    metrics = analyze_text(body)
    assert metrics["repeat_sentence"] >= 2, metrics["repeat_sentence_detail"]
    assert metrics["repeat_sentence_detail"][0]["count"] >= 3

    _, items = check_chapter_quality_items(body)
    assert any(item.code == "repeat_sentence" for item in items)

    snapshot = evaluate_chapter_quality(body, contract=None)
    assert "repeat_sentence" in {item.code for item in objective_slop_items(snapshot)}


def test_dash_gate_counts_narrative_only():
    from app.services.chapter_quality import check_chapter_quality_items
    from app.services.quality_metrics import analyze_text

    body = (
        "他把话说了一半，停在半空——像在等谁接。\n\n"
        "“你他妈——”“滚——”“别——”“走——”四个人的话同时断在喉咙里。\n\n"
        + "厅里灯管嗡了一下，桌面上的灰光跟着抖。\n" * 40
    )
    metrics = analyze_text(body)
    assert metrics["dash"] == 5
    assert metrics["dash_narrative"] == 1
    _, items = check_chapter_quality_items(body)
    assert not any(item.code == "dash_narrative" for item in items)


def test_final_chapter_goals_drop_reader_meta_clause():
    from app.services.final_chapter_review import _outline_goals

    goals = _outline_goals(
        "轮到沈砚陈述前，林荞突然翻脸拉周秉坤结盟试图抢先投死陈彪，"
        "却触发「真名说谎」中隐藏的错票反噬机制，众人翻开各自身份木牌，"
        "沈砚与读者共同看见震撼反转。"
    )
    assert goals
    assert all("读者" not in goal for goal in goals)
    assert any("错票反噬" in goal for goal in goals)


def test_event_restatement_detects_adjacent_action_rewrite():
    from app.services.chapter_quality import check_chapter_quality_items
    from app.services.chapter_quality_controller import (
        evaluate_chapter_quality,
        objective_slop_items,
    )
    from app.services.quality_metrics import analyze_text

    body = (
        "苏砚蹲下去，手指在东墙根的水泥面上摸了一道，抠住一块铁板边缘。\n\n"
        "门锁闩弹飞了，铁门从外面被撞开一个口子。\n\n"
        "门被撞开半扇，锁闩挂着一颗歪螺丝，在框槽里晃荡，铁皮门角卷起一个豁口。\n\n"
        "苏砚把铁板盖撬起半边，底下露出一截干涸的暗渠。"
    )
    metrics = analyze_text(body)
    assert metrics["event_restatement"] == 1
    assert "撞开" in metrics["event_restatement_detail"][0]["verbs"]

    _, items = check_chapter_quality_items(body)
    assert any(item.code == "event_restatement" for item in items)

    snapshot = evaluate_chapter_quality(body, contract=None)
    assert "event_restatement" in {item.code for item in objective_slop_items(snapshot)}

    # 隔一段的复述（原始会话里说的「隔两段重复」）也要抓到
    gap2 = (
        "门锁闩弹飞了，铁门从外面被撞开一个口子。\n\n"
        "苏砚抬头看了一眼走廊尽头。\n\n"
        "门被撞开半扇，锁闩挂着一颗歪螺丝。"
    )
    assert analyze_text(gap2)["event_restatement"] == 1

    # 正常承接不误报；对白段不参与
    normal = (
        "苏砚蹲下去摸铁板边缘。\n\n"
        "门锁闩弹飞了，铁门从外面被撞开一个口子。\n\n"
        "他抬头看向走廊尽头，灯管闪了两下。\n\n"
        "“你他妈——”陈彪骂到一半，被那声脆响打断。"
    )
    assert analyze_text(normal)["event_restatement"] == 0


def test_final_chapter_guard_lists_goals_without_reader_meta():
    from app.services.final_chapter_review import final_chapter_guard

    guard = final_chapter_guard(
        "林荞突然翻脸拉周秉坤结盟试图抢先投死陈彪，"
        "却触发「真名说谎」中隐藏的错票反噬机制，众人翻开各自身份木牌，"
        "沈砚与读者共同看见震撼反转。"
    )
    assert "【终章硬约束" in guard
    assert "错票反噬" in guard
    assert "读者" not in guard
    assert "不得用相近机制" in guard
    assert final_chapter_guard("") == ""


def test_human_voice_layer_is_wired_into_prompts():
    from app.services import narrative_rules
    from app.services.deai_rules import STYLE_RULES_BASE, STYLE_RULES_LONGFORM
    from app.services import chapter_writer

    # L0 只留跨文风 AI 指纹；具体配比与人味清单交给声线
    assert "禁AI模板套语" in STYLE_RULES_BASE
    assert "禁解释与升华" in STYLE_RULES_BASE
    assert "对话像人" in STYLE_RULES_BASE
    assert "人味零件" not in STYLE_RULES_BASE
    assert "28%-38%" not in STYLE_RULES_BASE
    # 默认声线（未选文风时）仍给一组可用的默认节奏
    assert "28%-38%" in STYLE_RULES_LONGFORM
    assert "40% 以上" in STYLE_RULES_LONGFORM
    assert "最多 2 处" in STYLE_RULES_LONGFORM
    assert "口头禅" in chapter_writer._WRITER_SYSTEM
    assert "1-3 句" in STYLE_RULES_LONGFORM
    assert "短段呼吸" not in chapter_writer._WRITER_SYSTEM
    assert "人味零件" not in chapter_writer._WRITER_SYSTEM
    assert "20-60" in narrative_rules.NARRATIVE_RULES
    assert "100 字以上" in narrative_rules.NARRATIVE_RULES

def test_style_rules_single_source_by_action():
    """去AI味规则只在 deai_rules 维护；选区动作按用途取规则，摘要不注入创作规则。"""
    from app.services.deai_rules import STYLE_RULES_BASE, style_rules_for_action

    for action in ("continue", "expand", "rewrite", "polish"):
        assert style_rules_for_action(action) == STYLE_RULES_BASE
    assert style_rules_for_action("summarize") == ""
    assert style_rules_for_action("ask") == ""


def test_mobile_paragraph_normalizer_keeps_dialogue_attribution():
    from app.services.chapter_text import normalize_mobile_paragraphs

    body = (
        "他推开门，潮湿的雨气一下扑进来，屋里没开灯。"
        "桌上放着一只旧怀表，表盖朝上。"
        "他伸手去拿，指尖刚碰到冰凉的表壳，门外忽然传来一声脚步。"
        "“你来了。”他说，声音有点哑。"
        "她把伞靠在墙角，抖了抖伞面上的水，鞋尖在地垫上蹭了两下。"
    )
    fixed, count = normalize_mobile_paragraphs(body, min_chapter_chars=0)
    assert count >= 1
    paras = [p for p in fixed.split("\n\n") if p.strip()]
    assert len(paras) >= 3
    # 对白和「他说」归属不被拆开
    assert any("“你来了。”他说" in p for p in paras)
    for para in paras:
        assert para.count("“") == para.count("”")
    # 短文本不动
    stub = "甲" * 20
    assert normalize_mobile_paragraphs(stub) == (stub, 0)
