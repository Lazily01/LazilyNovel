"""故事 CRUD + 封面上传 + 角色设定（故事级）。"""
from __future__ import annotations

import re as _re

from fastapi import APIRouter, Depends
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
    normalize_novel_text as _normalize_novel_text,
    split_novel_chapters as _split_novel_chapters,
    text_to_html as _text_to_html,
)


async def _do_import_novel(
    db, user, text: str, title: str, genre: str, era: str, description: str,
    *, build_graph: bool = False,
):
    """小说导入核心逻辑（文本已解码）。"""

    # 拆章 + 提取元信息
    chapters_raw, metadata = _split_novel_chapters(text)
    if not chapters_raw:
        from app.exceptions import BadRequest
        raise BadRequest("无法识别章节，请检查文本格式")

    # 元信息自动填充：用户未填的字段，用从正文提取的值兜底
    extracted_title = metadata.get("title", "")
    extracted_desc = metadata.get("description", "")
    extracted_author = metadata.get("author", "")

    # 标题：用户填了优先用，否则用提取的书名
    if (not title or title == "导入的小说") and extracted_title:
        title = extracted_title[:120]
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

    # 创建默认卷
    volume = Volume(
        user_id=user.id,
        story_id=story.id,
        volume_number=1,
        title="第一卷",
    )
    db.add(volume)
    db.flush()

    # 创建 Chapters：优先用标题里解析出的章节号，序章=0
    # 解析失败的章节用顺序号兜底，保证不重复
    used_numbers: set[int] = set()
    next_seq = 1
    for ch in chapters_raw:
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
            "graph_building": False,
        }

    bg_genre = genre
    bg_era = era
    bg_description = description
    bg_story_id = story.id

    async def _build_graph_background():
        try:
            from app.services.novel_graph_service import ingest_chapters
            from app.utils.chapter_truncate import smart_truncate_graph

            # 规范化每章内容
            chapters_raw_norm = [
                {"index": i, "title": c["title"], "content": _normalize_novel_text(c["content"])}
                for i, c in enumerate(chapters_raw)
            ]
            graph_chapters = smart_truncate_graph(chapters_raw_norm)
            logger.info(
                "图谱后台构建 story_id=%s total=%d→%d",
                bg_story_id, len(chapters_raw), len(graph_chapters),
            )
            await ingest_chapters(
                bg_story_id, graph_chapters,
                genre=bg_genre, era=bg_era, description=bg_description,
            )
            logger.info("图谱后台构建完成 story_id=%s", bg_story_id)
        except Exception:
            logger.warning("图谱后台构建失败 story_id=%s", bg_story_id, exc_info=True)

    _asyncio.create_task(_build_graph_background())

    return {
        **story_service.serialize_story(story),
        "chapter_count": len(chapters_raw),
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
        plain = _re.sub(r"<[^>]+>", "\n", raw)
        plain = _re.sub(r"&[a-z]+;", lambda m: {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"'}.get(m.group(0), ""), plain)
        normalized = _normalize_novel_text(plain)
        new_html = _text_to_html(normalized)
        if new_html != raw:
            ch.novel_content = new_html
            reformatted += 1

    db.commit()
    return {"ok": True, "total": len(chapters), "reformatted": reformatted}


# ─── 文风约束 CRUD ─────────────────────────────────
import json as _json
from pydantic import BaseModel as _BM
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

