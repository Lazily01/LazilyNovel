"""事实加载与地点上下文构建(由原 spatial_completion_agent.py 拆分,行为不变)。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class FactsContextMixin:
    async def _load_all_facts(self) -> list[ChapterFact]:
        """Load all chapter facts for this novel."""
        from sqlalchemy import select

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
                    .where(AnalyzerChapterFact.novel_id == self.novel_id)
                    .order_by(AnalyzerChapter.chapter_num)
                )
            ).all()
        facts = []
        for fact_json, chapter_num in rows:
            data = dict(fact_json)  # JSONB 直接是对象
            data["chapter_id"] = chapter_num
            data["novel_id"] = self.novel_id
            facts.append(ChapterFact.model_validate(data))
        return facts

    def _build_location_context(self, facts: list[ChapterFact], ws) -> dict:
        """Build location metadata for gap detection and LLM prompt."""
        loc_chapters: dict[str, set[int]] = defaultdict(set)
        loc_descriptions: dict[str, list[str]] = defaultdict(list)
        loc_cooccurrence: Counter = Counter()
        trajectories: dict[str, list[dict]] = defaultdict(list)

        for fact in facts:
            ch = fact.chapter_id
            chapter_locs = set()
            for loc in fact.locations:
                loc_chapters[loc.name].add(ch)
                if loc.description:
                    loc_descriptions[loc.name].append(loc.description)
                chapter_locs.add(loc.name)

            # Co-occurrence counting
            loc_list = sorted(chapter_locs)
            for i in range(len(loc_list)):
                for j in range(i + 1, len(loc_list)):
                    loc_cooccurrence[(loc_list[i], loc_list[j])] += 1

            # Trajectories
            for char in fact.characters:
                for loc_name in char.locations_in_chapter:
                    trajectories[char.name].append({
                        "location": loc_name,
                        "chapter": ch,
                    })

        return {
            "locations": set(loc_chapters.keys()),
            "loc_chapters": dict(loc_chapters),
            "loc_descriptions": dict(loc_descriptions),
            "loc_cooccurrence": loc_cooccurrence,
            "trajectories": dict(trajectories),
            "tiers": getattr(ws, "location_tiers", {}),
            "parents": getattr(ws, "location_parents", {}),
        }

    def _collect_existing_relations(self, facts: list[ChapterFact]) -> dict[tuple[str, str, str], dict]:
        """Collect all existing spatial relations from chapter facts."""
        existing: dict[tuple[str, str, str], dict] = {}
        for fact in facts:
            for sr in fact.spatial_relationships:
                key = (sr.source, sr.target, sr.relation_type)
                existing[key] = {
                    "source": sr.source,
                    "target": sr.target,
                    "relation_type": sr.relation_type,
                    "value": sr.value,
                    "confidence": sr.confidence,
                }
        return existing
