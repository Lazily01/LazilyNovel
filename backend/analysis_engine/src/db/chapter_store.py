"""Data access layer for chapter reading and user state (ORM)."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import (
    AnalyzerBookmark,
    AnalyzerChapter,
    AnalyzerChapterFact,
    AnalyzerUserState,
)
from src.db import main_app_bridge
from src.db.database import async_session


# ─── 旧路径:analyzer chapters 直读(仅用于 legacy analyzer novel,如预烤 sample)───
# 主应用故事走 main_app_bridge 读 Postgres;novel_id 不是 int 的视为 legacy。

_LEGACY_COLUMNS = (
    AnalyzerChapter.id,
    AnalyzerChapter.novel_id,
    AnalyzerChapter.chapter_num,
    AnalyzerChapter.volume_num,
    AnalyzerChapter.volume_title,
    AnalyzerChapter.title,
    AnalyzerChapter.content,
    AnalyzerChapter.word_count,
    AnalyzerChapter.analysis_status,
    AnalyzerChapter.analyzed_at,
    AnalyzerChapter.is_excluded,
    AnalyzerChapter.error_type,
)


def _legacy_row(d: dict) -> dict:
    """legacy 章节行:is_excluded 布尔归一为 0/1 保持响应契约。"""
    d["is_excluded"] = 1 if d.get("is_excluded") else 0
    return d


async def _legacy_list_chapters(novel_id: str) -> list[dict]:
    async with async_session() as session:
        rows = (
            await session.execute(
                select(*_LEGACY_COLUMNS)
                .where(AnalyzerChapter.novel_id == novel_id)
                .order_by(AnalyzerChapter.chapter_num)
            )
        ).all()
        return [_legacy_row(dict(row._mapping)) for row in rows]


async def _legacy_get_chapter_content(novel_id: str, chapter_num: int) -> dict | None:
    async with async_session() as session:
        row = (
            await session.execute(
                select(*_LEGACY_COLUMNS).where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.chapter_num == chapter_num,
                )
            )
        ).first()
        return _legacy_row(dict(row._mapping)) if row else None


async def list_chapters(novel_id: str) -> list[dict]:
    """List all chapters for a novel with analysis status and volume info.

    主应用故事:章节列表来自 Postgres,分析状态来自 analyzer(若无行=未分析)。
    legacy novel(novel_id 非 int):analyzer 直读。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return await _legacy_list_chapters(novel_id)

    pg_chapters = await main_app_bridge.fetch_chapters(story_id)
    if not pg_chapters:
        return []

    # 拉 analyzer 侧分析状态(chapter_num -> row)
    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    AnalyzerChapter.chapter_num,
                    AnalyzerChapter.analysis_status,
                    AnalyzerChapter.analyzed_at,
                    AnalyzerChapter.is_excluded,
                    AnalyzerChapter.error_type,
                ).where(AnalyzerChapter.novel_id == novel_id)
            )
        ).all()
    state_by_num: dict[int, dict] = {
        r.chapter_num: {
            "analysis_status": r.analysis_status,
            "analyzed_at": r.analyzed_at,
            "is_excluded": r.is_excluded,
        }
        for r in rows
    }

    out: list[dict] = []
    for pg in pg_chapters:
        num = pg["chapter_number"]
        st = state_by_num.get(num)
        out.append(
            {
                "id": None,  # 未分析的章没有 analyzer 行;分析时 ensure
                "novel_id": novel_id,
                "chapter_num": num,
                "volume_num": pg.get("volume_number"),
                "volume_title": pg.get("volume_title"),
                "title": pg.get("title") or "",
                "content": "",  # 列表不返正文;用 get_chapter_content 取
                "word_count": len(main_app_bridge.html_to_plain(pg.get("novel_content"))),
                "analysis_status": st["analysis_status"] if st else "pending",
                "analyzed_at": st["analyzed_at"] if st else None,
                "is_excluded": 1 if (st and st["is_excluded"]) else 0,
            }
        )
    return out


