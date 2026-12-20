"""拆书导入（txt/epub → 章节自动拆分）+ 全书重排版。

从 app/routers/stories.py（1068 行）按业务域拆分（拆上帝模块）。
对外 API 契约与路由声明顺序保持不变；router 实例在 _router.py。
"""

import asyncio as _asyncio
import json as _json
import re as _re
import html as _html
import zipfile as _zipfile
from pathlib import Path as _Path

from fastapi import Depends, File, Form, UploadFile
from pydantic import BaseModel as _BM
from sqlalchemy.orm import Session

from app.core.background import spawn
from app.core.config import settings
from app.deps import get_current_user, get_db, get_owned_story
from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
from shared.models.user import User
from app.services import blueprint_service, story_service

from app.routers.stories._router import logger, router  # noqa: F401  (router 供装饰器使用)



class ImportNovelIn(_BM):
    """小说文本导入请求。build_graph=true 时后台同步作品记忆（消耗 LLM token）。"""
    text: str
    title: str = "导入的小说"
    genre: str = ""
    era: str = ""
    description: str = ""
    build_graph: bool = False
    outline: str = ""
    bible: dict = {}  # 故事圣经（AI 整理的设定材料产物），存入 story_bible


@router.post("/import-novel")
async def import_novel_endpoint(
    body: ImportNovelIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """粘贴小说全文导入：拆章 → 建卷 → 可选后台同步作品记忆。

    路由注册在 /{story_id} 之前：静态路径优先于参数路径（FastAPI 按注册顺序匹配）。
    """
    from app.exceptions import BadRequest, PayloadTooLarge

    text = body.text.strip()
    if not text:
        raise BadRequest("小说文本为空")
    if len(text) > settings.max_imported_novel_chars:
        raise PayloadTooLarge(
            f"文本过长：{len(text)} 字，上限 {settings.max_imported_novel_chars} 字"
        )
    return await _do_import_novel(
        db, user,
        text=text,
        title=body.title,
        genre=body.genre,
        era=body.era,
        description=body.description,
        build_graph=body.build_graph,
        outline=body.outline,
        bible=body.bible or None,
    )


@router.post("/import-novel-file")
async def import_novel_file_endpoint(
    file: UploadFile = File(...),
    title: str = Form("导入的小说"),
    genre: str = Form(""),
    era: str = Form(""),
    description: str = Form(""),
    build_graph: bool = Form(False),
    outline: str = Form(""),
    bible: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """上传电子书导入：txt 走正则拆章，epub/mobi/azw3 走结构拆章（无正则）。"""
    from app.exceptions import BadRequest, PayloadTooLarge

    suffix = _Path(file.filename or "").suffix.lower()
    if suffix not in {".txt", ".text", ".epub", ".mobi", ".azw3"}:
        raise BadRequest(f"不支持的文件格式：{suffix or '未知'}，支持 txt / epub / mobi / azw3")

    data = await file.read()
    if not data:
        raise BadRequest("文件内容为空")
    if len(data) > settings.max_import_file_bytes:
        raise PayloadTooLarge(
            f"文件过大：{len(data) / (1024 * 1024):.1f}MB，上限 {settings.max_import_file_bytes // (1024 * 1024)}MB"
        )

    if suffix in {".txt", ".text"}:
        from app.services.novel_split_service import decode_text
        return await _do_import_novel(
            db, user,
            text=decode_text(data),
            title=title, genre=genre, era=era, description=description,
            fallback_title=_Path(file.filename or "").stem.strip(),
            build_graph=build_graph,
            outline=outline,
            bible=_parse_bible_form(bible),
        )
    return await _do_import_ebook(
        db, user, data, suffix,
        title=title, genre=genre, era=era, description=description,
        fallback_title=_Path(file.filename or "").stem.strip(),
        build_graph=build_graph,
        outline=outline,
        bible=_parse_bible_form(bible),
    )


# ─── 小说拆书：导入 txt 自动拆章 ──────────────────────
# 拆书核心算法（章节识别正则 / 中文数字解析 / 段落规范化 / 编码探测）
# 已抽出到 app/services/novel_split_service.py。这里仅保留 router 层的 HTTP 调度。
# 后续要改拆章规则，去那个文件改；测试在 backend/tests/test_split_novel.py。

from app.services.novel_split_service import (
    _parse_chapter_number,
    dedupe_repeated_paragraphs as _dedupe_repeated_paragraphs,
    normalize_novel_text as _normalize_novel_text,
    split_novel_chapters as _split_novel_chapters,
    text_to_html as _text_to_html,
)


def _parse_bible_form(raw: str) -> dict | None:
    """file 端点 bible 字段是 JSON 字符串 → dict。"""
    if not raw or not raw.strip():
        return None
    try:
        data = _json.loads(raw)
    except Exception:
        return None
    return data if isinstance(data, dict) and data else None


async def _do_import_novel(
    db, user, text: str, title: str, genre: str, era: str, description: str,
    *, fallback_title: str = "", build_graph: bool = False, outline: str = "",
    bible: dict | None = None,
):
    """小说导入核心逻辑（txt 文本版）：拆章 → 建库 → 可选后台同步记忆。"""
    # 拆章是纯 CPU 密集（680万字逐行正则），放线程池避免阻塞事件循环。
    chapters_raw, metadata = await _asyncio.to_thread(_split_novel_chapters, text)
    if not chapters_raw:
        from app.exceptions import BadRequest
        raise BadRequest("无法识别章节，请检查文本格式")
    return await _import_chapters(
        db, user, chapters_raw, metadata,
        title=title, genre=genre, era=era, description=description,
        fallback_title=fallback_title,
        build_graph=build_graph,
        outline=outline,
        bible=bible,
    )


async def _do_import_ebook(
    db, user, data: bytes, suffix: str,
    title: str, genre: str, era: str, description: str,
    *, fallback_title: str = "", build_graph: bool = False, outline: str = "",
    bible: dict | None = None,
):
    """小说导入核心逻辑（电子书版）：结构拆章（无正则）→ 建库 → 可选后台同步记忆。"""
    from app.exceptions import BadRequest
    from app.services.ebook_parser import parse_ebook

    try:
        # 解 epub/mobi = 解压 + 正则清洗 + 结构拆章，全程同步重活，放线程池
        parsed = await _asyncio.to_thread(parse_ebook, data, suffix)
    except (ValueError, _zipfile.BadZipFile) as exc:
        raise BadRequest(f"无法解析电子书：{exc}") from exc
    except Exception as exc:
        # epub 结构损坏（EpubException 等）或 mobi 解包失败 → 友好报错而非 500
        logger.warning("电子书解析失败 suffix=%s: %s", suffix, exc)
        raise BadRequest("电子书文件损坏或格式不支持") from exc

    if not parsed.chapters:
        raise BadRequest("无法从电子书中提取章节，请检查文件是否损坏")
    return await _import_chapters(
        db, user, parsed.chapters, parsed.meta,
        title=title, genre=genre, era=era, description=description,
        fallback_title=fallback_title,
        build_graph=build_graph,
        outline=outline,
        bible=bible,
    )


def _group_chapters_by_volume(chapters_raw: list[dict]) -> list[tuple[str, list[dict]]]:
    """按解析结果中的卷名分组，同时保持卷和章节的首次出现顺序。

    TXT 拆章没有卷信息，统一归入兼容用的“第一卷”。EPUB 若同时存在无卷名章节，
    也单独放进“第一卷”，避免丢失章节或把它们错误地塞进相邻的显式卷。
    """
    grouped: dict[str, list[dict]] = {}
    for chapter in chapters_raw:
        raw_title = chapter.get("volume_title")
        volume_title = raw_title.strip()[:255] if isinstance(raw_title, str) else ""
        # 无卷信息的章节使用真实的默认卷名；若 EPUB 也显式命名为“第一卷”，
        # 两者自然合并，避免创建两个同名卷并把章节挂错对象。
        key = volume_title or "第一卷"
        grouped.setdefault(key, []).append(chapter)

    return list(grouped.items())


def _clean_import_title(raw: str) -> str:
    """导入建章时清洗标题：纯章号（「第三章」「第12章」「Chapter 3」「序章」）存空。

    章号已由 chapter_number 承载，编辑器和目录都会展示「第 N 章」，标题里再存一份
    只会显示成「第 3 章 第三章」。带正题的（「第三章 油条西施」）保持原样。
    """
    t = (raw or "").strip()
    if not t:
        return ""
    if t in ("序章", "楔子", "引子", "前言"):
        return ""
    if _parse_chapter_number(t) is not None:
        stripped = _re.sub(r"^第[\s　]*[零〇一二三四五六七八九十百千万两\d]+[\s　]*[章节回][\s　]*", "", t)
        stripped = _re.sub(r"^(?:Chapter|CHAPTER)\s+\d+[\s　]*", "", stripped).strip()
        if not stripped:
            return ""
    return t[:255]


async def _import_chapters(
    db, user, chapters_raw: list[dict], metadata: dict,
    *, title: str, genre: str, era: str, description: str,
    fallback_title: str = "", build_graph: bool = False, outline: str = "",
    bible: dict | None = None,
):
    """建库核心：章节列表 + 元信息 → Story/Volume/Chapters → 可选后台同步记忆。

    txt（正则拆章）与电子书（结构拆章）汇入同一条建库链路，下游无感知。
    建库本身是纯同步重活（几百上千次 INSERT + 逐章 HTML 转义 + 蓝图骨架），
    放线程池跑；这里只留元信息兜底与后台任务触发。
    """
    # 元信息自动填充：用户未填的字段，用从正文提取的值兜底
    extracted_title = metadata.get("title", "")
    extracted_desc = metadata.get("description", "")
    extracted_author = metadata.get("author", "")

    # 标题：用户填了优先用，否则用提取的书名
    if not title or title == "导入的小说":
        # 电子书内置元数据优先；没有元数据时用文件名兜底；再没有就用
        # 带日期的占位名（可区分多本，避免全部落成"导入的小说"）。
        from datetime import datetime
        _placeholder = f"未命名小说 {datetime.now().strftime('%m-%d %H:%M')}"
        title = (extracted_title or fallback_title or _placeholder)[:120]
    # 简介：用户没填则用提取的，并把作者拼进去
    if not description:
        desc_parts = []
        if extracted_author:
            desc_parts.append(f"作者：{extracted_author}")
        if extracted_desc:
            desc_parts.append(extracted_desc)
        description = "\n".join(desc_parts)[:2000]

    # 创建 Story（长短篇按拆章结果自动判定：软阈值，结构建议）
    payload, graph_story_id = await _asyncio.to_thread(
        _build_story_tree,
        db, user, chapters_raw, title, description, genre, era, outline, bible,
    )

    if not build_graph:
        return {**payload, "graph_building": False}

    async def _build_graph_background():
        from app.services import memory_facts

        task_id, err = await memory_facts.start_fact_extraction(graph_story_id, force=False)
        if task_id:
            logger.info("导入后事实抽取已启动 story_id=%s task_id=%s", graph_story_id, task_id)
        else:
            logger.info("导入后事实抽取跳过 story_id=%s: %s", graph_story_id, err)

    spawn(_build_graph_background())
    return {**payload, "graph_building": True}


def _build_story_tree(
    db, user, chapters_raw: list[dict], title: str, description: str,
    genre: str, era: str, outline: str, bible: dict | None,
) -> tuple[dict, int]:
    """同步建库：Story / 圣经 / 大纲 / Volume / Chapter 全量落库 + 蓝图骨架。

    返回 (序列化后的故事 + 章节/卷计数, story_id)。只在 to_thread 里调用。
    """
    _total_chars = sum(len(str(ch.get("content") or "")) for ch in chapters_raw)
    _detected_lt = story_service.detect_length_type(_total_chars, len(chapters_raw))
    story = Story(
        user_id=user.id,
        title=title,
        description=description,
        length_type=_detected_lt,
        genre=genre,
        era=era,
    )
    db.add(story)
    db.flush()

    # 每章目标字数：按拆章结果测算中位数写入故事圣经（续写统一从这里读）
    from app.services import story_service as _ss

    lengths = [len(str(ch.get("content") or "")) for ch in chapters_raw]
    target = _ss.estimate_chapter_word_target(lengths)
    if target:
        _ss.set_bible_word_count(db, story.id, target)

    # 设定材料（AI 整理的圣经产物）：完整落库。在字数测算之后写，
    # save_story_bible 会保留已有 word_count 不被覆盖。
    if bible:
        _ss.save_story_bible(db, story.id, bible)

    # 导入时写入大纲：优先结构化 JSON（AI 解析产物），否则按行兜底。
    if outline and outline.strip():
        import json as _json_parse

        from app.services.outline_service import serialize_outline, volumes_to_nodes

        outline_nodes = None
        stripped = outline.strip()
        if stripped.startswith("["):
            try:
                data = _json_parse.loads(stripped)
                if (
                    isinstance(data, list)
                    and data
                    and isinstance(data[0], dict)
                    and ("volume" in data[0] or "chapters" in data[0])
                ):
                    outline_nodes = volumes_to_nodes(data)
            except Exception:
                outline_nodes = None
        if outline_nodes is None:
            outline_nodes = [
                {"id": f"n{i}", "text": line.strip(), "order": i, "parentId": None}
                for i, line in enumerate(stripped.splitlines())
                if line.strip()
            ]
        if outline_nodes:
            story.plots = serialize_outline(outline_nodes)

    # 按 EPUB 解析出的父级标题建卷；TXT 没有卷信息时仍只有一个“第一卷”。
    volume_groups = _group_chapters_by_volume(chapters_raw)
    volumes: dict[str, Volume] = {}
    for volume_number, (volume_title, _) in enumerate(volume_groups, start=1):
        volume = Volume(
            user_id=user.id,
            story_id=story.id,
            volume_number=volume_number,
            title=volume_title,
        )
        db.add(volume)
        volumes[volume_title] = volume
    db.flush()

    # 创建 Chapters：优先用标题里解析出的章节号，序章=0
    # 解析失败的章节用顺序号兜底，保证不重复
    used_numbers: set[int] = set()
    next_seq = 1
    chapter_meta: list[dict] = []
    for ch in chapters_raw:
        raw_volume_title = ch.get("volume_title")
        volume_title = raw_volume_title.strip()[:255] if isinstance(raw_volume_title, str) else ""
        volume = volumes.get(volume_title or "第一卷")
        # 防御性兜底：分组和查找使用同一逻辑，理论上不会走到这里。
        if volume is None:
            volume = volumes[volume_groups[0][0]]
        parsed = _parse_chapter_number(ch["title"])
        if parsed is not None and parsed not in used_numbers:
            num = parsed
        else:
            # 兜底：找一个未被占用的顺序号
            while next_seq in used_numbers:
                next_seq += 1
            num = next_seq
        used_numbers.add(num)
        chapter = Chapter(
            user_id=user.id,
            story_id=story.id,
            volume_id=volume.id,
            chapter_number=num,
            title=_clean_import_title(ch["title"]),
            novel_content=_text_to_html(ch["content"]),
            content_source="import",
        )
        db.add(chapter)
        chapter_meta.append({
            "number": num,
            "name": ch["title"],
            "summary": "",
            "content": ch["content"],
            "volume_title": volume_title,
        })

    # 创作蓝图骨架：零 LLM 确定性同步（圣经+大纲卷章+章节字数 → 蓝图）
    from app.services.blueprint_service import blueprint_from_materials

    _bp_volumes = []
    for _vt, _vch in volume_groups:
        _bp_volumes.append({
            "volume": _vt,
            "chapters": [
                m for m in chapter_meta
                if m["volume_title"] == _vt or (_vt == "第一卷" and not m["volume_title"])
            ],
        })
    # 卷分组与章节对不上时兜底：全部章节归入第一卷，避免丢章
    if sum(len(v["chapters"]) for v in _bp_volumes) != len(chapter_meta):
        _bp_volumes = [{"volume": "第一卷", "chapters": chapter_meta}]
    _bp_target = story_service.get_bible_word_count(db, story.id)
    _bp = blueprint_from_materials(
        bible,
        _bp_volumes,
        [len(str(m["content"] or "")) for m in chapter_meta],
        length_type=story.length_type or "long",
        target_words=_bp_target,
        genre=story.genre or "",
    )
    blueprint_service.save_story_blueprint(db, story.id, _bp)

    db.commit()
    db.refresh(story)

    payload = {
        **story_service.serialize_story(story),
        "chapter_count": len(chapters_raw),
        "volume_count": len(volume_groups),
    }
    return payload, story.id


@router.post("/{story_id}/reformat")
def reformat_story_chapters(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """对已导入的小说重新排版：把"一坨"内容按对话/句末边界重新分段。

    用于修复旧导入数据（无分段的整章内容）。不消耗 LLM token，纯规则处理。
    """
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )

    reformatted = 0
    for ch in chapters:
        raw = ch.novel_content or ""
        if not raw.strip():
            continue
        # 去掉已有 HTML 标签，回到纯文本
        # 先按块级结束标签恢复段落边界；若只替换成单换行，旧版重复段落会被
        # normalize_novel_text 拼成一坨，无法再做相邻段落去重。
        plain = _re.sub(
            r"</(?:p|div|h[1-6]|li|blockquote|section|article)\s*>",
            "\n\n",
            raw,
            flags=_re.IGNORECASE,
        )
        plain = _re.sub(r"<br\s*/?>", "\n", plain, flags=_re.IGNORECASE)
        plain = _re.sub(r"<[^>]+>", "", plain)
        plain = _html.unescape(plain)
        plain = _dedupe_repeated_paragraphs(plain)
        normalized = _normalize_novel_text(plain)
        new_html = _text_to_html(normalized)
        if new_html != raw:
            ch.novel_content = new_html
            reformatted += 1

    db.commit()
    return {"ok": True, "total": len(chapters), "reformatted": reformatted}
