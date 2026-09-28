
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from collections import Counter, defaultdict


from src.models.chapter_fact import ChapterFact
from src.services.alias_resolver import build_alias_map
from src.services.relation_utils import normalize_relation_type

logger = logging.getLogger(__name__)

# Location types that indicate an organization
_ORG_TYPE_KEYWORDS = ("门", "派", "宗", "帮", "教", "盟", "会", "阁", "堂",
                       "军", "朝", "国", "族", "殿", "府", "院")


def _is_org_type(loc_type: str) -> bool:
    """Check whether a location type represents an organization."""
    return any(kw in loc_type for kw in _ORG_TYPE_KEYWORDS)

async def _load_facts_in_range(
    novel_id: str, chapter_start: int, chapter_end: int
) -> list[ChapterFact]:
    """Load ChapterFacts within the given chapter range."""
    from sqlalchemy import or_, select

    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
    from src.db.database import async_session

    async with async_session() as session:
        rows = (
            await session.execute(
                select(AnalyzerChapterFact.fact_json, AnalyzerChapter.chapter_num)
                .join(
                    AnalyzerChapter,
                    (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
                    & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id),
                )
                .where(
                    AnalyzerChapterFact.novel_id == novel_id,
                    or_(
                        AnalyzerChapter.chapter_num == 0,
                        (
                            (AnalyzerChapter.chapter_num >= chapter_start)
                            & (AnalyzerChapter.chapter_num <= chapter_end)
                        ),
                    ),
                )
                .order_by(AnalyzerChapter.chapter_num)
            )
        ).all()
    facts: list[ChapterFact] = []
    for fact_json, chapter_num in rows:
        data = dict(fact_json)
        data["chapter_id"] = chapter_num
        data["novel_id"] = novel_id
        facts.append(ChapterFact.model_validate(data))
    return facts


async def _get_earlier_location_names(
    novel_id: str, first_chapter: int, before_chapter: int,
) -> set[str]:
    """Get location names from chapters before the given chapter number."""
    if before_chapter <= first_chapter:
        return set()
    facts = await _load_facts_in_range(novel_id, first_chapter, before_chapter - 1)
    names: set[str] = set()
    for fact in facts:
        for loc in fact.locations:
            names.add(loc.name)
    return names


async def get_analyzed_range(novel_id: str) -> tuple[int, int]:
    """Get the first and last analyzed正文 chapters (chapter 0 is planning only)."""
    from sqlalchemy import func, select

    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
    from src.db.database import async_session

    async with async_session() as session:
        first_ch, last_ch = (
            await session.execute(
                select(
                    func.min(AnalyzerChapter.chapter_num),
                    func.max(AnalyzerChapter.chapter_num),
                )
                .select_from(AnalyzerChapterFact)
                .join(
                    AnalyzerChapter,
                    (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
                    & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id),
                )
                .where(
                    AnalyzerChapterFact.novel_id == novel_id,
                    AnalyzerChapter.chapter_num > 0,
                )
            )
        ).one()
    if first_ch is not None:
        return (first_ch, last_ch)
    return (0, 0)


# ── Graph (Person Relationship Network) ──────────


