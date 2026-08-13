"""故事 CRUD + 封面上传 + 角色设定（故事级）。"""
from __future__ import annotations

import re as _re
import html as _html
import zipfile as _zipfile
from pathlib import Path as _Path

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel as _BM
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.core.storage import storage
from app.deps import get_current_user, get_db, get_owned_story
from app.models.chapter import Chapter
from app.models.story import Story, Volume
from app.models.user import User
from app.schemas.ai import CharacterProfilesFreeFormIn
from app.schemas.refs import Base64ImageIn
from app.schemas.story import StoryCreate, StoryUpdate
from app.services import story_service
from app.services.paths import (
    cover_relpath,
    from_db_image_path,
    story_dir,
)
from app.utils.helpers import dump_str_list
from app.utils.images import decode_base64_png, random_image_filename

logger = get_logger("routers.stories")

router = APIRouter(prefix="/api/stories", tags=["stories"], dependencies=[Depends(get_current_user)])


class ImportNovelIn(_BM):
    """小说文本导入请求。build_graph=true 时后台同步作品记忆（消耗 LLM token）。"""
    text: str
    title: str = "导入的小说"
    genre: str = ""
    era: str = ""
    description: str = ""
    build_graph: bool = False
    outline: str = ""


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
        )
    return await _do_import_ebook(
        db, user, data, suffix,
        title=title, genre=genre, era=era, description=description,
        fallback_title=_Path(file.filename or "").stem.strip(),
        build_graph=build_graph,
        outline=outline,
    )


