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

from __future__ import annotations

import logging
import time
from collections import Counter

from sqlalchemy import text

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
        from src.db.database import get_connection, jsonb_bind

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

        conn = await get_connection()
        try:
            await conn.execute(
                jsonb_bind(
                    """
                    INSERT INTO analyzer_hierarchy_snapshots
                        (novel_id, version, tag, snapshot_json, metrics_json)
                    VALUES (:novel_id, :version, :tag, :snapshot_json, :metrics_json)
                    ON CONFLICT (novel_id, version) DO UPDATE SET
                        tag = EXCLUDED.tag,
                        snapshot_json = EXCLUDED.snapshot_json,
                        metrics_json = EXCLUDED.metrics_json,
                        created_at = NOW()
                    """,
                    "snapshot_json",
                    "metrics_json",
                ),
                {
                    "novel_id": novel_id,
                    "version": snapshot.version,
                    "tag": tag,
                    "snapshot_json": snap_data,
                    "metrics_json": metrics_data,
                },
            )
            await conn.commit()
            logger.info(
                "Snapshot saved: novel=%s v%d tag=%s %s",
                novel_id[:8], snapshot.version, tag, metrics.summary(),
            )
        finally:
            await conn.close()

    async def load_latest(self, novel_id: str) -> HierarchySnapshot | None:
        """Load the latest snapshot version."""
        from src.db.database import get_connection

        conn = await get_connection()
        try:
            result = await conn.execute(
                text(
                    "SELECT snapshot_json FROM analyzer_hierarchy_snapshots "
                    "WHERE novel_id = :novel_id ORDER BY version DESC LIMIT 1"
                ),
                {"novel_id": novel_id},
            )
            row = result.fetchone()
            if not row:
                return None
            return _deserialize_snapshot(row[0])
        finally:
            await conn.close()

    async def load_version(
        self, novel_id: str, version: int,
    ) -> HierarchySnapshot | None:
        """Load a specific snapshot version."""
        from src.db.database import get_connection

        conn = await get_connection()
        try:
            result = await conn.execute(
                text(
                    "SELECT snapshot_json FROM analyzer_hierarchy_snapshots "
                    "WHERE novel_id = :novel_id AND version = :version"
                ),
                {"novel_id": novel_id, "version": version},
            )
            row = result.fetchone()
            if not row:
                return None
            return _deserialize_snapshot(row[0])
        finally:
            await conn.close()

    async def list_versions(self, novel_id: str) -> list[dict]:
        """List all snapshot versions with metrics (for paper tracking)."""
        from src.db.database import get_connection

        conn = await get_connection()
        try:
            result = await conn.execute(
                text(
                    "SELECT version, tag, metrics_json, created_at "
                    "FROM analyzer_hierarchy_snapshots "
                    "WHERE novel_id = :novel_id ORDER BY version"
                ),
                {"novel_id": novel_id},
            )
            return [
                {
                    "version": r[0],
                    "tag": r[1],
                    "metrics": r[2],
                    "created_at": r[3],
                }
                for r in result.fetchall()
            ]
        finally:
            await conn.close()

    async def rollback(self, novel_id: str, version: int) -> HierarchySnapshot | None:
        """Rollback to a specific version by loading it and saving as new latest.

        Does NOT delete later versions — they remain for comparison.
        """
        from src.db.database import get_connection

        snap = await self.load_version(novel_id, version)
        if not snap:
            return None
        # Get current max version
        conn = await get_connection()
        try:
            result = await conn.execute(
                text(
                    "SELECT MAX(version) FROM analyzer_hierarchy_snapshots "
                    "WHERE novel_id = :novel_id"
                ),
                {"novel_id": novel_id},
            )
            max_v = result.scalar_one()
        finally:
            await conn.close()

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
    from src.db import world_structure_store
    from src.db.database import get_connection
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
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                "SELECT fact_json FROM analyzer_chapter_facts "
                "WHERE novel_id = :novel_id ORDER BY chapter_id"
            ),
            {"novel_id": novel_id},
        )
        rows = result.fetchall()
    finally:
        await conn.close()

    loc_freq: Counter = Counter()
    chapter_settings: dict[int, str] = {}
    location_chapters: dict[str, list[int]] = {}
    tiers = ws.location_tiers if ws.location_tiers else {}

    for row in rows:
        data = row[0]  # fact_json(JSONB,直接为 dict)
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