async def _ensure_chapter_row(
    novel_id: str, story_id: int, pg: dict
) -> dict:
    """确保 analyzer chapters 行存在(供 chapter_facts 引用 + 存分析状态)。

    正文不写入 analyzer(content 留 NULL)。返回含 id 的完整行(正文取自 Postgres)。
    """
    from src.db import novel_store  # 延迟引入避免循环

    # 先确保 novels 行存在(chapters.novel_id REFERENCES novels(id))
    await novel_store.ensure_novel_row(novel_id)

    content_plain = main_app_bridge.html_to_plain(pg.get("novel_content"))
    stmt = pg_insert(AnalyzerChapter).values(
        novel_id=novel_id,
        chapter_num=pg["chapter_number"],
        volume_num=pg.get("volume_number"),
        volume_title=pg.get("volume_title"),
        title=pg.get("title") or "",
        content=None,
        word_count=len(content_plain),
        analysis_status="pending",
        is_excluded=False,
    )
    stmt = stmt.on_conflict_do_nothing(
        index_elements=[AnalyzerChapter.novel_id, AnalyzerChapter.chapter_num]
    )
    async with async_session() as session:
        await session.execute(stmt)
        await session.commit()
        row = (
            await session.execute(
                select(
                    AnalyzerChapter.id,
                    AnalyzerChapter.novel_id,
                    AnalyzerChapter.chapter_num,
                    AnalyzerChapter.volume_num,
                    AnalyzerChapter.volume_title,
                    AnalyzerChapter.title,
                    AnalyzerChapter.word_count,
                    AnalyzerChapter.analysis_status,
                    AnalyzerChapter.analyzed_at,
                    AnalyzerChapter.is_excluded,
                    AnalyzerChapter.error_type,
                ).where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.chapter_num == pg["chapter_number"],
                )
            )
        ).first()

    d = dict(row._mapping) if row else {}
    d["content"] = content_plain  # 正文来自 Postgres(live)
    return d


async def ensure_chapters_registered(
    novel_id: str,
    chapter_nums: list[int] | None = None,
) -> int:
    """将主应用尚未建镜像行的章节同步登记到 analyzer_chapters（幂等、无 LLM 调用）。

    修复 memory-chain/backfill 等按 target_chapters 启动的任务在校验归属前
    因章节首次尚未进 analyzer_chapters 而误报「Retry chapters no longer belong」的问题。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return 0
    pg_chapters = await main_app_bridge.fetch_chapters(story_id)
    if not pg_chapters:
        return 0
    selected = set(chapter_nums) if chapter_nums is not None else None
    rows = []
    for pg in pg_chapters:
        num = pg["chapter_number"]
        if num <= 0:
            continue
        if selected is not None and num not in selected:
            continue
        content_plain = main_app_bridge.html_to_plain(pg.get("novel_content"))
        rows.append({
            "novel_id": novel_id,
            "chapter_num": num,
            "volume_num": pg.get("volume_number"),
            "volume_title": pg.get("volume_title"),
            "title": pg.get("title") or "",
            "content": None,
            "word_count": len(content_plain),
            "analysis_status": "pending",
            "is_excluded": False,
        })
    if not rows:
        return 0
    from src.db import novel_store

    await novel_store.ensure_novel_row(novel_id)
    stmt = pg_insert(AnalyzerChapter).values(rows).on_conflict_do_nothing(
        index_elements=[AnalyzerChapter.novel_id, AnalyzerChapter.chapter_num]
    )
    async with async_session() as session:
        res = await session.execute(stmt)
        await session.commit()
        return int(res.rowcount or 0)


async def get_chapter_content(novel_id: str, chapter_num: int) -> dict | None:
    """Get a single chapter's full content + analysis state.

    主应用故事:正文来自 Postgres(现剥纯文本),分析状态来自 analyzer。
    legacy novel:analyzer 直读。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return await _legacy_get_chapter_content(novel_id, chapter_num)

    pg = await main_app_bridge.fetch_chapter(story_id, chapter_num)
    if not pg:
        return None

    # 确保 analyzer 行存在(chapter_facts FK + 状态),再返回带 id 的行
    return await _ensure_chapter_row(novel_id, story_id, pg)