@router.post("")
def create_story(
    body: StoryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    story = Story(
        user_id=user.id,
        title=body.title,
        description=body.description,
        length_type=body.length_type or "long",
        perspective=body.perspective or "third",
        audience=body.audience or "all",
        genre=body.genre or "",
        plots=dump_str_list(body.plots),
        moods=dump_str_list(body.moods),
        era=body.era or "",
    )
    db.add(story)
    db.flush()
    volume = Volume(
        user_id=user.id,
        story_id=story.id,
        volume_number=1,
        title="第一卷",
    )
    db.add(volume)
    db.flush()
    chapter = Chapter(
        user_id=user.id,
        story_id=story.id,
        volume_id=volume.id,
        chapter_number=1,
    )
    db.add(chapter)
    db.commit()
    db.refresh(story)
    return story_service.serialize_story(story)


@router.get("")
def list_stories(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(Story)
    if not user.is_admin:
        q = q.filter(Story.user_id == user.id)
    stories = q.order_by(Story.created_at.desc()).all()
    return [story_service.serialize_story(s) for s in stories]


@router.get("/{story_id}")
def get_story(story: Story = Depends(get_owned_story)):
    return story_service.serialize_story(story)


@router.put("/{story_id}")
def update_story(
    body: StoryUpdate,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    if body.title is not None:
        story.title = body.title
    if body.description is not None:
        story.description = body.description
    if body.length_type is not None:
        story.length_type = body.length_type
    if body.perspective is not None:
        story.perspective = body.perspective
    if body.audience is not None:
        story.audience = body.audience
    if body.genre is not None:
        story.genre = body.genre
    if body.plots is not None:
        story.plots = dump_str_list(body.plots)
    if body.moods is not None:
        story.moods = dump_str_list(body.moods)
    if body.era is not None:
        story.era = body.era
    db.commit()
    db.refresh(story)
    return story_service.serialize_story(story)


@router.delete("/{story_id}")
def delete_story(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    sid = story.id
    from app.models.manga import MangaImage

    # 1. 先收集需要清理的文件路径（删 DB 前，趁记录还在）
    chapter_ids_with_images = [
        cid for (cid,) in (
            db.query(MangaImage.chapter_id)
            .join(Chapter, Chapter.id == MangaImage.chapter_id)
            .filter(Chapter.story_id == sid)
            .distinct()
            .all()
        )
    ]
    cover_rel = from_db_image_path(story.cover_image) if story.cover_image else None

    # 2. 先删数据库（事务保证：要么全删，要么回滚，不会半删）
    try:
        db.delete(story)
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("删除作品失败 story_id=%s", sid, exc_info=True)
        from app.exceptions import StorageError
        raise StorageError("删除作品失败，请重试")

    # 3. DB 删成功后再清理文件（文件删失败不影响数据一致性，仅留孤儿文件）
    for cid in chapter_ids_with_images:
        try:
            storage.delete_tree(f"chapter_{cid}")
        except Exception:
            logger.debug("删除故事时清理章节文件失败", exc_info=True)
            pass
    if cover_rel:
        try:
            storage.delete(cover_rel)
        except Exception:
            logger.debug("删除故事时清理封面失败", exc_info=True)
            pass
    try:
        storage.delete_tree(story_dir(sid))
    except Exception:
        pass

    # 4. 验证：确认数据库中确实已无该作品
    remaining = db.query(Story).filter(Story.id == sid).first()
    return {
        "ok": remaining is None,
        "deleted_story_id": sid,
        "cleaned_chapter_files": len(chapter_ids_with_images),
    }


@router.post("/{story_id}/upload-cover")
async def upload_cover(
    payload: Base64ImageIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    img_bytes = decode_base64_png(payload.image)

    if story.cover_image:
        old = from_db_image_path(story.cover_image)
        if old:
            storage.delete(old)

    filename = random_image_filename(f"cover_{story.id}")
    rel = cover_relpath(filename)
    storage.write_bytes(rel, img_bytes)
    story.cover_image = f"manga_outputs/{rel}"
    db.commit()
    db.refresh(story)
    return {"cover_image": story.cover_image}


# ─── 故事级角色设定 ────────────────────────────────
@router.get("/{story_id}/characters")
def get_story_characters(story: Story = Depends(get_owned_story)):
    return {"characters": (story.character_profiles or "").strip()}


@router.put("/{story_id}/characters")
async def save_story_characters(
    payload: CharacterProfilesFreeFormIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    body = payload.model_dump(exclude_none=True)
    text = story_service.parse_character_profile(
        body, max_chars=settings.max_character_profile_chars
    )
    story.character_profiles = text
    db.commit()
    return {"ok": True}


# ─── 小说拆书：导入 txt 自动拆章 ──────────────────────
# 拆书核心算法（章节识别正则 / 中文数字解析 / 段落规范化 / 编码探测）
# 已抽出到 app/services/novel_split_service.py。这里仅保留 router 层的 HTTP 调度。
# 后续要改拆章规则，去那个文件改；测试在 backend/tests/test_split_novel.py。
import asyncio as _asyncio  # noqa: F401  (_do_import_novel 用 asyncio.create_task)

from app.services.novel_split_service import (
    _parse_chapter_number,
    dedupe_repeated_paragraphs as _dedupe_repeated_paragraphs,
    normalize_novel_text as _normalize_novel_text,
    split_novel_chapters as _split_novel_chapters,
    text_to_html as _text_to_html,
)


async def _do_import_novel(
    db, user, text: str, title: str, genre: str, era: str, description: str,
    *, fallback_title: str = "", build_graph: bool = False, outline: str = "",
):
    """小说导入核心逻辑（txt 文本版）：拆章 → 建库 → 可选后台同步记忆。"""
    chapters_raw, metadata = _split_novel_chapters(text)
    if not chapters_raw:
        from app.exceptions import BadRequest
        raise BadRequest("无法识别章节，请检查文本格式")
    return await _import_chapters(
        db, user, chapters_raw, metadata,
        title=title, genre=genre, era=era, description=description,
        fallback_title=fallback_title,
        build_graph=build_graph,
        outline=outline,
    )


async def _do_import_ebook(
    db, user, data: bytes, suffix: str,
    title: str, genre: str, era: str, description: str,
    *, fallback_title: str = "", build_graph: bool = False, outline: str = "",
):
    """小说导入核心逻辑（电子书版）：结构拆章（无正则）→ 建库 → 可选后台同步记忆。"""
    from app.exceptions import BadRequest
    from app.services.ebook_parser import parse_ebook

    try:
        parsed = parse_ebook(data, suffix)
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


async def _import_chapters(
    db, user, chapters_raw: list[dict], metadata: dict,
    *, title: str, genre: str, era: str, description: str,
    fallback_title: str = "", build_graph: bool = False, outline: str = "",
):
    """建库核心：章节列表 + 元信息 → Story/Volume/Chapters → 可选后台同步记忆。

    txt（正则拆章）与电子书（结构拆章）汇入同一条建库链路，下游无感知。
    """
    # 元信息自动填充：用户未填的字段，用从正文提取的值兜底
    extracted_title = metadata.get("title", "")
    extracted_desc = metadata.get("description", "")
    extracted_author = metadata.get("author", "")

    # 标题：用户填了优先用，否则用提取的书名
    if not title or title == "导入的小说":
        # 电子书内置元数据优先；没有元数据时用文件名兜底，避免作品落成“导入的小说”。
        title = (extracted_title or fallback_title or "导入的小说")[:120]
    # 简介：用户没填则用提取的，并把作者拼进去
    if not description:
        desc_parts = []
        if extracted_author:
            desc_parts.append(f"作者：{extracted_author}")
        if extracted_desc:
            desc_parts.append(extracted_desc)
        description = "\n".join(desc_parts)[:2000]

    # 创建 Story
    story = Story(
        user_id=user.id,
        title=title,
        description=description,
        length_type="long",
        genre=genre,
        era=era,
    )
    db.add(story)
    db.flush()

    # 导入时直接写入大纲（每行一个节点）
    if outline and outline.strip():
        from app.services.outline_service import serialize_outline
        outline_nodes = [
            {"id": f"n{i}", "text": line.strip(), "order": i, "parentId": None}
            for i, line in enumerate(outline.strip().splitlines())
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
            title=ch["title"],
            novel_content=_text_to_html(ch["content"]),
            content_source="import",
        )
        db.add(chapter)

    db.commit()
    db.refresh(story)

    # 后台触发图谱构建（可选，会消耗 LLM token）
    if not build_graph:
        return {
            **story_service.serialize_story(story),
            "chapter_count": len(chapters_raw),
            "volume_count": len(volume_groups),
            "graph_building": False,
        }

    bg_genre = genre
    bg_era = era
    bg_description = description
    bg_story_id = story.id

    async def _build_graph_background():
        from app.services.novel_graph_service import ingest_chapters
        from app.services.task_manager import TaskManager, TaskStatus

        # 走 TaskManager 防双跑（H18）：导入触发的后台构建也注册任务，
        # 这样用户导入后立即点「全量构建」时，手动构建能感知到它、不会双跑。
        tm = TaskManager()
        task_id = tm.create_task_if_not_running("build_graph", bg_story_id)
        if task_id is None:
            logger.info("导入图谱构建跳过：已有进行中任务 story_id=%s", bg_story_id)
            return
        try:
            # 规范化每章内容
            chapters_raw_norm = [
                {"index": i, "title": c["title"], "content": _normalize_novel_text(c["content"])}
                for i, c in enumerate(chapters_raw)
            ]
            from app.utils.chapter_truncate import prepare_graph_chapters

            graph_chapters = prepare_graph_chapters(chapters_raw_norm)
            logger.info(
                "图谱后台构建 story_id=%s chapters=%d chars=%d",
                bg_story_id,
                len(graph_chapters),
                sum(len(ch["content"]) for ch in graph_chapters),
            )
            def on_progress(progress: int, message: str) -> None:
                tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=progress, message=message)

            result = await ingest_chapters(
                bg_story_id, graph_chapters,
                genre=bg_genre, era=bg_era, description=bg_description,
                progress_callback=on_progress,
            )
            task_result = {
                "story_id": bg_story_id,
                "chapters_ingested": result.get("chapters_ingested", 0),
                "chunks_ingested": result.get("chunks_ingested", 0),
                "total_entities": result.get("total_entities", 0),
                "total_edges": result.get("total_edges", 0),
                "failed_chunks": result.get("failed_chunks", 0),
                "failed_details": result.get("failed_details", []),
                "cancelled": result.get("cancelled", False),
            }
            if task_result["cancelled"]:
                tm.complete_task(task_id, task_result)
                logger.info("图谱后台构建已中断 story_id=%s", bg_story_id)
                return
            if (
                task_result["chapters_ingested"] == 0
                and task_result["failed_chunks"] > 0
            ):
                tm.fail_task(
                    task_id,
                    f"图谱构建失败：全部 {task_result['failed_chunks']} 段灌入均失败，请检查 LLM 端点配置或提取模式",
                )
                return
            tm.complete_task(task_id, task_result)
            logger.info("图谱后台构建完成 story_id=%s", bg_story_id)
        except Exception as e:
            tm.fail_task(task_id, str(e))
            logger.warning("图谱后台构建失败 story_id=%s", bg_story_id, exc_info=True)

    _asyncio.create_task(_build_graph_background())

    return {
        **story_service.serialize_story(story),
        "chapter_count": len(chapters_raw),
        "volume_count": len(volume_groups),
        "graph_building": True,
    }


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


# ─── 文风约束 CRUD ─────────────────────────────────
import json as _json
from app.deps import get_text_config
from app.services.text_model import TextModelConfig
from app.services.style_service import extract_style_constraint


class StyleConstraintIn(_BM):
    text: str = ""  # 可选：传入文本则提取，否则直接存 constraint
    constraint: dict | None = None


@router.get("/{story_id}/style-constraint")
def get_style_constraint(story: Story = Depends(get_owned_story)):
    if not story.style_constraint:
        return {"constraint": None}
    try:
        return {"constraint": _json.loads(story.style_constraint)}
    except Exception:
        return {"constraint": None}


@router.put("/{story_id}/style-constraint")
async def set_style_constraint(
    body: StyleConstraintIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if body.constraint:
        constraint = body.constraint
    elif body.text:
        constraint = await extract_style_constraint(body.text, cfg)
    else:
        return {"ok": False, "error": "请提供 text 或 constraint"}
    story.style_constraint = _json.dumps(constraint, ensure_ascii=False)
    db.commit()
    return {"ok": True, "constraint": constraint}


@router.delete("/{story_id}/style-constraint")
def delete_style_constraint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    story.style_constraint = None
    db.commit()
    return {"ok": True}


class StyleExtractIn(_BM):
    text: str


@router.post("/extract-style")
async def extract_style(
    body: StyleExtractIn,
    cfg: TextModelConfig = Depends(get_text_config),
):
    """纯文风提取，不写库（H13：拆书工具原来借 PUT style-constraint 做提取载体，
    会把提取结果持久化到被借作品的 style_constraint，污染该作品）。"""
    if not body.text.strip():
        return {"ok": False, "error": "请提供文本"}
    constraint = await extract_style_constraint(body.text, cfg)
    return {"ok": True, "constraint": constraint}
