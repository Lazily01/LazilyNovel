"""故事 CRUD + 封面上传 + 角色设定（故事级）。"""
from __future__ import annotations

import asyncio as _asyncio
import json as _json
import re as _re
import html as _html
import zipfile as _zipfile
from pathlib import Path as _Path

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel as _BM
from sqlalchemy import text as _sa_text
from sqlalchemy.orm import Session, selectinload

from app.core.background import spawn
from app.core.config import settings
from app.core.logging import get_logger
from app.core.storage import storage
from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.models.chapter import Chapter
from app.models.story import Story, Volume
from app.models.user import User
from app.schemas.ai import CharacterProfilesFreeFormIn
from app.schemas.refs import Base64ImageIn
from app.schemas.story import StoryCreate, StoryUpdate, ChapterWordCountIn, ChapterStoryIn, ChapterStorySaveIn
from app.services import blueprint_service, story_service
from app.services.paths import (
    cover_relpath,
    from_db_image_path,
    story_dir,
)
from app.services.style_service import extract_style_constraint
from app.services.text_model import TextModelConfig
from app.utils.helpers import dump_str_list
from app.utils.images import decode_base64_png, random_image_filename

logger = get_logger("routers.stories")

router = APIRouter(prefix="/api/stories", tags=["stories"], dependencies=[Depends(get_current_user)])


class StyleExtractIn(_BM):
    text: str


# 静态路径必须声明在 /{story_id} 参数路由之前（FastAPI 按声明顺序匹配，
# 否则 POST /api/stories/extract-style 会撞上 /{story_id} 返回 405）。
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
    # 书架快路径：绝不 selectinload chapters（每本书全部章节含 novel_content 全文），
    # 统计走一次 GROUP BY 聚合（get_shelf_stats），只 eager load asset_groups
    # 供 has_ref_image / has_character_profiles 计算。
    q = db.query(Story).options(selectinload(Story.asset_groups))
    if not user.is_admin:
        q = q.filter(Story.user_id == user.id)
    stories = q.order_by(Story.created_at.desc()).all()
    stats_map = story_service.get_shelf_stats(db, [s.id for s in stories])
    return [
        story_service.serialize_story(s, stats=stats_map.get(s.id)) for s in stories
    ]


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


