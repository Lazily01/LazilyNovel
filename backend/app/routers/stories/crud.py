"""作品 CRUD / 字数口径 / 删除 / 封面上传。

从 app/routers/stories.py（1068 行）按业务域拆分（拆上帝模块）。
对外 API 契约与路由声明顺序保持不变；router 实例在 _router.py。
"""


from fastapi import Depends
from sqlalchemy import text as _sa_text
from sqlalchemy.orm import Session, selectinload

from app.core.storage import storage
from app.deps import get_current_user, get_db, get_owned_story
from app.exceptions import NotFound
from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
from shared.models.user import User
from app.schemas.refs import Base64ImageIn
from app.schemas.story import StoryCreate, StoryUpdate, ChapterWordCountIn
from app.services import story_service
from app.services.story_interview import bible_for_bootstrap
from app.services.paths import (
    cover_relpath,
    from_db_image_path,
    story_dir,
)
from app.utils.helpers import dump_str_list
from app.utils.images import decode_base64_png, random_image_filename

from app.routers.stories._router import logger, router  # noqa: F401  (router 供装饰器使用)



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
        # plots 已是 JSONB/JSON 列：直接存数组（moods 仍为 Text JSON 字符串）
        plots=list(body.plots or []),
        moods=dump_str_list(body.moods),
        era=body.era or "",
        # 建书访谈攒的四项（主角/动机/核心冲突/开场钩子）落在故事行上
        bible=body.bible or None,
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

    # 建完就把规划排上（2026-09-22，UI 点击测试发现）：
    # 向导建的书此前**没有任何规划产物**（无圣经/蓝图/章纲），于是作者点
    # 「写下一章」时副笔静默无响应 —— 写章依赖等不到大纲。与「一句话创作」
    # 路径对齐：登记后台补全（创作材料 → 完整蓝图 → 卷纲章纲 → 图谱种子），
    # 任务中心可见进度。失败只记日志，绝不阻塞建书响应。
    planning_task_id: str | None = None
    if not body.defer_planning:
        try:
            # 惰性取配置：没有 API Key 的环境（如测试）下拿不到就跳过规划，
            # 不能因为「建书后顺手排个规划」把建书本身卡住（曾因此在测试里 400）
            from app.deps import get_text_config_for_task
            from app.models.task_model import TASK_AGENT
            from app.services.story_bootstrap import spawn_post_bootstrap

            # 访谈成果要真的进规划：规划链（spawn_post_bootstrap → get_story_bible
            # → blueprint/写章 canon）只认 analysis_results 里那行 story_bible，
            # 传参不会落库。所以先写圣经再排规划，聊了六轮的话才有人读。
            # 位置在取 LLM 配置之前：访谈落库与「这个环境有没有 key」无关，
            # 没有 key 时规划排不上，圣经也该留下。
            interview_bible = bible_for_bootstrap(story.bible)
            if interview_bible:
                story_service.save_story_bible(db, story.id, interview_bible)
                db.commit()

            # 走快槽位（agent 槽位，deepseek + 关思考）：默认端点是 glm-5.3-flash，
            # 规划链路（创作材料→完整蓝图→章纲）在它上面单步就要几分钟（实测书 104
            # 的 bootstrap 卡在第一步 pending）。与 gen-outline / apply-outline 一致。
            cfg = get_text_config_for_task(user, db, TASK_AGENT)
            planning_task_id = spawn_post_bootstrap(
                story.id,
                user.id,
                cfg,
                # 历史参数：spawn 内部不读它（已改为读上面的故事圣经），保留只为签名
                bible=interview_bible,
                bp_volumes=[],
                length_type=story.length_type or "long",
            )
        except Exception as exc:  # noqa: BLE001 规划登记失败不影响建书
            logger.warning("建书后规划补全登记失败 story=%s: %s", story.id, exc)

    payload = story_service.serialize_story(story)
    if planning_task_id:
        # 让前端能展示后台规划进度（填表建书入口此前完全静默）
        payload["planning_task_id"] = planning_task_id
    return payload


@router.get("")
def list_stories(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # 书架快路径：绝不 selectinload chapters（每本书全部章节含 novel_content 全文），
    # 统计走一次 GROUP BY 聚合（get_shelf_stats），只 eager load asset_groups
    # 供 has_ref_image / has_character_profiles 计算。
    q = (
        db.query(Story)
        .filter(Story.deleted_at.is_(None))
        .options(selectinload(Story.asset_groups))
    )
    if not user.is_admin:
        q = q.filter(Story.user_id == user.id)
    stories = q.order_by(Story.created_at.desc()).all()
    stats_map = story_service.get_shelf_stats(db, [s.id for s in stories])
    return [
        story_service.serialize_story(s, stats=stats_map.get(s.id)) for s in stories
    ]


@router.get("/trash")
def list_trashed_stories(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """回收站：只列已软删作品；恢复/彻底删除都从这里发起。"""
    q = db.query(Story).filter(Story.deleted_at.is_not(None))
    if not user.is_admin:
        q = q.filter(Story.user_id == user.id)
    stories = q.order_by(Story.deleted_at.desc()).all()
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
        # plots 已是 JSONB/JSON 列：直接存数组
        story.plots = list(body.plots)
    if body.moods is not None:
        story.moods = dump_str_list(body.moods)
    if body.era is not None:
        story.era = body.era
    if body.bible is not None:
        story.bible = body.bible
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


def _purge_story(story: Story, db: Session) -> dict:
    """永久删除：清库行、文件、分析引擎数据。回收站里点「彻底删除」才走这里。"""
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
    #    analyzer_* 表与主应用同库，除两张向量表外都有 FK ON DELETE CASCADE
    #    （迁移 a9e8f7c6b5d4）；向量表按 novel_id 存但没有外键，CASCADE 带不走，
    #    必须显式清理。同步 session 直删，不再 asyncio.run 借用共享 async engine。
    try:
        db.execute(_sa_text("DELETE FROM analyzer_chapter_embeddings WHERE novel_id = :id"),
                   {"id": str(sid)})
        db.execute(_sa_text("DELETE FROM analyzer_entity_embeddings WHERE novel_id = :id"),
                   {"id": str(sid)})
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


@router.delete("/{story_id}")
def delete_story(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """删除 = 移入回收站（可恢复）。永久删除走 /purge。"""
    from app.utils.helpers import utc_now

    story.deleted_at = utc_now()
    db.commit()
    return {
        "ok": True,
        "deleted_story_id": story.id,
        "cleaned_chapter_files": 0,
        "trashed": True,
    }


@router.post("/{story_id}/restore")
def restore_story(
    story_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    story = db.get(Story, story_id)
    if story is None or (not user.is_admin and story.user_id != user.id):
        raise NotFound("Story not found")
    story.deleted_at = None
    db.commit()
    return story_service.serialize_story(story)


@router.delete("/{story_id}/purge")
def purge_story(
    story_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """从回收站彻底删除（不可恢复）：清库行、文件、分析引擎数据。"""
    story = db.get(Story, story_id)
    if story is None or (not user.is_admin and story.user_id != user.id):
        raise NotFound("Story not found")
    return _purge_story(story, db)


@router.post("/{story_id}/upload-cover")
def upload_cover(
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
