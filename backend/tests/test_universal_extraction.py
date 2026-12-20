"""Regression and feature tests for universal multi-genre, long-novel extraction."""

from types import SimpleNamespace

import pytest
from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.extraction.chapter_fact_extractor.extractor import ChapterFactExtractor  # noqa: E402
from src.extraction.context_summary_builder.ledger import LedgerMixin  # noqa: E402
from src.extraction.entity_pre_scanner.scanner import EntityPreScanner  # noqa: E402
from src.extraction.fact_validator._functions import _infer_type_from_name, _is_generic_person  # noqa: E402
from src.extraction.genre import normalize_genre_hint  # noqa: E402
from src.infra.llm_client import LLMParseError, LlmUsage  # noqa: E402
from src.models.chapter_fact import (  # noqa: E402
    ChapterFact,
    CharacterFact,
    ForeshadowingFact,
    ItemEventFact,
    LocationFact,
)
from src.services import foreshadowing_service as fs_service  # noqa: E402
from src.services.alias_resolver.map_builder import _apply_deterministic_rules  # noqa: E402
from src.services.name_authority import alias_safety_level  # noqa: E402


def test_normalize_genre_hint_covers_compound_and_cross_cultural_genres():
    assert normalize_genre_hint("都市悬疑") == "mystery"
    assert normalize_genre_hint("科幻末世") == "scifi"
    assert normalize_genre_hint("西幻魔法") == "western_fantasy"
    assert normalize_genre_hint("古代言情") == "historical"
    assert normalize_genre_hint("现实乡土") == "realistic"
    assert normalize_genre_hint("现代职场") == "urban"
    assert normalize_genre_hint("修仙") == "fantasy"
    assert normalize_genre_hint("传统武侠") == "wuxia"
    assert normalize_genre_hint("") == ""


def test_build_example_text_routes_by_genre(monkeypatch):
    from src.infra import config

    monkeypatch.setattr(config, "CONTEXT_WINDOW_SIZE", 131072)
    extractor = ChapterFactExtractor(SimpleNamespace(generate=None))

    realistic = extractor._build_example_text("realistic")
    mystery = extractor._build_example_text("都市悬疑")
    scifi = extractor._build_example_text("scifi")
    western = extractor._build_example_text("western_fantasy")
    fantasy = extractor._build_example_text("fantasy")

    assert "孙少平" in realistic and "韩立" not in realistic
    assert "周野" in mystery and "夜间公交车队" in mystery
    assert "科学边界" in scifi
    assert "克莱恩·莫雷蒂" in western
    assert "韩立" in fantasy


def test_infer_type_from_name_is_genre_aware():
    assert _infer_type_from_name("上海", "realistic") == "城市"
    assert _infer_type_from_name("上海") == "城市"
    assert _infer_type_from_name("安昌门", "realistic") == "区域"
    assert _infer_type_from_name("三环洞", "mystery") == "区域"
    assert _infer_type_from_name("宿舍楼", "mystery") == "建筑"
    assert _infer_type_from_name("七里堡大桥", "realistic") == "桥梁"
    assert _infer_type_from_name("三号空间站", "scifi") == "空间站"
    # Classical genres preserve classical suffix semantics
    assert _infer_type_from_name("水帘洞", "fantasy") == "洞府"
    assert _infer_type_from_name("七玄门", "wuxia") == "门派"
    assert _infer_type_from_name("三清观", None) == "道观"


