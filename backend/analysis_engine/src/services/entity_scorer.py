"""Entity importance scorer + tier layering for person entities.

All features are computed from existing ChapterFacts — zero extra LLM calls.

Feature set (per canonical person):
  - grounded      : canonical or any alias literally appears in the novel text (hard gate, 0/1)
  - event_count   : number of events this person participates in
  - relation_degree: number of distinct relationship partners
  - chapter_count : number of chapters the person appears in
  - total_chapters: total chapters of the novel (for coverage normalization)
  - name_specificity: 1.0 proper name, lower for generic/occupation/collective tokens

Scoring is a lightweight weighted sum used ONLY for ranking (never for tier
decisions). Tiering is quantile × absolute-threshold cross:

    core   = rank < q_core   AND chapter_count >= core_min_ch && event_count >= core_min_ev
    major  = rank < q_major  AND chapter_count >= major_min_ch
    minor  = rank < q_minor  AND chapter_count >= minor_min_ch
    mentioned = everything else (still real, just low-importance)
    hallucination = grounded == False (dropped everywhere)

Quantiles adapt the relative distribution to any genre; absolute thresholds
block the long-tail-noise flooding that pure quantiles suffer from. Threshold
defaults are initial values calibrated from the two-book baseline and can be
overridden per-call.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from src.services.hallucination_filter import find_ungrounded_names

logger = logging.getLogger(__name__)

PERSON_LAYERS = ("core", "major", "minor", "mentioned")


@dataclass
class LayerConfig:
    q_core: float = 0.15
    q_major: float = 0.40
    q_minor: float = 0.70
    core_min_chapter: int = 3
    core_min_events: int = 1
    major_min_chapter: int = 2
    minor_min_chapter: int = 1


@dataclass
class ScoredEntity:
    name: str
    grounded: bool = True
    event_count: int = 0
    relation_degree: int = 0
    chapter_count: int = 0
    name_specificity: float = 1.0
    score: float = 0.0
    layer: str = "mentioned"
    reason: str = ""


# Cross-language generic person tokens. These are relative/role labels, not
# proper names, in virtually any novel — a standalone "妈妈/爸爸/母亲/父亲"
# entity is almost always an unspecific reference, never a named character.
_GENERIC_ROLE_WORDS = frozenset({
    "妈妈", "爸爸", "母亲", "父亲", "爹", "娘", "妈", "爸",
    "哥哥", "弟弟", "姐姐", "妹妹", "儿子", "女儿", "孩子",
    "爷爷", "奶奶", "外公", "外婆", "姥姥", "姥爷", "叔叔", "阿姨",
    "舅舅", "婶婶", "嫂嫂", "儿媳", "女婿", "侄儿", "侄女",
    "妻子", "丈夫", "老婆", "老公", "媳妇", "夫人", "太太",
    "小姐", "少爷", "姑娘", "男孩", "女孩", "老人", "老头",
    "女仆", "男仆", "仆人", "管家", "保姆", "佣人", "侍女",
    "邻居", "路人", "居民", "村民", "店小二", "跑堂", "伙计",
    "医生", "护士", "老师", "学生", "士兵", "军官", "国王", "王后",
    "地主", "伯爵", "公爵", "男爵", "王子", "公主",
    "meine", "mother", "father", "mom", "dad",
})


def _name_specificity(name: str) -> float:
    """Lower score for generic/role tokens (no external per-book list needed).

    Cheap morphological heuristics: cross-language role words (妈妈/爸爸/女仆/
    地主…), group references, descriptive phrases. Real proper names stay at 1.0.
    """
    from src.extraction.fact_validator import _is_generic_person

    if len(name) < 2:
        return 0.3
    if name in _GENERIC_ROLE_WORDS:
        return 0.1
    if _is_generic_person(name) is not None:
        return 0.2
    if name.startswith(("众", "群", "邻居", "路人", "居民", "村民")):
        return 0.2
    if len(name) == 2 and not any(c in name for c in "丷氵艹"):
        # 2-char tokens like 跑堂/县长 — conservative, but keep real names
        return 0.5
    return 1.0


def compute_scores(
    person_features: dict[str, dict],
    total_chapters: int,
) -> list[ScoredEntity]:
    """Compute weighted scores for ranking (NOT for tiering)."""
    scored: list[ScoredEntity] = []
    for name, feat in person_features.items():
        grounded = bool(feat.get("grounded", True))
        ev = int(feat.get("event_count", 0))
        rel = int(feat.get("relation_degree", 0))
        ch = int(feat.get("chapter_count", 0))
        spec = float(feat.get("name_specificity", _name_specificity(name)))

        coverage = ch / max(total_chapters, 1)
        score = 0.4 * min(ev, 50) / 50 + 0.3 * min(rel, 20) / 20 + 0.2 * spec + 0.1 * coverage
        scored.append(ScoredEntity(
            name=name,
            grounded=grounded,
            event_count=ev,
            relation_degree=rel,
            chapter_count=ch,
            name_specificity=spec,
            score=score,
        ))
    return scored


def layer_entities(
    scored: list[ScoredEntity],
    config: LayerConfig | None = None,
) -> list[ScoredEntity]:
    """Assign tiers via quantile × absolute-threshold cross.

    Hallucination (ungrounded) entities are always dropped to their own bucket.
    """
    cfg = config or LayerConfig()
    total = len(scored)

    # Hallucination bucket first — never enters ranking tiers
    real = [s for s in scored if s.grounded]
    for s in scored:
        if not s.grounded:
            s.layer = "hallucination"
            s.reason = "原文无锚点"

    if not real:
        return scored

    ordered = sorted(real, key=lambda s: -s.score)
    core_rank = int(total * cfg.q_core)
    major_rank = int(total * cfg.q_major)
    minor_rank = int(total * cfg.q_minor)

    for rank, s in enumerate(ordered):
        if rank < core_rank and s.chapter_count >= cfg.core_min_chapter and s.event_count >= cfg.core_min_events:
            s.layer = "core"
            s.reason = f"rank{rank}/事件{s.event_count}/章{s.chapter_count}"
        elif rank < major_rank and s.chapter_count >= cfg.major_min_chapter:
            s.layer = "major"
            s.reason = f"rank{rank}/章{s.chapter_count}"
        elif rank < minor_rank and s.chapter_count >= cfg.minor_min_chapter:
            s.layer = "minor"
            s.reason = f"rank{rank}/章{s.chapter_count}"
        else:
            s.layer = "mentioned"
            s.reason = "低频"

    return scored


def layer_from_features(
    person_features: dict[str, dict],
    total_chapters: int,
    config: LayerConfig | None = None,
) -> dict[str, str]:
    """One-shot: features → {name: layer}. Convenience wrapper."""
    scored = compute_scores(person_features, total_chapters)
    scored = layer_entities(scored, config)
    return {s.name: s.layer for s in scored}


# ── Feature extraction from persisted ChapterFacts ──────────────────────


async def extract_person_features(novel_id: str) -> dict[str, dict]:
    """Compute person features for a novel from its chapter facts.

    Returns {canonical_name: {grounded, event_count, relation_degree,
    chapter_count, name_specificity}}. All signals are free — they are
    already in the extracted facts, no extra LLM calls.
    """
    from collections import defaultdict

    from sqlalchemy import text

    from src.db.database import get_connection
    from src.services.alias_resolver import build_alias_map
    from src.services.hallucination_filter import get_ungrounded_persons

    alias_map = await build_alias_map(novel_id)

    # canonical -> set(chapters)
    chapter_map: dict[str, set[int]] = defaultdict(set)
    # canonical -> event participant count
    event_map: dict[str, int] = defaultdict(int)
    # canonical -> set of other canonicals in relationships
    rel_map: dict[str, set[str]] = defaultdict(set)

    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT cf.fact_json, c.chapter_num
                FROM analyzer_chapter_facts cf
                JOIN analyzer_chapters c ON cf.chapter_id = c.id AND cf.novel_id = c.novel_id
                WHERE cf.novel_id = :novel_id
                ORDER BY c.chapter_num
                """
            ),
            {"novel_id": novel_id},
        )
        rows = result.fetchall()
    finally:
        await conn.close()

    for row in rows:
        data = row[0]
        ch = row[1]

        for char in data.get("characters", []):
            name = alias_map.get(char.get("name", ""), char.get("name", ""))
            if not name:
                continue
            chapter_map[name].add(ch)

        for ev in data.get("events", []):
            for p in ev.get("participants", []):
                name = alias_map.get(p, p)
                if name:
                    event_map[name] += 1

        for rel in data.get("relationships", []):
            a = alias_map.get(rel.get("person_a", ""), rel.get("person_a", ""))
            b = alias_map.get(rel.get("person_b", ""), rel.get("person_b", ""))
            if a and b and a != b:
                rel_map[a].add(b)
                rel_map[b].add(a)

    # Total chapters for coverage normalization
    conn = await get_connection()
    try:
        result = await conn.execute(
            text("SELECT COUNT(*) FROM analyzer_chapters WHERE novel_id = :novel_id"),
            {"novel_id": novel_id},
        )
        total_chapters = result.scalar_one()
    finally:
        await conn.close()

    # Grounding check — names/aliases never in the book text are hallucination
    ungrounded = await get_ungrounded_persons(novel_id, chapter_map.keys(), alias_map)

    features: dict[str, dict] = {}
    for name in chapter_map:
        features[name] = {
            "grounded": name not in ungrounded,
            "event_count": event_map.get(name, 0),
            "relation_degree": len(rel_map.get(name, set())),
            "chapter_count": len(chapter_map[name]),
            "name_specificity": _name_specificity(name),
        }
        features[name]["total_chapters"] = total_chapters
    return features


def layer_persons(novel_id: str, features: dict[str, dict]) -> dict[str, str]:
    """Shortcut: features → {name: layer} with defaults."""
    from src.services.entity_scorer import LayerConfig

    total = max((v.get("total_chapters", 0) for v in features.values()), default=0)
    scored = compute_scores(features, total)
    scored = layer_entities(scored, LayerConfig())
    return {s.name: s.layer for s in scored}
