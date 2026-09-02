"""小说管理端点：书架列表、元数据、简介。

方向 A 后 analyzer 不再承担正文导入——正文唯一来源是主应用 Postgres
（main_app_bridge）。EPUB 上传/章节切分等 reader 壳已删除。
"""

from fastapi import APIRouter, HTTPException

from src.db import novel_store

router = APIRouter(prefix="/novels", tags=["novels"])


@router.get("")
async def list_novels():
    """Return list of all imported novels with progress info."""
    rows = await novel_store.list_novels()
    return {"novels": rows}


@router.get("/{novel_id}")
async def get_novel(novel_id: str):
    """Return a single novel by ID."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    return novel


@router.get("/{novel_id}/outline")
async def get_outline(novel_id: str):
    """返回剧情大纲树（从事实层生成，缓存于 analyzer_app_settings）。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    from src.db.database import get_connection
    from sqlalchemy import text

    conn = await get_connection()
    try:
        row = await conn.execute(
            text("SELECT value FROM analyzer_app_settings WHERE key = :k"),
            {"k": f"outline_{novel_id}"},
        )
        result = row.fetchone()
    finally:
        await conn.close()
    if not result:
        return {"outline": [], "generated": False}
    import json as _json
    try:
        outline = _json.loads(result[0])
    except Exception:
        outline = []
    return {"outline": outline, "generated": True}


