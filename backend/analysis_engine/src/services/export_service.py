"""Export / import novel data as JSON for migration between machines."""

import json
import logging
import uuid

from sqlalchemy import text

from src.db.database import get_connection, jsonb_bind

logger = logging.getLogger(__name__)

CURRENT_FORMAT_VERSION = 5
SUPPORTED_FORMAT_VERSIONS = {1, 2, 3, 4, 5}


def _to_json_obj(v):
    """把导入数据中的 JSON 字段归一为 Python 对象。

    旧版导出文件(v1-v4,SQLite 时代)里 JSON 列是字符串,新版(v5,
    JSONB)是对象;导入端统一解析,保证两种来源都能入库。
    """
    if v is None:
        return None
    if isinstance(v, str):
        try:
            return json.loads(v)
        except (json.JSONDecodeError, ValueError):
            return v
    return v


async def _build_precomputed(novel_id: str) -> dict | None:
    """Build precomputed visualization data for desktop .air import.

    Calls visualization_service, encyclopedia_service, etc. to generate
    pre-aggregated data so the Tauri desktop app can directly write .json.gz
    files without reimplementing Python aggregation logic in Rust.
    """
    try:
        from src.services.visualization_service import (
            get_analyzed_range,
            get_graph_data,
            get_map_data,
            get_timeline_data,
            get_factions_data,
        )
        from src.services.encyclopedia_service import (
            get_category_stats,
            get_encyclopedia_entries,
        )
        from src.db.world_structure_store import load_with_overrides

        ch_start, ch_end = await get_analyzed_range(novel_id)
        if ch_start == 0 and ch_end == 0:
            logger.warning("Novel %s has no analyzed chapters, skipping precomputed", novel_id)
            return None

        graph = await get_graph_data(novel_id, ch_start, ch_end)
        map_data = await get_map_data(novel_id, ch_start, ch_end)
        timeline = await get_timeline_data(novel_id, ch_start, ch_end)
        factions = await get_factions_data(novel_id, ch_start, ch_end)

        encyclopedia = await get_encyclopedia_entries(novel_id)
        encyclopedia_stats = await get_category_stats(novel_id)

        ws = await load_with_overrides(novel_id)
        world_structure = ws.model_dump() if ws else None

        return {
            "graph": graph,
            "map": map_data,
            "timeline": timeline,
            "encyclopedia": encyclopedia,
            "encyclopedia_stats": encyclopedia_stats,
            "factions": factions,
            "world_structure": world_structure,
        }
    except Exception as e:
        logger.error("Failed to build precomputed data for %s: %s", novel_id, e)
        raise RuntimeError(f"生成预计算数据失败: {e}") from e