def test_rag_active_recall_surfaces_legacy_entities_past_cap(monkeypatch):
    from src.infra import config

    monkeypatch.setattr(config, "CONTEXT_WINDOW_SIZE", 131072)
    facts: list[ChapterFact] = [
        ChapterFact(
            novel_id="mega",
            chapter_id=2,
            source_digest="d2",
            characters=[CharacterFact(name="沈墨白", new_aliases=["墨白"])],
            locations=[LocationFact(name="北港老码头", type="港口")],
            item_events=[ItemEventFact(item_name="黄铜怀表", item_type="物品", action="保存", actor="沈墨白")],
            foreshadowing=[
                ForeshadowingFact(
                    name="黄铜怀表刻字的秘密",
                    content="沈墨白留下的怀表背面刻着编号",
                    status="pending",
                    related=["沈墨白"],
                    seed_evidence="他留下黄铜怀表。",
                )
            ],
        )
    ]
    # Add 60 unrelated frequent characters & 12 foreshadowings in later chapters so Ch 2 falls out of top-40
    for ch in range(10, 75):
        cname = f"角色{ch:02d}"
        facts.append(
            ChapterFact(
                novel_id="mega",
                chapter_id=ch,
                source_digest=f"d{ch}",
                characters=[CharacterFact(name=cname)],
                locations=[LocationFact(name=f"主城区{ch:02d}", type="区域")],
                foreshadowing=(
                    [ForeshadowingFact(name=f"悬念{ch}", content="无关分支", status="pending", seed_evidence="x")]
                    if ch >= 60
                    else []
                ),
            )
        )

    ledger = LedgerMixin()
    chapter_text = "夜里下起小雨，人们在北港老码头重新遇见了别名叫墨白的故人，并翻出了黄铜怀表。"
    recent = facts[-10:]

    roster = ledger._build_character_roster_section(facts, chapter_text=chapter_text)
    chars = ledger._aggregate_characters(facts, recent, chapter_text=chapter_text)
    locs = ledger._aggregate_locations(facts, recent, chapter_text=chapter_text)
    items = ledger._aggregate_items(facts, recent, chapter_text=chapter_text)
    fs_ledger = ledger._build_foreshadowing_ledger_section(facts, chapter_text=chapter_text)

    assert "沈墨白" in roster
    assert "沈墨白" in chars
    assert next(iter(locs.keys())) == "北港老码头"
    assert "黄铜怀表" in items
    assert "黄铜怀表刻字的秘密" in fs_ledger


def test_cross_cultural_translated_names_aliases_and_collectives():
    scanner = EntityPreScanner()
    text = (
        "“这里不对劲，”克莱恩·莫雷蒂低声说。\n"
        "克莱恩·莫雷蒂看了看表，克莱恩继续往前走。\n"
        "林浦居民纷纷躲进屋里。"
    )
    trans = scanner._extract_translated_names(text)
    speakers = scanner._extract_dialogue_names(text)
    assert "克莱恩·莫雷蒂" in trans
    assert "克莱恩·莫雷蒂" in speakers

    # Names containing transliteration syllables like '道' should remain safe
    assert alias_safety_level("道格拉斯·麦克阿瑟") == 2
    assert alias_safety_level("克莱恩·莫雷蒂") == 2

    alias_map = _apply_deterministic_rules(
        {},
        {"克莱恩·莫雷蒂": 8, "克莱恩": 4, "诸葛孔明": 6, "孔明": 3},
    )
    assert alias_map.get("克莱恩") == "克莱恩·莫雷蒂"
    assert alias_map.get("孔明") == "诸葛孔明"

    assert _is_generic_person("林浦居民", "realistic", known_names={"许三观", "林浦居民"}) is not None
    assert _is_generic_person("邻居们", "realistic", known_names={"许三观", "邻居们"}) is not None
    assert _is_generic_person("林浦年轻人", "realistic", known_names={"许三观", "林浦年轻人"}) is not None
    assert _is_generic_person("两个女孩", "realistic", known_names={"许三观", "两个女孩"}) is not None
    assert _is_generic_person("跑堂", "realistic", known_names={"许三观", "跑堂"}) is not None
    assert _is_generic_person("许三观的爷爷", "realistic", known_names={"许三观", "林浦居民"}) is None
    assert _is_generic_person("克莱恩·莫雷蒂", "western_fantasy") is None