async def get_chapter_entities(novel_id: str, chapter_num: int) -> list[dict]:
    """Get entity names from a chapter's ChapterFact for highlighting."""
    async with async_session() as session:
        fact = (
            await session.execute(
                select(AnalyzerChapterFact.fact_json)
                .join(
                    AnalyzerChapter,
                    (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
                    & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id),
                )
                .where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.chapter_num == chapter_num,
                )
            )
        ).scalar_one_or_none()
    if not fact:
        return []

    entities: list[dict] = []

    for ch in fact.get("characters", []):
        if ch.get("name"):
            entities.append({"name": ch["name"], "type": "person"})
        # Include aliases for highlighting (猢狲→孙悟空, 行者→孙行者, etc.)
        for alias in ch.get("new_aliases", []):
            if alias and len(alias) >= 2:
                entities.append({"name": alias, "type": "person"})

    for loc in fact.get("locations", []):
        if loc.get("name"):
            entities.append({"name": loc["name"], "type": "location"})

    for ie in fact.get("item_events", []):
        if ie.get("item_name"):
            entities.append({"name": ie["item_name"], "type": "item"})

    for oe in fact.get("org_events", []):
        if oe.get("org_name"):
            entities.append({"name": oe["org_name"], "type": "org"})

    for nc in fact.get("new_concepts", []):
        if nc.get("name"):
            entities.append({"name": nc["name"], "type": "concept"})

    # Also extract person names from event participants and
    # location names from event locations (LLM sometimes puts
    # entities only in events instead of the dedicated arrays)
    for ev in fact.get("events", []):
        for p in ev.get("participants", []):
            if p:
                entities.append({"name": p, "type": "person"})
        loc = ev.get("location")
        # Skip compound locations like "山村/七玄门" or "山村→城镇"
        if loc and "/" not in loc and "→" not in loc and "(" not in loc:
            entities.append({"name": loc, "type": "location"})

    # Also extract person names from relationship facts
    for rel in fact.get("relationships", []):
        if rel.get("person_a"):
            entities.append({"name": rel["person_a"], "type": "person"})
        if rel.get("person_b"):
            entities.append({"name": rel["person_b"], "type": "person"})

    # Enrich with global alias_map: for each person in this chapter,
    # add all their known aliases from across the entire novel.
    # This ensures "猴王" (from ch2+) is highlighted in ch1 where
    # the character appears as "石猴" with only "美猴王"/"孙悟空" as local aliases.
    try:
        from src.services.alias_resolver import build_alias_map

        alias_map = await build_alias_map(novel_id)
        # Build reverse map: canonical → all aliases
        canon_to_aliases: dict[str, set[str]] = {}
        for alias, canon in alias_map.items():
            canon_to_aliases.setdefault(canon, set()).add(alias)

        chapter_person_names = {
            e["name"] for e in entities if e["type"] == "person"
        }
        extra_aliases: list[dict] = []
        for person_name in chapter_person_names:
            canonical = alias_map.get(person_name, person_name)
            for alias in canon_to_aliases.get(canonical, set()):
                if len(alias) >= 2:
                    extra_aliases.append({"name": alias, "type": "person"})
        entities.extend(extra_aliases)
    except Exception:
        pass  # Non-fatal: global aliases are a nice-to-have

    # For disambiguated entities (e.g., "傲来国·樵夫"), also add the
    # base name ("樵夫") so the original text word gets highlighted.
    # The base name carries a `canonical` field pointing to the full
    # disambiguated name, so clicks resolve to the correct entity card.
    extra_base: list[dict] = []
    for e in entities:
        name = e["name"]
        if "·" in name:
            base = name.split("·", 1)[1]
            if len(base) >= 2:
                extra_base.append({
                    "name": base,
                    "type": e["type"],
                    "canonical": name,
                })
    entities.extend(extra_base)

    # Deduplicate by (name, type)
    seen: set[tuple[str, str]] = set()
    unique: list[dict] = []
    for e in entities:
        key = (e["name"], e["type"])
        if key not in seen:
            seen.add(key)
            unique.append(e)

    return unique


async def get_user_state(novel_id: str) -> dict | None:
    """Get the user's reading state for a novel."""
    async with async_session() as session:
        state = await session.get(AnalyzerUserState, novel_id)
    if state is None:
        return None
    return {
        "novel_id": state.novel_id,
        "last_chapter": state.last_chapter,
        "scroll_position": state.scroll_position,
        "chapter_range": state.chapter_range,
        "updated_at": state.updated_at,
    }


