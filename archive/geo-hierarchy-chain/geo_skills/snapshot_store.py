"""SnapshotStore — versioned persistence for HierarchySnapshot.

Stores snapshot versions in Postgres (analyzer_hierarchy_snapshots).
Enables rollback, A/B comparison, and paper metric tracking.

Schema: analyzer_hierarchy_snapshots table (Alembic managed)
  - novel_id TEXT
  - version INT
  - tag TEXT (e.g., "votes", "skeleton", "final")
  - snapshot_json JSONB
  - metrics_json JSONB
  - created_at TIMESTAMPTZ
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
import time
from collections import Counter

from src.services.geo_skills.snapshot import (
    HierarchyMetrics,
    HierarchySnapshot,
)

logger = logging.getLogger(__name__)


def _snapshot_data(snap: HierarchySnapshot) -> dict:
    """Serialize snapshot to a plain dict for JSONB storage."""
    return {
        "location_parents": snap.location_parents,
        "location_tiers": snap.location_tiers,
        "parent_votes": {k: dict(v) for k, v in snap.parent_votes.items()},
        "location_frequencies": dict(snap.location_frequencies),
        "chapter_settings": {str(k): v for k, v in snap.chapter_settings.items()},
        "location_chapters": snap.location_chapters,
        "version": snap.version,
        "source": snap.source,
        "timestamp": snap.timestamp,
        "novel_genre_hint": snap.novel_genre_hint,
    }


def _deserialize_snapshot(data: dict) -> HierarchySnapshot:
    """Deserialize snapshot from a JSONB dict."""
    return HierarchySnapshot(
        location_parents=data.get("location_parents", {}),
        location_tiers=data.get("location_tiers", {}),
        parent_votes={
            k: Counter(v) for k, v in data.get("parent_votes", {}).items()
        },
        location_frequencies=Counter(data.get("location_frequencies", {})),
        chapter_settings={
            int(k): v for k, v in data.get("chapter_settings", {}).items()
        },
        location_chapters=data.get("location_chapters", {}),
        version=data.get("version", 0),
        source=data.get("source", ""),
        timestamp=data.get("timestamp", 0.0),
        novel_genre_hint=data.get("novel_genre_hint", ""),
    )


class SnapshotStore:
    """Versioned snapshot persistence."""

    async def save(
        self,
        novel_id: str,
        snapshot: HierarchySnapshot,
        tag: str = "",
    ) -> None:
        """Save a snapshot version. Computes and stores metrics."""
        from sqlalchemy import func
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        from shared.models.analyzer import AnalyzerHierarchySnapshot
        from src.db.database import async_session

        metrics = HierarchyMetrics.compute(snapshot)
        snap_data = _snapshot_data(snapshot)
        metrics_data = {
            "avg_depth": metrics.avg_depth,
            "max_depth": metrics.max_depth,
            "root_count": metrics.root_count,
            "max_children": metrics.max_children,
            "max_children_node": metrics.max_children_node,
            "total_locations": metrics.total_locations,
            "depth_distribution": metrics.depth_distribution,
        }

        async with async_session() as session:
            await session.execute(
                pg_insert(AnalyzerHierarchySnapshot)
                .values(
                    novel_id=novel_id,
                    version=snapshot.version,
                    tag=tag,
                    snapshot_json=snap_data,
                    metrics_json=metrics_data,
                )
                .on_conflict_do_update(
                    index_elements=["novel_id", "version"],
                    set_={
                        "tag": tag,
                        "snapshot_json": snap_data,
                        "metrics_json": metrics_data,
                        "created_at": func.now(),
                    },
                )
            )
            await session.commit()
        logger.info(
            "Snapshot saved: novel=%s v%d tag=%s %s",
            novel_id[:8], snapshot.version, tag, metrics.summary(),
        )

    async def load_latest(self, novel_id: str) -> HierarchySnapshot | None:
        """Load the latest snapshot version."""
        from sqlalchemy import select

        from shared.models.analyzer import AnalyzerHierarchySnapshot
        from src.db.database import async_session

        async with async_session() as session:
            row = await session.scalar(
                select(AnalyzerHierarchySnapshot.snapshot_json)
                .where(AnalyzerHierarchySnapshot.novel_id == novel_id)
                .order_by(AnalyzerHierarchySnapshot.version.desc())
                .limit(1)
            )
        return _deserialize_snapshot(row) if row else None

    async def load_version(
        self, novel_id: str, version: int,
    ) -> HierarchySnapshot | None:
        """Load a specific snapshot version."""
        from sqlalchemy import select

        from shared.models.analyzer import AnalyzerHierarchySnapshot
        from src.db.database import async_session

        async with async_session() as session:
            row = await session.scalar(
                select(AnalyzerHierarchySnapshot.snapshot_json).where(
                    AnalyzerHierarchySnapshot.novel_id == novel_id,
                    AnalyzerHierarchySnapshot.version == version,
                )
            )
        return _deserialize_snapshot(row) if row else None

    async def list_versions(self, novel_id: str) -> list[dict]:
        """List all snapshot versions with metrics (for paper tracking)."""
        from sqlalchemy import select

        from shared.models.analyzer import AnalyzerHierarchySnapshot
        from src.db.database import async_session

        async with async_session() as session:
            rows = (
                await session.execute(
                    select(
                        AnalyzerHierarchySnapshot.version,
                        AnalyzerHierarchySnapshot.tag,
                        AnalyzerHierarchySnapshot.metrics_json,
                        AnalyzerHierarchySnapshot.created_at,
                    )
                    .where(AnalyzerHierarchySnapshot.novel_id == novel_id)
                    .order_by(AnalyzerHierarchySnapshot.version)
                )
            ).all()
        return [
            {"version": r.version, "tag": r.tag, "metrics": r.metrics_json, "created_at": r.created_at}
            for r in rows
        ]

    async def rollback(self, novel_id: str, version: int) -> HierarchySnapshot | None:
        """Rollback to a specific version by loading it and saving as new latest.

        Does NOT delete later versions — they remain for comparison.
        """
        from sqlalchemy import func, select

        from shared.models.analyzer import AnalyzerHierarchySnapshot
        from src.db.database import async_session

        snap = await self.load_version(novel_id, version)
        if not snap:
            return None
        # Get current max version
        async with async_session() as session:
            max_v = await session.scalar(
                select(func.max(AnalyzerHierarchySnapshot.version)).where(
                    AnalyzerHierarchySnapshot.novel_id == novel_id
                )
            )

        # Save as new version with rollback tag
        new_snap = HierarchySnapshot(
            location_parents=snap.location_parents,
            location_tiers=snap.location_tiers,
            parent_votes=snap.parent_votes,
            location_frequencies=snap.location_frequencies,
            chapter_settings=snap.chapter_settings,
            location_chapters=snap.location_chapters,
            version=(max_v or 0) + 1,
            source=f"rollback_to_v{version}",
            timestamp=time.time(),
            novel_genre_hint=snap.novel_genre_hint,
        )
        await self.save(novel_id, new_snap, tag=f"rollback_v{version}")
        logger.info(
            "Rollback: novel=%s v%d → v%d",
            novel_id[:8], version, new_snap.version,
        )
        return new_snap


async def snapshot_from_world_structure(novel_id: str) -> HierarchySnapshot:
    """Create initial snapshot from current WorldStructure + chapter facts.

    This is the bridge between old system and new snapshot system.
    """
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerChapterFact
    from src.db import world_structure_store
    from src.db.database import async_session
    from src.extraction.fact_validator import _is_generic_location
    from src.services.world_structure_agent import _get_suffix_rank, TIER_ORDER

    ws = await world_structure_store.load(novel_id)
    if not ws:
        return HierarchySnapshot(
            location_parents={}, location_tiers={},
            parent_votes={}, location_frequencies=Counter(),
            chapter_settings={}, location_chapters={},
            source="empty", timestamp=time.time(),
        )

    # Build frequency and chapter data from chapter facts
    async with async_session() as session:
        rows = (
            await session.execute(
                select(AnalyzerChapterFact.fact_json)
                .where(AnalyzerChapterFact.novel_id == novel_id)
                .order_by(AnalyzerChapterFact.chapter_id)
            )
        ).scalars().all()

    loc_freq: Counter = Counter()
    chapter_settings: dict[int, str] = {}
    location_chapters: dict[str, list[int]] = {}
    tiers = ws.location_tiers if ws.location_tiers else {}

    for data in rows:
        ch_id = data.get("chapter_id", 0)
        locations = data.get("locations", [])
        for loc in locations:
            name = loc.get("name", "")
            if name:
                loc_freq[name] += 1
                location_chapters.setdefault(name, []).append(ch_id)
        # Primary setting
        settings = [
            l for l in locations
            if l.get("role") == "setting" and l.get("name")
            and not _is_generic_location(l["name"])
        ]
        if settings:
            best_rank, best_name = 999, ""
            for loc in settings:
                suf = _get_suffix_rank(loc["name"])
                rank = suf if suf is not None else TIER_ORDER.get(
                    tiers.get(loc["name"], "city"), 4)
                if rank < best_rank:
                    best_rank = rank
                    best_name = loc["name"]
            if best_name:
                chapter_settings[ch_id] = best_name
        elif locations:
            for loc in locations:
                ln = loc.get("name", "")
                if ln and not _is_generic_location(ln):
                    chapter_settings[ch_id] = ln
                    break

    return HierarchySnapshot(
        location_parents=dict(ws.location_parents) if ws.location_parents else {},
        location_tiers=dict(ws.location_tiers) if ws.location_tiers else {},
        parent_votes={},  # votes will be built by VoteBuilder skill
        location_frequencies=loc_freq,
        chapter_settings=chapter_settings,
        location_chapters=location_chapters,
        version=0,
        source="world_structure_import",
        timestamp=time.time(),
        novel_genre_hint=ws.novel_genre_hint or "",
    )