def test_embedding_rows_dedup_multiple_org_events_same_chapter():
    from src.services.embedding_service import _entity_rows_from_fact

    rows = _entity_rows_from_fact(
        16,
        {
            "characters": [],
            "locations": [],
            "new_concepts": [],
            "org_events": [
                {"org_name": "丝厂", "org_type": "工厂", "member": "林芬芳", "description": "林芬芳在丝厂工作"},
                {"org_name": "丝厂", "org_type": "工厂", "member": "许三观", "description": "许三观也在丝厂"},
            ],
        },
    )
    assert len(rows) == 1
    assert rows[0][0] == "org_丝厂"
    assert "林芬芳" in rows[0][4] and "许三观" in rows[0][4]


@pytest.mark.asyncio
async def test_closure_repairs_ungrounded_payoff_and_review_retries_parse_error():
    body = "他走进屋里。\n四叔拍了拍他的肩说，你卖血挣来的钱总算是花对地方了。\n大家都很高兴。"
    calls = {"closure": 0, "review": 0}

    async def generate(**kwargs):
        if "收束与身份核查" in kwargs["system"]:
            calls["closure"] += 1
            return {
                "closed": [],
                "prior_paid_off": [
                    {
                        "id": "192:3:许三观卖血钱的用途",
                        "evidence": "",
                        "evidence_line": 2,
                        "resolution": "把卖血钱送给四叔用于救急",
                    }
                ],
                "identity_updates": [],
            }, LlmUsage(10, 10, 20)
        calls["review"] += 1
        if calls["review"] == 1:
            raise LLMParseError("malformed json")
        return {"confirmed": [0]}, LlmUsage(5, 5, 10)

    extractor = ChapterFactExtractor(SimpleNamespace(generate=generate, max_output_tokens=8192))
    fact = ChapterFact(
        novel_id="192",
        chapter_id=4,
        foreshadowing=[
            ForeshadowingFact(
                name="许三观卖血钱的用途",
                content="血钱要花在大事情上面",
                status="paid_off",
                payoff_of="192:3:许三观卖血钱的用途",
                payoff_evidence="四叔……花对地方了……",  # omitted / non-verbatim ellipsis
                resolution="送给四叔",
            )
        ],
    )
    ctx = (
        'FS_CANDIDATE {"id": "192:3:许三观卖血钱的用途", "name": "许三观卖血钱的用途", '
        '"source_chapter": 3, "source_digest": "digest_ch3", "content": "血钱要花在大事情上面", "truncated": false}'
    )
    usage = LlmUsage()
    await extractor._review_closure_light(fact, body, ctx, is_segmented=False, usage=usage)
    await extractor._review_payoffs(fact, body, ctx, usage)

    assert calls["closure"] == 1 and calls["review"] == 2
    assert fact.foreshadowing[0].payoff_evidence == "四叔拍了拍他的肩说，你卖血挣来的钱总算是花对地方了。"
    assert fact.foreshadowing[0].payoff_reviewed is True
    assert fact.foreshadowing[0].payoff_source_digest == "digest_ch3"


def test_foreshadowing_clears_stale_failure_reasons_after_verified_payoff():
    texts = {
        3: "他说血钱要花在大事情上面。",
        4: "这一章没说清。",
        27: "他当众说明了卖血钱的去向。",
    }
    origin = fs_service.source_digest(texts[3])
    facts = [
        ChapterFact(
            novel_id="192",
            chapter_id=3,
            source_digest=origin,
            foreshadowing=[ForeshadowingFact(name="卖血钱用途", content=texts[3])],
        ),
        ChapterFact(
            novel_id="192",
            chapter_id=4,
            source_digest=fs_service.source_digest(texts[4]),
            foreshadowing=[
                ForeshadowingFact(
                    name="卖血钱用途",
                    status="paid_off",
                    payoff_of="192:3:卖血钱用途",
                    payoff_evidence="不存在的拼接引句……",
                    resolution="未确认",
                    payoff_reviewed=False,
                    payoff_source_digest="",
                )
            ],
        ),
        ChapterFact(
            novel_id="192",
            chapter_id=27,
            source_digest=fs_service.source_digest(texts[27]),
            foreshadowing=[
                ForeshadowingFact(
                    name="卖血钱用途",
                    status="paid_off",
                    payoff_of="192:3:卖血钱用途",
                    payoff_evidence=texts[27],
                    resolution="当众说明了去向",
                    payoff_reviewed=True,
                    payoff_source_digest=origin,
                )
            ],
        ),
    ]
    items, _ = fs_service._project_foreshadowing("192", facts, texts)
    assert len(items) == 1
    assert items[0]["status"] == "paid_off"
    assert items[0]["review_reasons"] == []