async def search_chapters(
    novel_id: str, query: str, limit: int = 50
) -> list[dict]:
    """Full-text search across all chapters of a novel.

    主应用故事:在 Postgres 章节正文(现剥纯文本)里搜。
    legacy novel:analyzer ILIKE。
    """
    if not query:
        return []
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        # legacy 路径(ILIKE 保持与原 SQLite LIKE 一致的 ASCII 大小写不敏感)
        async with async_session() as session:
            rows = (
                await session.execute(
                    select(
                        AnalyzerChapter.chapter_num,
                        AnalyzerChapter.title,
                        AnalyzerChapter.content,
                    )
                    .where(
                        AnalyzerChapter.novel_id == novel_id,
                        AnalyzerChapter.content.ilike(f"%{query}%"),
                    )
                    .order_by(AnalyzerChapter.chapter_num)
                    .limit(limit)
                )
            ).all()
    else:
        pg_chapters = await main_app_bridge.fetch_chapters(story_id)
        q_lower = query.lower()
        matched = []
        for pg in pg_chapters:
            content = main_app_bridge.html_to_plain(pg.get("novel_content"))
            idx = content.lower().find(q_lower)
            if idx < 0:
                continue
            start = max(0, idx - 50)
            end = min(len(content), idx + len(query) + 50)
            snippet = content[start:end]
            if start > 0:
                snippet = "..." + snippet
            if end < len(content):
                snippet = snippet + "..."
            matched.append(
                {"chapter_num": pg["chapter_number"], "title": pg.get("title") or "", "snippet": snippet}
            )
            if len(matched) >= limit:
                break
        return matched

    results: list[dict] = []
    for chapter_num, title, content in rows:
        idx = content.lower().find(query.lower())
        if idx < 0:
            continue
        start = max(0, idx - 50)
        end = min(len(content), idx + len(query) + 50)
        snippet = content[start:end]
        if start > 0:
            snippet = "..." + snippet
        if end < len(content):
            snippet = snippet + "..."
        results.append(
            {"chapter_num": chapter_num, "title": title, "snippet": snippet}
        )
    return results


async def save_user_state(
    novel_id: str,
    last_chapter: int,
    scroll_position: float = 0.0,
    chapter_range: str | None = None,
) -> None:
    """Save or update the user's reading state."""
    stmt = pg_insert(AnalyzerUserState).values(
        novel_id=novel_id,
        last_chapter=last_chapter,
        scroll_position=scroll_position,
        chapter_range=chapter_range,
        updated_at=func.now(),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[AnalyzerUserState.novel_id],
        set_={
            "last_chapter": stmt.excluded.last_chapter,
            "scroll_position": stmt.excluded.scroll_position,
            "chapter_range": stmt.excluded.chapter_range,
            "updated_at": func.now(),
        },
    )
    async with async_session() as session:
        await session.execute(stmt)
        await session.commit()


async def set_chapters_excluded(
    novel_id: str,
    chapter_nums: list[int],
    excluded: bool,
) -> None:
    """Batch set is_excluded for specified chapters.

    When restoring (excluded=False), also resets analysis_status to 'pending'
    so the chapters can be re-analyzed.
    """
    if not chapter_nums:
        return
    async with async_session() as session:
        if excluded:
            await session.execute(
                update(AnalyzerChapter)
                .where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.chapter_num.in_(chapter_nums),
                )
                .values(is_excluded=True)
            )
        else:
            await session.execute(
                update(AnalyzerChapter)
                .where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.chapter_num.in_(chapter_nums),
                )
                .values(is_excluded=False, analysis_status="pending", analyzed_at=None)
            )
        await session.commit()


async def get_bookmarks(novel_id: str) -> list[dict]:
    """List all bookmarks for a novel."""
    async with async_session() as session:
        rows = (
            await session.execute(
                select(AnalyzerBookmark)
                .where(AnalyzerBookmark.novel_id == novel_id)
                .order_by(AnalyzerBookmark.created_at.desc())
            )
        ).scalars().all()
        return [
            {
                "id": b.id,
                "novel_id": b.novel_id,
                "chapter_num": b.chapter_num,
                "scroll_position": b.scroll_position,
                "note": b.note,
                "created_at": b.created_at,
            }
            for b in rows
        ]