async def export_novel(novel_id: str, *, skip_content: bool = False) -> dict:
    """Export a novel with all associated data.

    Format v5 adds: scenes_json, cost/quality columns, map_layouts,
    layer_layouts, conversations + messages.
    """
    conn = await get_connection()
    try:
        # Novel metadata
        cur = await conn.execute(
            text(
                "SELECT id, title, author, file_hash, total_chapters, total_words, "
                "prescan_status, synopsis, created_at, updated_at "
                "FROM analyzer_novels WHERE id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        novel_row = cur.fetchone()
        if not novel_row:
            raise ValueError(f"Novel {novel_id} not found")
        novel = dict(novel_row._mapping)

        # Chapters (all columns including error tracking)
        chapter_cols = (
            "chapter_num, volume_num, volume_title, title, word_count, "
            "analysis_status, analyzed_at, is_excluded, analysis_error, error_type"
        )
        if not skip_content:
            chapter_cols = (
                "chapter_num, volume_num, volume_title, title, content, word_count, "
                "analysis_status, analyzed_at, is_excluded, analysis_error, error_type"
            )
        cur = await conn.execute(
            text(
                f"SELECT {chapter_cols} FROM analyzer_chapters "
                "WHERE novel_id = :novel_id ORDER BY chapter_num"
            ),
            {"novel_id": novel_id},
        )
        chapters = [dict(r._mapping) for r in cur.fetchall()]

        # Chapter facts (all columns: scenes, cost, quality)
        cur = await conn.execute(
            text(
                """
                SELECT cf.chapter_id, c.chapter_num, cf.fact_json, cf.scenes_json,
                       cf.llm_model, cf.extracted_at, cf.extraction_ms,
                       cf.input_tokens, cf.output_tokens, cf.cost_usd, cf.cost_cny,
                       cf.is_truncated, cf.segment_count
                FROM analyzer_chapter_facts cf
                JOIN analyzer_chapters c ON c.id = cf.chapter_id AND c.novel_id = cf.novel_id
                WHERE cf.novel_id = :novel_id
                """
            ),
            {"novel_id": novel_id},
        )
        facts = [dict(r._mapping) for r in cur.fetchall()]

        # User state
        cur = await conn.execute(
            text(
                "SELECT last_chapter, scroll_position, chapter_range, updated_at "
                "FROM analyzer_user_state WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        user_state_row = cur.fetchone()
        user_state = dict(user_state_row._mapping) if user_state_row else None

        # Entity dictionary (filter out noise 'unknown' type)
        cur = await conn.execute(
            text(
                "SELECT name, entity_type, frequency, confidence, aliases, source, sample_context "
                "FROM analyzer_entity_dictionary "
                "WHERE novel_id = :novel_id AND entity_type != 'unknown' ORDER BY frequency DESC"
            ),
            {"novel_id": novel_id},
        )
        entity_dictionary = [dict(r._mapping) for r in cur.fetchall()]

        # World structures
        cur = await conn.execute(
            text(
                "SELECT structure_json, source_chapters "
                "FROM analyzer_world_structures WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        ws_row = cur.fetchone()
        world_structures = dict(ws_row._mapping) if ws_row else None

        # Bookmarks
        cur = await conn.execute(
            text(
                "SELECT chapter_num, scroll_position, note, created_at "
                "FROM analyzer_bookmarks WHERE novel_id = :novel_id ORDER BY created_at"
            ),
            {"novel_id": novel_id},
        )
        bookmarks = [dict(r._mapping) for r in cur.fetchall()]

        # Map user overrides
        cur = await conn.execute(
            text(
                "SELECT location_name, x, y, lat, lng, constraint_type, locked_parent, updated_at "
                "FROM analyzer_map_user_overrides WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        map_user_overrides = [dict(r._mapping) for r in cur.fetchall()]

        # World structure overrides
        cur = await conn.execute(
            text(
                "SELECT override_type, override_key, override_json, created_at "
                "FROM analyzer_world_structure_overrides WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        ws_overrides = [dict(r._mapping) for r in cur.fetchall()]

        # v5: Map layouts (computed layout cache + quality baseline)
        cur = await conn.execute(
            text(
                "SELECT chapter_hash, layout_json, layout_mode, terrain_path, satisfaction_json, created_at "
                "FROM analyzer_map_layouts WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        map_layouts = [dict(r._mapping) for r in cur.fetchall()]

        # v5: Layer layouts (multi-layer visualization positions)
        cur = await conn.execute(
            text(
                "SELECT layer_id, chapter_hash, layout_json, layout_mode, terrain_path, created_at "
                "FROM analyzer_layer_layouts WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        layer_layouts = [dict(r._mapping) for r in cur.fetchall()]

        # v5: Conversations + messages (Q&A chat history)
        cur = await conn.execute(
            text(
                "SELECT id, title, created_at, updated_at "
                "FROM analyzer_conversations WHERE novel_id = :novel_id ORDER BY created_at"
            ),
            {"novel_id": novel_id},
        )
        conversations = [dict(r._mapping) for r in cur.fetchall()]

        messages = []
        if conversations:
            conv_ids = [c["id"] for c in conversations]
            ids = {f"cid{i}": cid for i, cid in enumerate(conv_ids)}
            placeholders = ",".join(f":{k}" for k in ids)
            cur = await conn.execute(
                text(
                    f"SELECT conversation_id, role, content, sources_json, created_at "
                    f"FROM analyzer_messages WHERE conversation_id IN ({placeholders}) "
                    f"ORDER BY created_at"
                ),
                ids,
            )
            messages = [dict(r._mapping) for r in cur.fetchall()]

        # v4: Build precomputed visualization data for desktop import
        precomputed = await _build_precomputed(novel_id)

        result = {
            "format_version": CURRENT_FORMAT_VERSION,
            "novel": novel,
            "chapters": chapters,
            "chapter_facts": facts,
            "user_state": user_state,
            "entity_dictionary": entity_dictionary,
            "world_structures": world_structures,
            "bookmarks": bookmarks,
            "map_user_overrides": map_user_overrides,
            "world_structure_overrides": ws_overrides,
            "map_layouts": map_layouts,
            "layer_layouts": layer_layouts,
            "conversations": conversations,
            "messages": messages,
        }
        if precomputed:
            result["precomputed"] = precomputed
        return result
    finally:
        await conn.close()


async def import_novel(data: dict, overwrite: bool = False) -> dict:
    """Import a novel from exported JSON data (supports v1-v5).

    If overwrite=True and a novel with the same title exists, replace it.
    Otherwise create with a fresh ID.
    """
    version = data.get("format_version")
    if version not in SUPPORTED_FORMAT_VERSIONS:
        raise ValueError(f"Unsupported export format version: {version}")

    novel_meta = data["novel"]
    chapters = data.get("chapters", [])
    facts = data.get("chapter_facts", [])
    user_state = data.get("user_state")
    entity_dict = data.get("entity_dictionary", [])
    world_struct = data.get("world_structures")
    bookmarks = data.get("bookmarks", [])
    map_overrides = data.get("map_user_overrides", [])
    ws_overrides = data.get("world_structure_overrides", [])
    map_layouts = data.get("map_layouts", [])
    layer_layouts = data.get("layer_layouts", [])
    conversations = data.get("conversations", [])
    messages = data.get("messages", [])

    conn = await get_connection()
    try:
        # Check for existing novel by title or file_hash
        file_hash = novel_meta.get("file_hash")
        if file_hash:
            cur = await conn.execute(
                text(
                    "SELECT id FROM analyzer_novels WHERE title = :title OR file_hash = :file_hash"
                ),
                {"title": novel_meta["title"], "file_hash": file_hash},
            )
        else:
            cur = await conn.execute(
                text("SELECT id FROM analyzer_novels WHERE title = :title"),
                {"title": novel_meta["title"]},
            )
        existing_row = cur.fetchone()

        if existing_row and overwrite:
            await conn.execute(
                text("DELETE FROM analyzer_novels WHERE id = :id"),
                {"id": existing_row[0]},
            )

        novel_id = str(uuid.uuid4())

        # Insert novel
        prescan_status = novel_meta.get("prescan_status", "pending")
        await conn.execute(
            text(
                "INSERT INTO analyzer_novels "
                "(id, title, author, file_hash, total_chapters, total_words, prescan_status, synopsis, created_at, updated_at) "
                "VALUES (:id, :title, :author, :file_hash, :total_chapters, :total_words, :prescan_status, :synopsis, :created_at, :updated_at)"
            ),
            {
                "id": novel_id,
                "title": novel_meta["title"],
                "author": novel_meta.get("author"),
                "file_hash": novel_meta.get("file_hash"),
                "total_chapters": novel_meta.get("total_chapters", len(chapters)),
                "total_words": novel_meta.get("total_words", 0),
                "prescan_status": prescan_status,
                "synopsis": novel_meta.get("synopsis"),
                "created_at": novel_meta.get("created_at"),
                "updated_at": novel_meta.get("updated_at"),
            },
        )

        # Insert chapters (all columns including error tracking)
        if chapters:
            await conn.execute(
                text(
                    "INSERT INTO analyzer_chapters "
                    "(novel_id, chapter_num, volume_num, volume_title, title, content, word_count, "
                    "analysis_status, analyzed_at, is_excluded, analysis_error, error_type) "
                    "VALUES (:novel_id, :chapter_num, :volume_num, :volume_title, :title, :content, :word_count, "
                    ":analysis_status, :analyzed_at, :is_excluded, :analysis_error, :error_type)"
                ),
                [
                    {
                        "novel_id": novel_id,
                        "chapter_num": ch["chapter_num"],
                        "volume_num": ch.get("volume_num"),
                        "volume_title": ch.get("volume_title"),
                        "title": ch["title"],
                        "content": ch.get("content", ""),
                        "word_count": ch.get("word_count", 0),
                        "analysis_status": ch.get("analysis_status", "pending"),
                        "analyzed_at": ch.get("analyzed_at"),
                        "is_excluded": ch.get("is_excluded", 0),
                        "analysis_error": ch.get("analysis_error"),
                        "error_type": ch.get("error_type"),
                    }
                    for ch in chapters
                ],
            )

        # Re-insert chapter facts, mapping chapter_num → new chapter_id
        if facts:
            cur = await conn.execute(
                text("SELECT id, chapter_num FROM analyzer_chapters WHERE novel_id = :novel_id"),
                {"novel_id": novel_id},
            )
            ch_map = {row[1]: row[0] for row in cur.fetchall()}

            for fact in facts:
                chapter_num = fact.get("chapter_num")
                if chapter_num is not None and chapter_num in ch_map:
                    await conn.execute(
                        text(
                            """
                            INSERT INTO analyzer_chapter_facts
                               (novel_id, chapter_id, fact_json, scenes_json, llm_model,
                                extracted_at, extraction_ms, input_tokens, output_tokens,
                                cost_usd, cost_cny, is_truncated, segment_count)
                            VALUES (:novel_id, :chapter_id, :fact_json, :scenes_json, :llm_model,
                                    :extracted_at, :extraction_ms, :input_tokens, :output_tokens,
                                    :cost_usd, :cost_cny, :is_truncated, :segment_count)
                            """
                        ),
                        {
                            "novel_id": novel_id,
                            "chapter_id": ch_map[chapter_num],
                            "fact_json": _to_json_obj(fact["fact_json"]),
                            "scenes_json": _to_json_obj(fact.get("scenes_json")),
                            "llm_model": fact.get("llm_model"),
                            "extracted_at": fact.get("extracted_at"),
                            "extraction_ms": fact.get("extraction_ms"),
                            "input_tokens": fact.get("input_tokens"),
                            "output_tokens": fact.get("output_tokens"),
                            "cost_usd": fact.get("cost_usd"),
                            "cost_cny": fact.get("cost_cny"),
                            "is_truncated": fact.get("is_truncated", 0),
                            "segment_count": fact.get("segment_count", 1),
                        },
                    )

        # Restore user state
        if user_state:
            await conn.execute(
                text(
                    "INSERT INTO analyzer_user_state "
                    "(novel_id, last_chapter, scroll_position, chapter_range, updated_at) "
                    "VALUES (:novel_id, :last_chapter, :scroll_position, :chapter_range, :updated_at)"
                ),
                {
                    "novel_id": novel_id,
                    "last_chapter": user_state.get("last_chapter"),
                    "scroll_position": user_state.get("scroll_position"),
                    "chapter_range": user_state.get("chapter_range"),
                    "updated_at": user_state.get("updated_at"),
                },
            )

        # Import entity dictionary
        if entity_dict:
            await conn.execute(
                text(
                    "INSERT INTO analyzer_entity_dictionary "
                    "(novel_id, name, entity_type, frequency, confidence, aliases, source, sample_context) "
                    "VALUES (:novel_id, :name, :entity_type, :frequency, :confidence, :aliases, :source, :sample_context)"
                ),
                [
                    {
                        "novel_id": novel_id,
                        "name": e["name"],
                        "entity_type": e.get("entity_type"),
                        "frequency": e.get("frequency", 0),
                        "confidence": e.get("confidence", "medium"),
                        "aliases": _to_json_obj(e.get("aliases")) or [],
                        "source": e.get("source", "import"),
                        "sample_context": e.get("sample_context"),
                    }
                    for e in entity_dict
                ],
            )

        # Import world structures
        if world_struct:
            await conn.execute(
                text(
                    "INSERT INTO analyzer_world_structures (novel_id, structure_json, source_chapters) "
                    "VALUES (:novel_id, :structure_json, :source_chapters)"
                ),
                {
                    "novel_id": novel_id,
                    "structure_json": _to_json_obj(world_struct["structure_json"]),
                    "source_chapters": _to_json_obj(world_struct.get("source_chapters")) or [],
                },
            )

        # Import bookmarks
        if bookmarks:
            await conn.execute(
                text(
                    "INSERT INTO analyzer_bookmarks "
                    "(novel_id, chapter_num, scroll_position, note, created_at) "
                    "VALUES (:novel_id, :chapter_num, :scroll_position, :note, :created_at)"
                ),
                [
                    {
                        "novel_id": novel_id,
                        "chapter_num": b["chapter_num"],
                        "scroll_position": b.get("scroll_position", 0),
                        "note": b.get("note", ""),
                        "created_at": b.get("created_at"),
                    }
                    for b in bookmarks
                ],
            )

        # Import map user overrides
        if map_overrides:
            await conn.execute(
                text(
                    "INSERT INTO analyzer_map_user_overrides "
                    "(novel_id, location_name, x, y, lat, lng, constraint_type, locked_parent, updated_at) "
                    "VALUES (:novel_id, :location_name, :x, :y, :lat, :lng, :constraint_type, :locked_parent, :updated_at)"
                ),
                [
                    {
                        "novel_id": novel_id,
                        "location_name": o["location_name"],
                        "x": o.get("x"),
                        "y": o.get("y"),
                        "lat": o.get("lat"),
                        "lng": o.get("lng"),
                        "constraint_type": o.get("constraint_type", "position"),
                        "locked_parent": o.get("locked_parent"),
                        "updated_at": o.get("updated_at"),
                    }
                    for o in map_overrides
                ],
            )

        # Import world structure overrides
        if ws_overrides:
            await conn.execute(
                text(
                    "INSERT INTO analyzer_world_structure_overrides "
                    "(novel_id, override_type, override_key, override_json, created_at) "
                    "VALUES (:novel_id, :override_type, :override_key, :override_json, :created_at)"
                ),
                [
                    {
                        "novel_id": novel_id,
                        "override_type": o["override_type"],
                        "override_key": o["override_key"],
                        "override_json": _to_json_obj(o["override_json"]),
                        "created_at": o.get("created_at"),
                    }
                    for o in ws_overrides
                ],
            )

        # v5: Import map layouts
        if map_layouts:
            await conn.execute(
                jsonb_bind(
                    "INSERT INTO analyzer_map_layouts "
                    "(novel_id, chapter_hash, layout_json, layout_mode, terrain_path, satisfaction_json, created_at) "
                    "VALUES (:novel_id, :chapter_hash, :layout_json, :layout_mode, :terrain_path, :satisfaction_json, :created_at)",
                    "layout_json",
                    "satisfaction_json",
                ),
                [
                    {
                        "novel_id": novel_id,
                        "chapter_hash": ml["chapter_hash"],
                        "layout_json": _to_json_obj(ml["layout_json"]),
                        "layout_mode": ml.get("layout_mode", "hierarchy"),
                        "terrain_path": ml.get("terrain_path"),
                        "satisfaction_json": _to_json_obj(ml.get("satisfaction_json")),
                        "created_at": ml.get("created_at"),
                    }
                    for ml in map_layouts
                ],
            )

        # v5: Import layer layouts
        if layer_layouts:
            await conn.execute(
                jsonb_bind(
                    "INSERT INTO analyzer_layer_layouts "
                    "(novel_id, layer_id, chapter_hash, layout_json, layout_mode, terrain_path, created_at) "
                    "VALUES (:novel_id, :layer_id, :chapter_hash, :layout_json, :layout_mode, :terrain_path, :created_at)",
                    "layout_json",
                ),
                [
                    {
                        "novel_id": novel_id,
                        "layer_id": ll["layer_id"],
                        "chapter_hash": ll["chapter_hash"],
                        "layout_json": _to_json_obj(ll["layout_json"]),
                        "layout_mode": ll.get("layout_mode", "hierarchy"),
                        "terrain_path": ll.get("terrain_path"),
                        "created_at": ll.get("created_at"),
                    }
                    for ll in layer_layouts
                ],
            )

        # v5: Import conversations + messages
        conv_id_map: dict[str, str] = {}
        if conversations:
            for conv in conversations:
                new_conv_id = str(uuid.uuid4())
                conv_id_map[conv["id"]] = new_conv_id
                await conn.execute(
                    text(
                        "INSERT INTO analyzer_conversations "
                        "(id, novel_id, title, created_at, updated_at) "
                        "VALUES (:id, :novel_id, :title, :created_at, :updated_at)"
                    ),
                    {
                        "id": new_conv_id,
                        "novel_id": novel_id,
                        "title": conv.get("title"),
                        "created_at": conv.get("created_at"),
                        "updated_at": conv.get("updated_at"),
                    },
                )

        if messages and conv_id_map:
            await conn.execute(
                text(
                    "INSERT INTO analyzer_messages "
                    "(conversation_id, role, content, sources_json, created_at) "
                    "VALUES (:conversation_id, :role, :content, :sources_json, :created_at)"
                ),
                [
                    {
                        "conversation_id": conv_id_map[m["conversation_id"]],
                        "role": m["role"],
                        "content": m["content"],
                        "sources_json": _to_json_obj(m.get("sources_json")),
                        "created_at": m.get("created_at"),
                    }
                    for m in messages
                    if m.get("conversation_id") in conv_id_map
                ],
            )

        await conn.commit()

        return {
            "id": novel_id,
            "title": novel_meta["title"],
            "author": novel_meta.get("author"),
            "total_chapters": novel_meta.get("total_chapters", len(chapters)),
            "total_words": novel_meta.get("total_words", 0),
            "chapters_imported": len(chapters),
            "facts_imported": sum(1 for f in facts if f.get("chapter_num") is not None),
            "has_user_state": user_state is not None,
            "entity_dict_imported": len(entity_dict),
            "has_world_structures": world_struct is not None,
            "bookmarks_imported": len(bookmarks),
            "map_overrides_imported": len(map_overrides),
            "ws_overrides_imported": len(ws_overrides),
            "map_layouts_imported": len(map_layouts),
            "layer_layouts_imported": len(layer_layouts),
            "conversations_imported": len(conversations),
            "messages_imported": len(messages),
            "existing_overwritten": existing_row is not None and overwrite,
        }
    finally:
        await conn.close()


def preview_import(data: dict) -> dict:
    """Return a preview of what would be imported, without touching the DB."""
    version = data.get("format_version")
    if version not in SUPPORTED_FORMAT_VERSIONS:
        raise ValueError(f"Unsupported export format version: {version}")

    novel = data.get("novel", {})
    chapters = data.get("chapters", [])
    facts = data.get("chapter_facts", [])
    entity_dict = data.get("entity_dictionary", [])
    world_struct = data.get("world_structures")
    bookmarks = data.get("bookmarks", [])
    map_overrides = data.get("map_user_overrides", [])
    ws_overrides = data.get("world_structure_overrides", [])
    conversations = data.get("conversations", [])

    total_words = sum(ch.get("word_count", 0) for ch in chapters)
    analyzed_count = sum(1 for ch in chapters if ch.get("analysis_status") == "completed")
    data_size = len(json.dumps(data, ensure_ascii=False))

    return {
        "format_version": version,
        "title": novel.get("title", "Unknown"),
        "author": novel.get("author"),
        "total_chapters": len(chapters),
        "total_words": total_words,
        "analyzed_chapters": analyzed_count,
        "facts_count": len(facts),
        "has_user_state": data.get("user_state") is not None,
        "entity_dict_count": len(entity_dict),
        "has_world_structures": world_struct is not None,
        "bookmarks_count": len(bookmarks),
        "map_overrides_count": len(map_overrides),
        "ws_overrides_count": len(ws_overrides),
        "conversations_count": len(conversations),
        "data_size_bytes": data_size,
    }