async def get_graph_data(
    novel_id: str, chapter_start: int, chapter_end: int
) -> dict:
    from src.services.relation_utils import classify_relation_category
    from src.services.name_authority import (
        CANONICAL_BLOCKLIST,
        GENERIC_PERSON_ALIASES,
        is_surname_plus_shi,
    )
    from src.extraction.fact_validator import _is_generic_person

    facts = await _load_facts_in_range(novel_id, chapter_start, chapter_end)
    alias_map = await build_alias_map(novel_id)

    # Build the set of "known canonical names" — names that appear as values
    # in alias_map. Override-rescued primaries (e.g. 薛姨妈, 王夫人 in 红楼梦)
    # are dict-registered characters.
    known_canonicals = set(alias_map.values())

    def _skip_person_name(name: str) -> bool:
        """v0.71.1: narrow post-aggregation filter for generic names that
        remain in chapter_facts persisted BEFORE the new safety rules were
        added (e.g. 李氏 / 太太 / 老太太 / 贾母等 / 飞东洋...鹦哥).

        Uses a NARROW blocklist to avoid false positives on override-rescued
        primaries like 王夫人/薛姨妈 (which end with "夫人/姨妈" and hit the
        structural spouse-pattern rule but are real characters).
        """
        # Collective/generic references are never real entities — checked
        # BEFORE the canonical trust guard, since such a name can wrongly become
        # a canonical with aliases merged in (e.g. 群妖). _is_generic_person
        # ignores structural level-0, so override-rescued primaries (王夫人/
        # 薛姨妈) are unaffected.
        if _is_generic_person(name) is not None:
            return True
        if name in alias_map or name in known_canonicals:
            return False  # known entity — trust alias_map
        # Explicit blocklist (太太/老太太/奶奶/那呆子/取经人/老孙 ...)
        if name in CANONICAL_BLOCKLIST:
            return True
        # Kinship/generic person terms (覆盖 李氏/王氏 会误伤真实)
        # 只过滤那些明确的"X等"/集合引用
        if name in GENERIC_PERSON_ALIASES:
            return True
        # 姓+氏 模式 (李氏/王氏/甄氏)
        if is_surname_plus_shi(name):
            return True
        # "X等" 集合引用 (贾母等/宝玉等)
        if len(name) >= 3 and name.endswith("等"):
            return True
        # 长描述性名称 (飞东洋游普世感恩行孝黄毛红嘴白鹦哥)
        if len(name) >= 10:
            return True
        return False

    # Collect person nodes
    person_chapters: dict[str, set[int]] = defaultdict(set)
    person_org: dict[str, str] = {}
    # Track all aliases seen per canonical name
    person_aliases: dict[str, set[str]] = defaultdict(set)

    # Collect edges (person_a, person_b) -> relation info
    edge_map: dict[tuple[str, str], dict] = {}

    # ── Org attribution: collect from org_events + org-type locations ──
    _ORG_ACTION_JOIN = {"加入", "晋升", "出现", "创建", "成立"}
    org_locations: set[str] = set()  # location names that are org-like
    person_org_visits: dict[str, Counter] = defaultdict(Counter)  # person → org → visit count

    for fact in facts:
        ch = fact.chapter_id

        for char in fact.characters:
            if _skip_person_name(char.name):
                continue
            canonical = alias_map.get(char.name, char.name)
            person_chapters[canonical].add(ch)
            if char.name != canonical:
                person_aliases[canonical].add(char.name)

        # Track org membership from org_events
        for oe in fact.org_events:
            if oe.member and oe.action in _ORG_ACTION_JOIN:
                member = alias_map.get(oe.member, oe.member)
                org = alias_map.get(oe.org_name, oe.org_name)
                person_org[member] = org

        # Identify org-type locations
        for loc in fact.locations:
            loc_canonical = alias_map.get(loc.name, loc.name)
            if _is_org_type(loc.type):
                org_locations.add(loc_canonical)

        # Track character visits to org-type locations
        for char in fact.characters:
            if _skip_person_name(char.name):
                continue
            canonical = alias_map.get(char.name, char.name)
            for loc_name in char.locations_in_chapter:
                loc_canonical = alias_map.get(loc_name, loc_name)
                if loc_canonical in org_locations:
                    person_org_visits[canonical][loc_canonical] += 1

        for rel in fact.relationships:
            if _skip_person_name(rel.person_a) or _skip_person_name(rel.person_b):
                continue
            a = alias_map.get(rel.person_a, rel.person_a)
            b = alias_map.get(rel.person_b, rel.person_b)
            if a == b:
                continue  # skip self-relations caused by alias
            key = tuple(sorted([a, b]))
            if key not in edge_map:
                edge_map[key] = {
                    "source": key[0],
                    "target": key[1],
                    "type_counts": Counter(),
                    "chapters": set(),
                }
            edge_map[key]["chapters"].add(ch)
            normalized = normalize_relation_type(rel.relation_type)
            edge_map[key]["type_counts"][normalized] += 1

    # ── Fallback org attribution from location visits ──
    for person, org_counts in person_org_visits.items():
        if person not in person_org and org_counts:
            # Assign to the org-location visited most frequently
            best_org = org_counts.most_common(1)[0][0]
            if org_counts[best_org] >= 2:  # require ≥ 2 visits
                person_org[person] = best_org

    from src.services.alias_resolver import get_override_targets
    from src.services.hallucination_filter import get_ungrounded_persons

    # v0.72: filter hallucination islands (issue #30) — person nodes whose
    # canonical name and aliases never literally appear in the source text
    # (e.g. characters leaked from the LLM's pretrained knowledge of other
    # novels). Checked against the full book text, so real characters are
    # never filtered just because they appear outside the selected range.
    # chapter 0 是作者明确提供的设定层，不应按“是否逐字出现在正文”判成幻觉。
    planning_persons = {
        name for name, chapters in person_chapters.items() if 0 in chapters
    }
    grounded_candidates = person_chapters.keys() - planning_persons
    ungrounded = await get_ungrounded_persons(
        novel_id, grounded_candidates, alias_map
    )
    if ungrounded:
        for name in ungrounded:
            person_chapters.pop(name, None)
            person_org.pop(name, None)
            person_aliases.pop(name, None)
        edge_map = {
            k: v
            for k, v in edge_map.items()
            if k[0] not in ungrounded and k[1] not in ungrounded
        }

    override_targets = await get_override_targets(novel_id)

    # entity_scorer: tier each surviving person (core/major/minor/mentioned)
    # from free facts signals — event participation, relation degree, chapter
    # coverage, name specificity. Kept as data only; frontend decides display.
    node_layers: dict[str, str] = {}
    node_scores: dict[str, float] = {}
    try:
        from src.services.entity_scorer import (
            LayerConfig,
            compute_scores,
            extract_person_features,
            layer_entities,
        )

        features = await extract_person_features(novel_id)
        # restrict to nodes that survived this range's filters
        kept = set(person_chapters.keys())
        feats = {k: v for k, v in features.items() if k in kept}
        total = max((v.get("total_chapters", 0) for v in feats.values()), default=0)
        scored = compute_scores(feats, total)
        scored = layer_entities(scored, LayerConfig())
        node_layers = {s.name: s.layer for s in scored}
        node_scores = {s.name: round(s.score, 3) for s in scored}
    except Exception as e:
        logger.warning("entity_scorer layering failed for %s: %s", novel_id, e)

    nodes = [
        {
            "id": name,
            "name": name,
            "type": "person",
            "chapter_count": len({chapter for chapter in chs if chapter > 0}),
            "source": "planning" if 0 in chs else "text",
            "org": person_org.get(name, ""),
            "aliases": sorted(person_aliases.get(name, set())),
            "edit_status": "edited" if name in override_targets else "",
            "layer": node_layers.get(name, "mentioned"),
            "importance_score": node_scores.get(name, 0.0),
        }
        for name, chs in person_chapters.items()
    ]
    nodes.sort(key=lambda n: -n["chapter_count"])

    edges_out: list[dict] = []
    category_counts: Counter = Counter()
    for e in edge_map.values():
        primary_type = e["type_counts"].most_common(1)[0][0]
        category = classify_relation_category(primary_type)
        category_counts[category] += 1
        text_chapters = sorted(chapter for chapter in e["chapters"] if chapter > 0)
        edges_out.append({
            "source": e["source"],
            "target": e["target"],
            "relation_type": primary_type,
            "all_types": [t for t, _ in e["type_counts"].most_common()],
            "weight": max(1, len(text_chapters)),
            "chapters": text_chapters,
            "source_kind": "planning" if 0 in e["chapters"] else "text",
            "category": category,
        })

    # Compute a suggested min_edge_weight for large graphs
    max_weight = max((e["weight"] for e in edges_out), default=1)
    suggested_min_edge = 1
    if len(edges_out) > 500:
        suggested_min_edge = 2
    if len(edges_out) > 2000:
        suggested_min_edge = max(3, max_weight // 10)

    # Relation type stats for frontend display
    type_counts: Counter = Counter()
    for e in edges_out:
        type_counts[e["relation_type"]] += 1

    return {
        "nodes": nodes,
        "edges": edges_out,
        "max_edge_weight": max_weight,
        "suggested_min_edge_weight": suggested_min_edge,
        "category_counts": dict(category_counts),
        "type_counts": dict(type_counts.most_common(20)),
        "filtered_ungrounded_persons": sorted(ungrounded),
    }


# ── Map (Location Hierarchy + Trajectories) ──────


# Keywords for ocean/sea type locations (should stay in sea)
_OCEAN_ICON_TYPES = {"ocean", "water", "island"}
_OCEAN_TYPE_KEYWORDS_VIS = ("海", "洋", "湖泊", "河流", "海域", "水域", "大海", "海洋")
# Broader water type keywords for parent-chain water detection
_WATER_TYPE_KEYWORDS = ("海", "洋", "湖", "江", "河", "溪", "泉", "潭", "池", "水域", "海域")