async def add_bookmark(
    novel_id: str,
    chapter_num: int,
    scroll_position: float = 0.0,
    note: str = "",
) -> dict:
    """Add a bookmark. Returns the created bookmark."""
    async with async_session() as session:
        bookmark = AnalyzerBookmark(
            novel_id=novel_id,
            chapter_num=chapter_num,
            scroll_position=round(scroll_position, 4),
            note=note,
        )
        session.add(bookmark)
        await session.commit()
        await session.refresh(bookmark)
        return {
            "id": bookmark.id,
            "novel_id": bookmark.novel_id,
            "chapter_num": bookmark.chapter_num,
            "scroll_position": bookmark.scroll_position,
            "note": bookmark.note,
            "created_at": bookmark.created_at,
        }


async def delete_bookmark(bookmark_id: int) -> bool:
    """Delete a bookmark by ID."""
    async with async_session() as session:
        result = await session.execute(
            delete(AnalyzerBookmark).where(AnalyzerBookmark.id == bookmark_id)
        )
        await session.commit()
        return (result.rowcount or 0) > 0


async def delete_analyzer_chapter(novel_id: str, chapter_num: int) -> int:
    """删除章节镜像行（主应用章节真被删时调用）。

    只清事实会留下 analyzer_chapters 行，分析/图谱接口仍会把它当成待分析章；
    镜像行必须和主应用章节一起消失，之后同章号重建时会重新 ensure。
    """
    async with async_session() as session:
        result = await session.execute(
            delete(AnalyzerChapter).where(
                AnalyzerChapter.novel_id == novel_id,
                AnalyzerChapter.chapter_num == chapter_num,
            )
        )
        await session.commit()
        return result.rowcount or 0


async def delete_chapter_facts(
    novel_id: str,
    chapter_nums: list[int],
    *, expected_content: str | None = None,
) -> int:
    """Archive paid facts atomically before clearing their active projection."""
    if not chapter_nums:
        return 0
    if expected_content is not None and len(chapter_nums) != 1:
        raise ValueError("源版本保护只用于单章清理")
    async with async_session() as session:
        chapter_ids = list((await session.scalars(select(AnalyzerChapter.id).where(
            AnalyzerChapter.novel_id == novel_id, AnalyzerChapter.chapter_num.in_(chapter_nums),
        ).order_by(AnalyzerChapter.id).with_for_update())).all())
        if not chapter_ids:
            return 0
        if expected_content is not None:
            story_id = main_app_bridge.to_main_story_id(novel_id)
            if story_id is None:
                live = await session.scalar(select(AnalyzerChapter.content).where(
                    AnalyzerChapter.id == chapter_ids[0]))
            else:
                from shared.models.chapter import Chapter
                live_html = await session.scalar(select(Chapter.novel_content).where(
                    Chapter.story_id == story_id, Chapter.chapter_number == chapter_nums[0],
                ).with_for_update())
                live = main_app_bridge.html_to_plain(live_html)
            if live != expected_content:
                raise ValueError("正文在旧记忆清理前已经变化，未清理当前事实")
        facts = list((await session.scalars(select(AnalyzerChapterFact).where(
            AnalyzerChapterFact.novel_id == novel_id, AnalyzerChapterFact.chapter_id.in_(chapter_ids),
        ).order_by(AnalyzerChapterFact.id).with_for_update())).all())
        from src.db.fact_revision_store import archive_snapshot

        for fact in facts:
            snapshot = {column.name: getattr(fact, column.name) for column in AnalyzerChapterFact.__table__.columns}
            # An unversioned legacy result is still recoverable for inspection;
            # do not invent a current-source hash that would authorize restore.
            digest = (fact.fact_json.get("source_digest") or "") if isinstance(fact.fact_json, dict) else ""
            await archive_snapshot(session, novel_id, fact.chapter_id, snapshot, digest)
        result = await session.execute(
            delete(AnalyzerChapterFact).where(
                AnalyzerChapterFact.novel_id == novel_id,
                AnalyzerChapterFact.chapter_id.in_(chapter_ids),
            )
        )
        await session.commit()
        return result.rowcount or 0