def test_prescan_phase1_and_merge_drops_fragment_shards_and_omitted_nouns():
    from src.extraction.entity_pre_scanner import EntityPreScanner

    scanner = EntityPreScanner()
    chapters = [
        '周野没说话。周野在监控室看录像，监控台前进度条闪雪花，灰衣人坐在车厢里。\n'
        '“票根上有日期。”周野对老崔说。\n'
        '老崔摇摇头，老崔看着屏幕说：“别查了。”\n'
        '周野没回头。周野又调出监控室录像里灰衣人的画面，摄像头晃了一下。'
    ] * 4
    full_text = "\n".join(chapters)
    entries = scanner._phase1_scan(chapters, ["第一章", "第二章", "第三章", "第四章"], full_text)
    names = {e.name for e in entries}
    assert {"周野", "老崔", "灰衣人", "监控室"} <= names
    for shard in ("周野没", "野没", "控室", "度条", "像头", "衣人", "灰衣", "厢里", "车厢里", "录像里", "监控台前"):
        assert shard not in names, f"fragment shard leaked: {shard}"

    merged = scanner._merge_llm_results(
        entries,
        {
            "genre_hint": "mystery",
            "entities": [
                {"name": "周野", "type": "person", "confidence": "high"},
                {"name": "老崔", "type": "person", "confidence": "high"},
                {"name": "灰衣人", "type": "person", "confidence": "high"},
                {"name": "监控室", "type": "location", "confidence": "high"},
            ],
            "alias_groups": [],
        },
        sent_names={e.name for e in entries},
    )
    assert {e.name for e in merged} == {"周野", "老崔", "灰衣人", "监控室"}


def test_chunking_dedups_near_identical_segment_foreshadowing():
    from src.extraction.chapter_fact_extractor.chunking import _merge_chapter_facts

    f1 = ChapterFact(
        novel_id="192",
        chapter_id=25,
        foreshadowing=[
            ForeshadowingFact(
                name="一乐是否会去何小勇家喊魂",
                content="何小勇的朋友说只有一乐能喊魂，尚不知一乐是否会去。",
                seed_evidence="谁说何小勇没有儿子？",
                related=["一乐", "何小勇"],
            )
        ],
    )
    f2 = ChapterFact(
        novel_id="192",
        chapter_id=25,
        foreshadowing=[
            ForeshadowingFact(
                name="一乐是否会去为何小勇喊魂",
                content="许三观劝一乐去何小勇家喊魂，一乐尚未回应。",
                seed_evidence="一乐，听我的话，去把何小勇飞走的魂喊回来。",
                related=["许三观", "一乐", "何小勇"],
            )
        ],
    )
    merged = _merge_chapter_facts([f1, f2], novel_id="192", chapter_id=25)
    assert len(merged.foreshadowing) == 1
    assert merged.foreshadowing[0].related == ["一乐", "何小勇", "许三观"]