@router.post("/{novel_id}/outline-extract")
async def extract_outline(novel_id: str):
    """从已分析事实层提取剧情大纲树（拆书），并保存。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    # 用章号版加载（JOIN analyzer_chapters），否则 range 会写成事实表主键
    from src.services.entity_aggregator import _load_chapter_facts
    from src.extraction.outline_extractor import generate_outline_from_facts

    chapter_facts = await _load_chapter_facts(novel_id)
    if not chapter_facts:
        raise HTTPException(status_code=400, detail="尚未分析，无法提取大纲。请先同步记忆。")
    facts = [f.model_dump() for f in chapter_facts]

    outline = await generate_outline_from_facts(facts)
    if not outline:
        raise HTTPException(status_code=500, detail="大纲生成失败")

    # 存 KV（key=outline_l2_{novel_id}，四层大纲体系统一存储）
    import json as _json
    from src.db.database import get_connection
    from sqlalchemy import text

    conn = await get_connection()
    try:
        await conn.execute(
            text(
                "INSERT INTO analyzer_app_settings (key, value) VALUES (:k, :v) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
            ),
            {"k": f"outline_l2_{novel_id}", "v": _json.dumps(outline, ensure_ascii=False)},
        )
        await conn.commit()
    finally:
        await conn.close()
    return {"outline": outline}


@router.post("/{novel_id}/style-extract")
async def extract_style(novel_id: str):
    """分析本书文风画像（采样前中后章节，复用主应用文风提取服务）。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    from app.services.style_service import extract_style_constraint
    from app.services.text_model import build_text_config
    from src.db import main_app_bridge

    # 采样：前中后各取一段正文（每段≤4000字）
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        raise HTTPException(status_code=400, detail="该作品无正文可分析")
    chapters = await main_app_bridge.fetch_chapters(story_id)
    if not chapters:
        raise HTTPException(status_code=400, detail="该作品无正文可分析")

    total = len(chapters)
    sample_idx = sorted(set([0, total // 2, total - 1]))
    # 去 Tiptap HTML 标签，纯文本送文风分析
    import re as _re
    texts: list[str] = []
    for i in sample_idx:
        if 0 <= i < total:
            content = chapters[i].get("novel_content") or ""
            if content:
                plain = _re.sub(r"<[^>]+>", "", content).strip()
                if plain:
                    texts.append(plain[:4000])
    if not texts:
        raise HTTPException(status_code=400, detail="无正文可分析")

    # 文本模型配置统一从主应用激活端点构建（analyzer 无独立 LLM 配置域）
    ep = await main_app_bridge.fetch_active_text_endpoint()
    if not ep:
        raise HTTPException(status_code=400, detail="未配置激活的文本模型端点")
    cfg = build_text_config(
        api_key=ep["api_key"],
        base_url=ep["base_url"],
        model=ep["model"],
        protocol=ep.get("protocol") or "openai",
    )
    style = await extract_style_constraint("\n\n".join(texts), cfg)
    return {"style": style}


@router.get("/{novel_id}/synopsis")
async def get_synopsis(novel_id: str):
    """Get the novel's synopsis."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    return {"synopsis": novel.get("synopsis")}


@router.put("/{novel_id}/synopsis")
async def update_synopsis(novel_id: str, body: dict):
    """Update or set the novel's synopsis (user edit or LLM generation)."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    synopsis = body.get("synopsis", "").strip() or None
    from sqlalchemy import text

    from src.db.database import get_connection

    conn = await get_connection()
    try:
        await conn.execute(
            text(
                "UPDATE analyzer_novels SET synopsis = :synopsis, "
                "updated_at = NOW() WHERE id = :id"
            ),
            {"synopsis": synopsis, "id": novel_id},
        )
        await conn.commit()
    finally:
        await conn.close()
    return {"synopsis": synopsis}


@router.post("/{novel_id}/synopsis/generate")
async def generate_synopsis(novel_id: str):
    """Trigger LLM synopsis generation for a novel."""
    import logging

    logger = logging.getLogger(__name__)

    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    from sqlalchemy import text

    from src.db.database import get_connection
    from src.extraction.synopsis_generator import SynopsisGenerator

    conn = await get_connection()
    try:
        # Gather high-importance events
        cur = await conn.execute(
            text(
                """SELECT cf.fact_json FROM analyzer_chapter_facts cf
                   WHERE cf.novel_id = :novel_id ORDER BY cf.chapter_id"""
            ),
            {"novel_id": novel_id},
        )
        rows = await cur.fetchall()

        events = []
        characters = set()
        locations = set()
        for row in rows:
            try:
                fact = row[0]
            except Exception:
                continue
            for evt in fact.get("events", []):
                if evt.get("importance") in ("high", "medium"):
                    events.append(evt.get("summary", ""))
            for ch in fact.get("characters", []):
                name = ch.get("name", "")
                if name:
                    characters.add(name)
            for loc in fact.get("locations", []):
                name = loc.get("name", "")
                if name:
                    locations.add(name)

        logger.info(
            "Synopsis generate: %d facts, %d events, %d characters, %d locations",
            len(rows), len(events), len(characters), len(locations),
        )

        if not events and not characters:
            raise HTTPException(status_code=400, detail="没有可用的分析数据，请先完成章节分析")

        generator = SynopsisGenerator()
        synopsis = await generator.generate(
            title=novel["title"],
            author=novel.get("author"),
            high_importance_events=events,
            main_characters=sorted(characters)[:20],
            main_locations=sorted(locations)[:15],
        )

        if synopsis:
            await conn.execute(
                text(
                    "UPDATE analyzer_novels SET synopsis = :synopsis, "
                    "updated_at = NOW() WHERE id = :id"
                ),
                {"synopsis": synopsis, "id": novel_id},
            )
            await conn.commit()
        else:
            raise HTTPException(status_code=502, detail="LLM 生成失败，请检查模型配置")

        return {"synopsis": synopsis}
    finally:
        await conn.close()


@router.get("/{novel_id}/stats")
async def get_novel_stats(novel_id: str):
    """Return aggregated analysis statistics for a novel (for overview card)."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    from sqlalchemy import text

    from src.db.database import get_connection
    from src.services import entity_aggregator

    conn = await get_connection()
    try:
        # Chapter stats
        cur = await conn.execute(
            text(
                """SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN analysis_status = 'completed' THEN 1 ELSE 0 END) AS analyzed,
                    SUM(CASE WHEN is_excluded THEN 1 ELSE 0 END) AS excluded
                FROM analyzer_chapters WHERE novel_id = :novel_id"""
            ),
            {"novel_id": novel_id},
        )
        ch_row = cur.fetchone()

        # Entity counts from chapter_facts aggregation (not entity_dictionary)
        entities = await entity_aggregator.get_all_entities(novel_id)
        counts = {"person": 0, "location": 0, "item": 0, "org": 0, "concept": 0}
        for e in entities:
            if e.type in counts:
                counts[e.type] += 1

        # LLM model and extraction time
        cur = await conn.execute(
            text(
                """SELECT
                    STRING_AGG(DISTINCT cf.llm_model, ',') AS llm_models,
                    SUM(cf.extraction_ms) AS total_extraction_ms
                FROM analyzer_chapter_facts cf WHERE cf.novel_id = :novel_id"""
            ),
            {"novel_id": novel_id},
        )
        fact_row = cur.fetchone()

        return {
            "novel_id": novel_id,
            "chapters": {
                "total": ch_row[0] if ch_row else 0,
                "analyzed": ch_row[1] if ch_row else 0,
                "excluded": ch_row[2] if ch_row else 0,
            },
            "entities": {
                **counts,
                "total": sum(counts.values()),
            },
            "llm_models": (fact_row[0] or "").split(",") if fact_row and fact_row[0] else [],
            "total_extraction_ms": fact_row[1] if fact_row else 0,
            "synopsis": novel.get("synopsis"),
        }
    finally:
        await conn.close()


@router.delete("/{novel_id}")
async def delete_novel(novel_id: str):
    """Delete a novel and all associated data."""
    deleted = await novel_store.delete_novel(novel_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="小说不存在")
    return {"ok": True}