@router.get("/{story_id}/chapter-word-count")
def get_chapter_word_count(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """每章目标字数：单一事实源在故事圣经 word_count（无则 None，写章用默认 1500-3000）。"""
    return {"word_count": story_service.get_bible_word_count(db, story.id)}


# ─── 创作蓝图（作品级写作操作系统） ─────────────────────────
class BlueprintIn(_BM):
    blueprint: dict


@router.get("/{story_id}/blueprint")
def get_blueprint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """读最新创作蓝图；无则返回空骨架。附带 total_words（面板超限检测用）。"""
    blueprint = blueprint_service.get_story_blueprint(db, story.id)
    if blueprint is None:
        blueprint = blueprint_service.empty_blueprint(story.length_type or "long")
    total_words = story_service.story_total_chars(story.chapters)
    return {
        "blueprint": blueprint,
        "total_words": total_words,
        "length_type": story.length_type or "long",
    }


@router.get("/{story_id}/health")
def get_health_report(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """作品体检报告：伏笔埋收/角色消失/字数异常/章节缺口（零 LLM）。"""
    from app.services.health_check import build_health_report

    return build_health_report(db, story.id)


@router.post("/{story_id}/length-upgrade")
def upgrade_story_length(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """短篇 → 长篇：蓝图平铺章自动分卷，启用篇→卷→章；章节正文零改动。"""
    from app.exceptions import BadRequest

    if story.length_type == "long":
        raise BadRequest("当前已是长篇")
    from app.services.blueprint_service import upgrade_blueprint_to_long

    story.length_type = "long"
    blueprint = blueprint_service.get_story_blueprint(db, story.id)
    if blueprint is not None:
        blueprint_service.save_story_blueprint(db, story.id, upgrade_blueprint_to_long(blueprint))
    db.commit()
    return {"length_type": "long", "ok": True}


@router.post("/{story_id}/length-downgrade")
def downgrade_story_length(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """长篇 → 短篇：卷章结构折叠回平铺；章节正文零改动。"""
    from app.exceptions import BadRequest

    if story.length_type == "short":
        raise BadRequest("当前已是短篇")
    from app.services.blueprint_service import downgrade_blueprint_to_short

    story.length_type = "short"
    blueprint = blueprint_service.get_story_blueprint(db, story.id)
    if blueprint is not None:
        blueprint_service.save_story_blueprint(db, story.id, downgrade_blueprint_to_short(blueprint))
    db.commit()
    return {"length_type": "short", "ok": True}


@router.post("/{story_id}/blueprint/roll")
def roll_blueprint_progress(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """确定性滚动（零 LLM）：已写章数/当前卷/下一章入口/伏笔状态/人物状态随章节推进。

    写完一章后由前端调用；蓝图不存在时静默跳过（不报错、不阻塞）。
    """
    from app.services.blueprint_service import roll_blueprint

    blueprint = blueprint_service.get_story_blueprint(db, story.id)
    if blueprint is None:
        return {"ok": True, "skipped": True}
    rolled = roll_blueprint(db, story.id, blueprint)
    # 高频滚动：原地更新（不堆版本历史，历史由 absorb/generate/导入 保留）
    blueprint_service.update_story_blueprint_inplace(db, story.id, rolled)
    db.commit()
    return {"ok": True, "blueprint": rolled}


@router.post("/{story_id}/blueprint/absorb")
async def absorb_volume_to_blueprint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """卷末 AI 回填：抽取本卷事实 → 生成蓝图草案 + 漂移检测（不落库）。

    蓝图是作者意图，AI 不能静默改写：返回草案由前端给作者过目，
    确认后走 PUT /blueprint 落库（保留版本历史）。
    """
    from app.exceptions import BadRequest
    from app.services.blueprint_service import absorb_volume_facts

    blueprint = blueprint_service.get_story_blueprint(db, story.id)
    if blueprint is None:
        raise BadRequest("还没有创作蓝图，请先生成或导入材料")
    draft = await absorb_volume_facts(db, story.id, blueprint, cfg)
    return {
        "ok": True,
        "draft": draft,
        "drifts": draft.get("drifts") or [],
    }


@router.get("/{story_id}/anchors-preview")
async def preview_anchors(
    story: Story = Depends(get_owned_story),
    chapter: int = 1,
    db: Session = Depends(get_db),
):
    """写章前「本场戏」预览：返回写第N章将注入的锚点全文（零LLM）。

    让作者在写前确认「AI这次记得什么」——可解释的注入，而非黑盒。
    """
    from app.exceptions import BadRequest

    from app.services.conversation_tools.anchors import _build_writing_anchors
    from app.services.conversation_tools.textutils import ANCHOR_BUDGET, _fit_budget_weighted, _html_to_text
    from app.services.conversation_tools.writing import (
        _build_bible_anchor,
        _build_craft_anchor,
        _leaf_texts,
        _split_chapter_node,
    )
    from app.services.outline_service import parse_outline

    if chapter < 1:
        raise BadRequest("章节号必须 ≥1")

    leaf_texts = _leaf_texts(parse_outline(story.plots)) if story else []
    node_text = leaf_texts[chapter - 1] if len(leaf_texts) >= chapter else ""
    _, summary = _split_chapter_node(node_text)
    prev = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id, Chapter.chapter_number == chapter - 1)
        .first()
    )
    prev_ending = _html_to_text(prev.novel_content or "")[-1500:] if prev else ""

    protagonist_name, bible_anchor = await _build_bible_anchor(story.id, chapter)
    craft_anchor = await _build_craft_anchor(story.id, chapter)
    graph_anchor = await _build_writing_anchors(
        story.id, summary, prev_ending, protagonist_name, chapter
    )
    parts: list[tuple[str, float]] = []
    if graph_anchor:
        parts.append((graph_anchor, 0.65))
    if bible_anchor:
        parts.append((bible_anchor, 0.20))
    if craft_anchor:
        parts.append((craft_anchor, 0.15))
    anchors = _fit_budget_weighted(parts, ANCHOR_BUDGET) if parts else "（暂无记忆，冷启动写作）"
    return {"chapter": chapter, "summary": summary, "anchors": anchors}


@router.put("/{story_id}/blueprint")
def save_blueprint(
    body: BlueprintIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """全量保存创作蓝图（作者在规划页编辑后提交）。"""
    from app.exceptions import BadRequest

    if not isinstance(body.blueprint, dict):
        raise BadRequest("blueprint 必须是对象")
    blueprint_service.save_story_blueprint(db, story.id, body.blueprint)
    db.commit()
    return {"ok": True}


@router.post("/{story_id}/blueprint/generate")
async def generate_blueprint_endpoint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """三源合一生成蓝图（圣经+大纲+已写事实），落库并返回。"""
    from app.services.blueprint_service import backfill_chapter_stories, generate_blueprint

    blueprint = await generate_blueprint(db, story.id, cfg, story.length_type or "long")
    blueprint_service.save_story_blueprint(db, story.id, blueprint)
    db.commit()
    # 为每章补齐「这章要讲什么故事」（防跑偏核心；失败不阻塞，锚点会跳过缺 story 的章）
    try:
        await backfill_chapter_stories(db, story.id, cfg)
    except Exception as exc:  # noqa: BLE001
        logger.warning("章故事补齐失败 story=%s: %s", story.id, exc)
    db.commit()
    return {"blueprint": blueprint_service.get_story_blueprint(db, story.id)}


@router.post("/{story_id}/blueprint/backfill-stories")
async def backfill_stories_endpoint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """为蓝图中所有缺 story 的章节批量生成「这章要讲什么故事」。"""
    from app.services.blueprint_service import backfill_chapter_stories

    done = await backfill_chapter_stories(db, story.id, cfg)
    db.commit()
    return {"ok": True, "filled": done}


@router.post("/{story_id}/blueprint/complete-chapters")
async def complete_chapters_endpoint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """增量补全缺失章级的卷（AI：只补空卷的章名+概要，不覆盖已有区块）。"""
    from app.services.blueprint_service_addon import complete_missing_chapters

    blueprint = await complete_missing_chapters(db, story.id, cfg)
    return {"blueprint": blueprint}


@router.post("/{story_id}/blueprint/chapter-story")
async def generate_chapter_story(
    body: ChapterStoryIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """生成「第N章要讲什么故事」：LLM 写出 2~4 句剧情概要并缓存进蓝图。

    点击进度图方框时调用；生成一次后蓝图里就有 story，后续零成本读取。
    force=true 跳过缓存强制重新生成。
    """
    from app.services.blueprint_service import generate_chapter_story

    story_text = await generate_chapter_story(db, story.id, body.chapter, cfg, story.length_type or "long", force=body.force)
    db.commit()
    return {"chapter": body.chapter, "story": story_text}


@router.put("/{story_id}/blueprint/chapter-story")
def save_chapter_story(
    body: ChapterStorySaveIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """保存作者编辑的单章故事到蓝图（chapter.story[:600]，契约形态定位）。"""
    from app.exceptions import BadRequest
    from app.services.blueprint_service import save_chapter_story

    if not save_chapter_story(db, story.id, body.chapter, body.story):
        raise BadRequest("蓝图未找到该章节")
    db.commit()
    return {"ok": True}


@router.post("/{story_id}/chapters/{chapter_number}/quality")
async def assess_chapter_quality(
    chapter_number: int,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """质量评估标尺：对第N章做五维打分（节奏/钩子/对话/张力/偏离）。"""
    from app.exceptions import NotFound
    from app.services.chapter_quality import build_quality_rubric
    from app.services.conversation_tools.textutils import _html_to_text
    from app.services import story_service

    chapter = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id, Chapter.chapter_number == chapter_number)
        .first()
    )
    if not chapter:
        raise NotFound("章节不存在")
    body = _html_to_text(chapter.novel_content or "")
    if not body.strip():
        return {"ok": False, "reason": "章节还没有正文"}

    bible = story_service.get_story_bible(db, story.id)
    premise = str((bible or {}).get("premise") or "")
    rubric = await build_quality_rubric(
        chapter_title=chapter.title or "",
        chapter_body=body,
        story_premise=premise,
        target_words=story_service.get_bible_word_count(db, story.id),
        cfg=cfg,
    )
    if rubric is None:
        return {"ok": False, "reason": "评估失败，请重试"}
    return {"ok": True, "chapter": chapter_number, **rubric}


@router.put("/{story_id}/chapter-word-count")
def update_chapter_word_count(
    body: ChapterWordCountIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """修改每章目标字数（500-20000，写作链路下一章起生效）。"""
    story_service.set_bible_word_count(db, story.id, body.word_count)
    db.commit()
    return {"word_count": story_service.get_bible_word_count(db, story.id)}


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

    # 4. 清理分析引擎侧（世界记忆/图谱/实体库/分析任务）：作品删了就删记忆，
    #    避免「作品没了但分析页还显示它的角色伏笔」的幽灵数据。失败静默不阻塞。
    #    analyzer_* 表与主应用同库，全部 FK ON DELETE CASCADE（迁移 a9e8f7c6b5d4），
    #    只删 analyzer_novels 行即可级联清理；同步 session 直删，
    #    不再 asyncio.run 借用共享 async engine（跨事件循环偶发 500）。
    try:
        db.execute(_sa_text("DELETE FROM analyzer_novels WHERE id = :id"), {"id": str(sid)})
        db.commit()
    except Exception:
        db.rollback()
        logger.debug("删除故事时清理分析引擎数据失败 story=%s", sid, exc_info=True)

    # 5. 验证：确认数据库中确实已无该作品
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


async def _import_chapters(
    db, user, chapters_raw: list[dict], metadata: dict,
    *, title: str, genre: str, era: str, description: str,
    fallback_title: str = "", build_graph: bool = False, outline: str = "",
    bible: dict | None = None,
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
            title=ch["title"],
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
    )
    blueprint_service.save_story_blueprint(db, story.id, _bp)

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

    bg_story_id = story.id

    async def _build_graph_background():
        from app.services import memory_facts

        task_id, err = await memory_facts.start_fact_extraction(bg_story_id, force=False)
        if task_id:
            logger.info("导入后事实抽取已启动 story_id=%s task_id=%s", bg_story_id, task_id)
        else:
            logger.info("导入后事实抽取跳过 story_id=%s: %s", bg_story_id, err)

    spawn(_build_graph_background())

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
# json / TextModelConfig / extract_style_constraint / get_text_config 已在文件顶部 import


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