@pytest.mark.asyncio
async def test_review_payoffs_supplies_context_isolates_cases_and_demotes_uncertain():
    from types import SimpleNamespace
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    from src.infra.llm_client import LlmUsage

    body = (
        "<p>许三观说：“一乐，你就喊几声吧，何小勇那个王八蛋就再不会是你亲爹了。”</p>"
        "<p>一乐就喊：“爹，你别走，你回来。爹，你别走，你回来。”</p>"
        "<p>何小勇的女人说：“丝厂里的许三观不是你爹，医院里躺着的何小勇才是你爹……”一乐说：“你胡说。”</p>"
    )
    seen_prompts = []

    async def generate(**kwargs):
        seen_prompts.append(kwargs["prompt"])
        return {"confirmed": [0]}, LlmUsage(5, 3, 8)

    extractor = ChapterFactExtractor(SimpleNamespace(generate=generate, max_output_tokens=8192))
    fact = ChapterFact(
        novel_id="192",
        chapter_id=26,
        foreshadowing=[
            ForeshadowingFact(
                name="一乐是否会去何小勇家喊魂",
                status="paid_off",
                payoff_of="192:25:一乐是否会去何小勇家喊魂",
                payoff_evidence="一乐就喊：“爹，你别走，你回来。爹，你别走，你回来。”",
                resolution="一乐在屋顶喊了何小勇的魂。",
            ),
            ForeshadowingFact(
                name="一乐生父的真相",
                status="paid_off",
                payoff_of="192:7:一乐生父的真相",
                payoff_evidence="何小勇的女人说：“丝厂里的许三观不是你爹，医院里躺着的何小勇才是你爹……”",
                resolution="何小勇女人指认但一乐否认，真相未完全确认。",
            ),
        ],
    )
    ctx = (
        'FS_CANDIDATE {"id": "192:25:一乐是否会去何小勇家喊魂", "name": "一乐是否会去何小勇家喊魂", '
        '"source_chapter": 25, "source_digest": "d25", "content": "一乐是否会去何小勇家喊魂", "truncated": false}\n'
        'FS_CANDIDATE {"id": "192:7:一乐生父的真相", "name": "一乐生父的真相", '
        '"source_chapter": 7, "source_digest": "d7", "content": "一乐生父是谁", "truncated": false}'
    )
    await extractor._review_payoffs(fact, body, ctx, LlmUsage())
    assert len(seen_prompts) == 1
    assert "何小勇那个王八蛋就再不会是你亲爹了" in seen_prompts[0]
    assert fact.foreshadowing[0].payoff_reviewed is True
    assert fact.foreshadowing[1].status == "pending"
    assert fact.foreshadowing[1].payoff_of is None


def test_validator_filters_location_roles_and_possessive_fake_orgs():
    from src.extraction.fact_validator import FactValidator
    from src.models.chapter_fact import CharacterFact, LocationFact, OrgEventFact
    from src.services.org_alias_resolver import _similar_variant

    fact = ChapterFact(
        novel_id="192",
        chapter_id=10,
        characters=[
            CharacterFact(name="李血头"),
            CharacterFact(name="沈血头"),
            CharacterFact(name="林浦血头"),
            CharacterFact(name="林浦年轻人"),
            CharacterFact(name="陈医生"),
            CharacterFact(name="许三观"),
        ],
        locations=[
            LocationFact(name="瓜田", type="田野", parent="村里"),
            LocationFact(name="城里医院", type="医院", parent="城里"),
        ],
        org_events=[
            OrgEventFact(org_name="丝厂"),
            OrgEventFact(org_name="三乐的工厂"),
            OrgEventFact(org_name="林浦的医院"),
            OrgEventFact(org_name="松林的医院"),
            OrgEventFact(org_name="红袖章组织"),
        ],
    )
    cleaned = FactValidator(genre="realistic").validate(fact)
    char_names = {c.name for c in cleaned.characters}
    assert {"李血头", "沈血头", "陈医生", "许三观"} == char_names
    assert [o.org_name for o in cleaned.org_events] == ["丝厂"]
    loc_names = {loc.name for loc in cleaned.locations}
    assert "村里" not in loc_names and "城里" not in loc_names
    assert _similar_variant("松林医院", "松林的医院")


def test_progress_counts_skipped_front_back_matter_as_complete():
    from src.db.novel_store import _compute_analysis_progress

    assert _compute_analysis_progress(34, 29, 5) == 1.0
    assert _compute_analysis_progress(34, 0, 0) == 0.0
    assert _compute_analysis_progress(3, 3, 0) == 1.0


@pytest.mark.asyncio
async def test_encyclopedia_stats_and_entries_agree_with_entity_aggregator(monkeypatch):
    from src.services import alias_resolver, encyclopedia_service, entity_aggregator, hallucination_filter, org_alias_resolver
    from src.services.entity_aggregator import entity_list
    from src.models.chapter_fact import CharacterFact, LocationFact, OrgEventFact
    from src.db import world_structure_store

    facts_models = [
        ChapterFact(
            novel_id="qa-sync",
            chapter_id=1,
            characters=[
                CharacterFact(name="许三观"),
                CharacterFact(name="许三观的爷爷"),
                CharacterFact(name="林浦血头"),
            ],
            locations=[LocationFact(name="机械厂", type="工厂"), LocationFact(name="医院", type="医院")],
            org_events=[OrgEventFact(org_name="丝厂"), OrgEventFact(org_name="松林医院")],
        ),
        ChapterFact(
            novel_id="qa-sync",
            chapter_id=2,
            characters=[CharacterFact(name="许三观")],
            locations=[LocationFact(name="医院", type="医院")],
            org_events=[OrgEventFact(org_name="松林的医院"), OrgEventFact(org_name="医院")],
        ),
    ]
    fact_dicts = [{"chapter_id": f.chapter_id, "fact": f.model_dump()} for f in facts_models]

    async def load_models(*_a, **_kw):
        return facts_models

    async def load_dicts(*_a, **_kw):
        return fact_dicts

    async def empty_map(*_a, **_kw):
        return {}

    async def org_map(*_a, **_kw):
        return {"松林的医院": "松林医院"}

    async def fake_ungrounded(_nid, candidates, _amap):
        return {c for c in candidates if c == "林浦血头"}

    async def no_overrides(*_a):
        return {}, {}, set()

    async def no_world(*_a):
        return None

    monkeypatch.setattr(entity_list, "_load_chapter_facts", load_models)
    monkeypatch.setattr(entity_list, "build_alias_map", empty_map)
    monkeypatch.setattr(entity_list, "build_org_alias_map", org_map)
    monkeypatch.setattr(encyclopedia_service, "_load_facts_with_chapter_num", load_dicts)
    monkeypatch.setattr(encyclopedia_service, "_load_concept_overrides", no_overrides)
    monkeypatch.setattr(alias_resolver, "build_alias_map", empty_map)
    monkeypatch.setattr(org_alias_resolver, "build_org_alias_map", org_map)
    monkeypatch.setattr(hallucination_filter, "get_ungrounded_persons", fake_ungrounded)
    monkeypatch.setattr(world_structure_store, "load", no_world)

    agg = await entity_aggregator.get_all_entities("qa-sync")
    agg_counts = {t: sum(1 for e in agg if e.type == t) for t in ("person", "location", "item", "org", "concept")}
    stats = await encyclopedia_service.get_category_stats("qa-sync")
    enc_persons = await encyclopedia_service.get_encyclopedia_entries("qa-sync", category="person")
    enc_orgs = await encyclopedia_service.get_encyclopedia_entries("qa-sync", category="org")

    assert stats["person"] == agg_counts["person"] == len(enc_persons) == 2
    assert stats["org"] == agg_counts["org"] == len(enc_orgs) == 2  # 丝厂 + 松林医院（医院归location，松林的医院已归并）
    assert {e["name"] for e in enc_persons} == {"许三观", "许三观的爷爷"}
