"""章节 CRUD + 内容保存 + 排序。"""
from __future__ import annotations

import asyncio
import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.schemas.ai import ChapterContentIn, CharacterProfilesFreeFormIn, ColorModeIn, ImageCountIn
from app.utils.helpers import utc_now
from app.core.storage import storage
from app.services.chapter_status import content_status
from app.deps import (
    get_current_user,
    get_db,
    get_owned_chapter,
    get_owned_story,
)
from app.exceptions import BadRequest, Conflict, NotFound
from shared.models.chapter import Chapter, FACTS_SYNC_PENDING_HASH
from shared.models.story import Story, Volume
from shared.models.user import User
from app.models.writing_log import WritingLog
from app.models.chapter_revision import ChapterRevision
from app.schemas.chapter import (
    ChapterOrderOut,
    ChapterOut,
    ChapterReorderItem,
    ChapterReplaceIn,
    ChapterUpdate,
)
from app.services import blueprint_service, story_service
from app.services.chapter_text import (
    snapshot_chapter_revision,
    strip_html_tags,
)

logger = get_logger("routers.chapters")


def _schedule_blueprint_progress(story_id: int) -> None:
    """正文已提交后的尽力同步；调度失败不把已保存正文报成失败。"""
    from app.core.background import spawn

    task = asyncio.to_thread(blueprint_service.sync_blueprint_progress, story_id)
    try:
        spawn(task, name=f"blueprint-progress-story{story_id}")
    except Exception as exc:  # noqa: BLE001 正文已提交，进度可由下次弹窗兜底刷新
        task.close()
        logger.warning("蓝图进度同步调度失败 story=%s: %s", story_id, exc)


def _schedule_chapter_facts(story_id: int, chapter_number: int) -> None:
    """正文提交后同步事实；调度失败由持久 pending 标记供启动恢复。

    短篇是「轻量写作」模式：默认不自动抽取（一次抽取的主抽取 + grounding
    复核成本远大于短篇收益）。作者仍可在记忆面板手动同步。
    """
    from app.core.background import spawn
    from app.services import memory_facts

    if memory_facts.should_skip_auto_fact_extraction(story_id):
        logger.info("单章短篇跳过自动事实抽取 story=%s ch=%s", story_id, chapter_number)
        return

    task = memory_facts.sync_chapter_facts(story_id, chapter_number)
    try:
        spawn(task, name=f"facts-sync-ch{chapter_number}")
    except Exception as exc:
        task.close()
        logger.warning("写后事实同步调度失败 story=%s ch=%s: %s", story_id, chapter_number, exc)


def _rebuild_memory_after_structure_change(
    story_id: int, start: int, *, forget: int | None = None,
) -> None:
    """章节编号/顺序变了 → 从 start 起重抽事实。

    记忆事实按「章号」挂载，重排或删除后同一章号下已是另一段正文；不重抽就会
    把旧章的人名/伏笔当作新顺序的记忆。先取消在跑的分析（它读的是重排后的
    章号但保留旧顺序上下文），等它真正停下，再从 start 起重建。
    """
    from app.core.background import spawn

    async def _run() -> None:
        from app.core.database import SessionLocal
        from app.services import memory_facts
        from shared.models.chapter import Chapter
        from sqlalchemy import func

        with SessionLocal() as db:
            end = db.query(func.max(Chapter.chapter_number)).filter(
                Chapter.story_id == story_id,
            ).scalar() or 0
        try:
            active = await memory_facts.get_active_extraction(story_id)
            if active:
                await memory_facts.cancel_fact_extraction(active["task_id"])
                # 取消只在章节边界生效；旧循环可能还在当前 LLM 调用里。
                for _ in range(60):
                    await asyncio.sleep(5)
                    if not await memory_facts.get_active_extraction(story_id):
                        break
                else:
                    logger.warning("章节重排后记忆重建放弃：旧分析任务仍未停下 story=%s", story_id)
                    return
            if forget is not None:
                await memory_facts.forget_chapter_memory(story_id, forget)
            if end < start:
                return
            task_id, error = await memory_facts.start_fact_extraction(
                story_id, start, end, force=True,
            )
            if error:
                logger.warning("章节重排后记忆重建未启动 story=%s: %s", story_id, error)
            else:
                logger.info("章节重排后记忆重建 story=%s start=%s task=%s", story_id, start, task_id)
        except Exception as exc:  # noqa: BLE001 记忆重建失败不阻塞章节操作
            logger.warning("章节重排后记忆重建失败 story=%s: %s", story_id, exc)

    try:
        spawn(_run(), name=f"memory-rebuild-story{story_id}-from{start}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("记忆重建调度失败 story=%s: %s", story_id, exc)

# 子资源前缀纪律：/api/stories 下的章节子资源挂 story_router；
# 章条目级（/api/chapters/{id}）留在 router。URL 形状不变。
story_router = APIRouter(prefix="/api/stories", tags=["chapters"], dependencies=[Depends(get_current_user)])
router = APIRouter(prefix="/api", tags=["chapters"], dependencies=[Depends(get_current_user)])

# 版本历史策略常量与规范实现已收敛到 services.chapter_text.snapshot_chapter_revision
# （REVISION_MIN_INTERVAL_SECONDS / REVISION_KEEP_PER_CHAPTER 从那里 re-export，兼容旧引用）。


@story_router.get("/{story_id}/chapters", response_model=list[ChapterOut])
def list_chapters(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    with_content: bool = True,
):
    """章节列表。默认带正文（写作页的编辑器正是从这里取 initialContent）。

    with_content=false 走列投影、不回正文，供「只要目录/只要章节数」的调用方
    使用（如分析页 WorldDirectory 只为取 chs.length）：最大一本全量正文 114KB，
    这类调用方一个字都不读。slim 模式下 novel_content 恒为 null。

    不再 selectinload messages/images：ChapterOut 刻意不含这两个关系（见 schema
    注释），预热它们等于每次列表白付 2N 条查询。
    """
    if with_content:
        return (
            db.query(Chapter)
            .filter(Chapter.story_id == story.id)
            .order_by(Chapter.chapter_number)
            .all()
        )
    rows = (
        db.query(
            Chapter.id,
            Chapter.story_id,
            Chapter.volume_id,
            Chapter.chapter_number,
            Chapter.title,
            Chapter.content_source,
            Chapter.asset_group_id,
            Chapter.word_count,
            Chapter.content_version,
            Chapter.created_at,
        )
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    return [ChapterOut.model_validate(dict(row._mapping)) for row in rows]


@story_router.get("/{story_id}/chapters/{chapter_number}/usage")
def chapter_usage(
    story_id: int,
    chapter_number: int,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """本章的 AI 用量与耗时（作者可见的「这一章花了多少、等了多久」）。

    数据源 usage_logs（按 chapter_id 归属，2026-09-22 起写作链路开始写入归属）。
    回答三个问题：
    - 花了多少：tokens / cost_cents，并按用途（写 / 改 / 助手）拆开；
    - 等了多久：llm_seconds 是各次调用耗时的**加总**（真实在等模型的时间，含内部重试），
      seconds 是最早/最晚一条的墙钟跨度（含排队与落库，只作参考）；
    - 卡在哪：failed_calls 与最慢一次调用。

    duration_ms 是本轮新增字段，早于它的历史行没有耗时数据：timed_calls 给出
    「有耗时数据的调用数」，前端据此避免把不完整的分母当成全部。
    """
    from app.models.usage import UsageLog

    chapter = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id, Chapter.chapter_number == chapter_number)
        .first()
    )
    if not chapter:
        raise NotFound("章节不存在")
    rows = (
        db.query(UsageLog)
        .filter(UsageLog.chapter_id == chapter.id)
        .order_by(UsageLog.created_at)
        .all()
    )
    if not rows:
        return {
            "chapter_number": chapter_number, "calls": 0, "failed_calls": 0,
            "tokens": 0, "cost_cents": 0, "seconds": 0, "llm_seconds": 0,
            "slowest_ms": 0, "timed_calls": 0, "models": [], "by_purpose": [],
        }

    span = (rows[-1].created_at - rows[0].created_at).total_seconds()
    timed = [int(r.duration_ms) for r in rows if r.duration_ms]
    return {
        "chapter_number": chapter_number,
        # calls 现在是「调用总数」（含失败）：失败以前根本不落库，账面上看不见重试的代价
        "calls": len(rows),
        "failed_calls": sum(1 for r in rows if not r.success),
        "tokens": sum(int(r.tokens or 0) for r in rows),
        "cost_cents": sum(int(r.cost_estimate_cents or 0) for r in rows),
        "seconds": int(span),
        "llm_seconds": round(sum(timed) / 1000, 1),
        "slowest_ms": max(timed) if timed else 0,
        "timed_calls": len(timed),
        "models": sorted({r.model for r in rows if r.model}),
        "by_purpose": _usage_by_purpose(rows),
    }


def _usage_by_purpose(rows: list) -> list[dict]:
    """把本章调用按用途归堆（写 / 改 / 查 / 助手 / 对话；历史行可能没有用途）。"""
    buckets: dict[str, dict] = {}
    for r in rows:
        key = r.purpose or "unlabeled"
        b = buckets.setdefault(
            key,
            {"purpose": key, "calls": 0, "failed": 0, "tokens": 0,
             "cost_cents": 0, "duration_ms": 0, "timed_calls": 0},
        )
        b["calls"] += 1
        if not r.success:
            b["failed"] += 1
        b["tokens"] += int(r.tokens or 0)
        b["cost_cents"] += int(r.cost_estimate_cents or 0)
        if r.duration_ms:
            b["duration_ms"] += int(r.duration_ms)
            b["timed_calls"] += 1
    order = ["draft", "revise", "check", "assist", "chat", "unlabeled"]
    return sorted(
        buckets.values(),
        key=lambda b: (order.index(b["purpose"]) if b["purpose"] in order else len(order)),
    )


@router.get("/chapters/{chapter_id}", response_model=ChapterOut)
def get_chapter(chapter: Chapter = Depends(get_owned_chapter)):
    return chapter


@router.get("/chapters/{chapter_id}/usage")
def get_chapter_usage(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """本章的 LLM 用量汇总（写作成本可视化数据源）。"""
    from sqlalchemy import func, select

    from app.models.usage import UsageLog

    total_tokens, cost_cents, calls = db.execute(
        select(
            func.coalesce(func.sum(UsageLog.tokens), 0),
            func.coalesce(func.sum(UsageLog.cost_estimate_cents), 0),
            func.count(UsageLog.id),
        ).where(UsageLog.chapter_id == chapter.id)
    ).one()
    return {
        "chapter_id": chapter.id,
        "total_tokens": int(total_tokens),
        "cost_estimate_cents": int(cost_cents),
        "calls": int(calls),
    }


@story_router.get("/{story_id}/usage")
def get_story_usage(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """全书 LLM 用量汇总：总计 + 按章明细 + 按天趋势（作品健康数据源）。"""
    from sqlalchemy import and_, case, func, or_, select

    from app.models.usage import UsageLog

    chapter_ids = select(Chapter.id).where(Chapter.story_id == story.id)
    # 新记录直接挂作品；旧记录只有 chapter_id 时沿用章节归属，不靠时间猜测。
    story_usage = or_(
        UsageLog.story_id == story.id,
        and_(UsageLog.story_id.is_(None), UsageLog.chapter_id.in_(chapter_ids)),
    )

    totals, cost, calls = db.execute(
        select(
            func.coalesce(func.sum(UsageLog.tokens), 0),
            func.coalesce(func.sum(UsageLog.cost_estimate_cents), 0),
            func.count(UsageLog.id),
        ).where(story_usage)
    ).one()

    per_chapter = [
        {
            "chapter_id": cid,
            "tokens": int(t),
            "cost_estimate_cents": int(c),
            "calls": int(n),
            "failed_calls": int(f),
        }
        for cid, t, c, n, f in db.execute(
            select(
                UsageLog.chapter_id,
                func.sum(UsageLog.tokens),
                func.sum(UsageLog.cost_estimate_cents),
                func.count(UsageLog.id),
                func.coalesce(
                    func.sum(case((UsageLog.success.is_(False), 1), else_=0)), 0
                ),
            )
            .where(
                UsageLog.chapter_id.in_(chapter_ids),
                or_(UsageLog.story_id == story.id, UsageLog.story_id.is_(None)),
            )
            .group_by(UsageLog.chapter_id)
            .order_by(UsageLog.chapter_id)
        ).all()
    ]
    return {
        "story_id": story.id,
        "total_tokens": int(totals),
        "cost_estimate_cents": int(cost),
        "calls": int(calls),
        "per_chapter": per_chapter,
    }


@story_router.get("/{story_id}/search")
def search_story_chapters(
    q: str,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """在作品全部章节中搜索关键词，返回命中章节与上下文片段。

    产品核心场景：写新章前搜旧章——找角色/事件/设定的出处。
    """
    from app.services.search_service import search_chapters

    return {"results": search_chapters(db, story.id, q, limit=20)}


@story_router.post("/{story_id}/replace")
def replace_story_chapters(
    payload: ChapterReplaceIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """作品章节查找替换。

    mode='next'：替换第一处命中（逐条，配合前端「替换」按钮连点）；
    mode='all'：一键替换全书所有命中。替换前自动做版本快照，可回滚。
    """
    from app.services.search_service import replace_chapters

    if payload.mode not in ("next", "all"):
        raise BadRequest("mode must be 'next' or 'all'")

    result = replace_chapters(db, story.id, payload.q, payload.replacement, mode=payload.mode)

    changed = result.pop("changed", [])
    changed_chapters: list[Chapter] = []
    for item in changed:
        chapter = db.get(Chapter, item["chapter_id"])
        if chapter is None:
            continue
        old_content = chapter.novel_content
        old_text = strip_html_tags(old_content)
        new_text = strip_html_tags(item["novel_content"])
        if old_text.strip() and old_text != new_text:
            snapshot_chapter_revision(db, chapter, old_content)
        chapter.novel_content = item["novel_content"]
        if chapter.facts_content_hash is None and chapter.facts_task_id is None:
            chapter.facts_content_hash = FACTS_SYNC_PENDING_HASH
        changed_chapters.append(chapter)
        if not chapter.content_source:
            chapter.content_source = "manual"
    if changed:
        db.commit()
        _schedule_blueprint_progress(story.id)
        for chapter in changed_chapters:
            _schedule_chapter_facts(story.id, chapter.chapter_number)

    return result


@story_router.post("/{story_id}/chapters", response_model=ChapterOut)
def create_next_chapter(
    volume_id: int | None = None,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    target_volume = (
        db.get(Volume, volume_id)
        if volume_id
        else story_service.ensure_default_volume(db, story.id, user_id=story.user_id)
    )
    if not target_volume or target_volume.story_id != story.id:
        raise BadRequest("Volume not found in this story")

    last_error: Exception | None = None
    for _ in range(3):
        max_num = (
            db.query(Chapter.chapter_number)
            .filter(Chapter.story_id == story.id)
            .order_by(Chapter.chapter_number.desc())
            .first()
        )
        next_num = (max_num[0] + 1) if max_num else 1

        # 规划与实体分离：新章是「真实出现」的起点，标题从蓝图篇纲取
        # （计划里没有的章号走空白标题，作者自由写；概要由蓝图锚点注入）。
        next_title = ""
        blueprint = blueprint_service.get_story_blueprint(db, story.id)
        for act in (blueprint or {}).get("acts") or []:
            for vol in act.get("volumes") or []:
                for ch in vol.get("chapters") or []:
                    if ch.get("number") == next_num:
                        next_title = str(ch.get("name") or "").strip()
                        break
            for ch in act.get("chapters") or []:
                if ch.get("number") == next_num:
                    next_title = str(ch.get("name") or "").strip()
                    break

        chapter = Chapter(
            user_id=story.user_id,
            story_id=story.id,
            volume_id=target_volume.id,
            chapter_number=next_num,
            title=next_title,
            novel_content="",
            content_source="manual",
        )
        # 章概要由蓝图篇纲持有（写作锚点读蓝图节拍），不复制进章内
        db.add(chapter)
        try:
            db.commit()
            db.refresh(chapter)
            return chapter
        except (IntegrityError, OperationalError) as exc:
            db.rollback()
            last_error = exc
            logger.warning("Retrying chapter creation: %s", exc)

    raise Conflict(f"Could not create next chapter due to database conflict: {last_error}")


@router.put("/chapters/{chapter_id}/content")
def update_chapter_content(
    payload: ChapterContentIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    novel_content = payload.novel_content

    # 所有权依赖取到章节后，另一个请求仍可能先提交正文。重新锁定并刷新同一行，
    # 让版本比较、旧正文快照和最终 UPDATE 都处于同一事务内。
    chapter = (
        db.query(Chapter)
        .filter(Chapter.id == chapter.id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    if chapter is None:
        raise NotFound("Chapter not found")

    # 乐观锁是默认路径：已有正文的章必须带客户端读到的版本，否则拒绝；
    # 空白新章首次保存允许缺版本（还没有可覆盖的旧稿）。迁移/脚本显式 force_unversioned。
    if (
        payload.base_version is None
        and not payload.force_unversioned
        and (chapter.novel_content or "").strip()
    ):
        raise BadRequest(
            "保存正文必须带 base_version（客户端读到的正文版本）",
            detail={"reason": "missing_base_version"},
        )
    if payload.base_version is not None and chapter.content_version != payload.base_version:
        raise Conflict(
            "这一章已在别处被修改，本地这一版没有保存",
            detail={"current_version": chapter.content_version},
        )

    # 计算新增字符数（用于写作统计）
    old_text = strip_html_tags(chapter.novel_content)
    new_text = strip_html_tags(novel_content)
    delta_chars = max(0, len(new_text) - len(old_text))

    # 空正文守卫：已有正文的章节不允许被静默清空。2026-09-23 沙盒书 124 第 5 章
    # 出过「正文变空、且没有任何版本快照可回滚」的事故（置空方绕过了快照路径）。
    # 清空是正文丢失、不是普通保存，所以要么显式声明 allow_blank，要么拒掉。
    if old_text.strip() and not new_text.strip() and not payload.allow_blank:
        raise BadRequest(
            "这一章已有正文，拒绝保存空正文（清空会丢失正文）",
            detail={
                # 机器可读标记：前端要靠它把「空正文被拒」和网络故障分开处理
                "reason": "blank_content",
                "current_chars": len(old_text.strip()),
                "hint": "确实要清空，请在请求里带 allow_blank=true",
            },
        )

    # 保存旧内容（用于版本历史快照）--必须在赋新值之前捕获
    old_novel_content = chapter.novel_content
    chapter.novel_content = novel_content
    # 首次保存时原本两项同步账本都是 NULL；若进程在 commit 后、后台协程启动前退出，
    # 启动恢复无法辨认这章。与正文同事务留下标记，不改变已有任务或导入路径的行为。
    if (
        chapter.facts_content_hash is None
        and chapter.facts_task_id is None
        and content_status(novel_content) == "written"
    ):
        chapter.facts_content_hash = FACTS_SYNC_PENDING_HASH
    if payload.title is not None:
        chapter.title = payload.title
    if not chapter.content_source:
        chapter.content_source = "manual"

    # 版本历史：每次保存前自动创建一个快照（保存旧版本）。
    # 清空正文这一刀不吃 30s 限频 —— 它最需要可恢复（否则 30s 内的连续保存
    # 会把「清空前的那一版」整段漏掉，事故现场就是这样没有可回滚版本）。
    # 同一规则适用于「30 秒内全选替换/删到只剩几字」：字数骤降 >30% 必须留快照。
    if old_text.strip() and old_text != new_text:
        old_len = len(old_text.strip())
        new_len = len(new_text.strip())
        massive_drop = old_len > 0 and new_len < old_len * 0.7
        snapshot_chapter_revision(
            db, chapter, old_novel_content,
            throttle=bool(new_text.strip()) and not massive_drop,
        )
    db.commit()
    if old_novel_content != novel_content:
        _schedule_blueprint_progress(chapter.story_id)

    # 写作日志：记录当日新增字符数
    if delta_chars > 0 and user.id:
        today = datetime.date.today()
        log = (
            db.query(WritingLog)
            .filter(WritingLog.user_id == user.id, WritingLog.date == today)
            .first()
        )
        if log:
            log.chars_written += delta_chars
        else:
            db.add(WritingLog(user_id=user.id, date=today, chars_written=delta_chars))
        db.commit()

    # 写完一章 → 后台同步该章事实（便宜模型，异步不阻塞；与蓝图滚动并行）。
    # 这里**不再**无条件起抽取任务：改到改动内容才抽（sync_chapter_facts 按正文
    # 指纹记账），否则每次自动保存都白掏一次 12~36s 的抽取（2026-09-22 实测
    # 同一章被抽 2~7 次）。同步路由里只能 spawn 出去，不能在请求里 await。
    if chapter.story_id and chapter.chapter_number and content_status(novel_content) != "draft":
        _schedule_chapter_facts(chapter.story_id, chapter.chapter_number)

    blueprint_warnings: list[dict] = []
    if chapter.story_id and chapter.chapter_number and content_status(novel_content) == "written":
        try:
            from app.services.blueprint_state_guard import check_story_upcoming_blueprints

            blueprint_warnings = check_story_upcoming_blueprints(
                db, chapter.story_id, chapter.chapter_number, novel_content,
            )
        except Exception:  # noqa: BLE001
            blueprint_warnings = []

    # utc_now() 返回 aware datetime，isoformat 自带 +00:00 后缀，无需手动拼 'Z'
    # content_version 回给客户端当下一轮的 base_version：commit 前 ORM 钩子已在内存里
    # +1 并写进同一条 UPDATE，不需要再 refresh。
    return {
        "ok": True,
        "saved_at": utc_now().isoformat(),
        "content_version": chapter.content_version,
        "blueprint_warnings": blueprint_warnings,
    }


@router.patch("/chapters/{chapter_id}", response_model=ChapterOut)
def update_chapter_meta(
    body: ChapterUpdate,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    if body.title is not None:
        chapter.title = body.title
    if body.volume_id is not None:
        target = db.get(Volume, body.volume_id)
        if not target or target.story_id != chapter.story_id:
            raise BadRequest("Volume not found in this story")
        chapter.volume_id = body.volume_id
    db.commit()
    db.refresh(chapter)
    return chapter


@router.delete("/chapters/{chapter_id}")
def delete_chapter(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """删除章节：先删库行并提交成功，再清磁盘文件。

    顺序不能反：若先删文件后 commit 失败，会留下指向已删文件的章节（悬空引用）；
    反过来 commit 成功后清文件失败只会留下孤儿文件，可被清扫，代价小得多。
    """
    chapter_id = chapter.id
    story_id = chapter.story_id
    chapter_number = chapter.chapter_number
    db.delete(chapter)
    db.commit()
    storage.delete_tree(f"chapter_{chapter_id}")
    # 删章后同编号的旧事实必须清掉，且后续章的前序上下文已变化 → 从该号重建。
    _rebuild_memory_after_structure_change(story_id, chapter_number, forget=chapter_number)
    return {"ok": True}


@story_router.post("/{story_id}/chapters/reorder", response_model=list[ChapterOrderOut])
def reorder_chapters(
    items: list[ChapterReorderItem],
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """重排章节，只回顺序投影（见 ChapterOrderOut）。"""
    before = dict(
        db.query(Chapter.id, Chapter.chapter_number)
        .filter(Chapter.story_id == story.id)
        .all()
    )
    story_service.reorder_chapters(
        db,
        story.id,
        [
            {"id": i.id, "volume_id": i.volume_id, "chapter_number": i.chapter_number}
            for i in items
        ],
    )
    changed = [
        number for chapter_id, number in db.query(Chapter.id, Chapter.chapter_number)
        .filter(Chapter.story_id == story.id)
        .all()
        if before.get(chapter_id) != number
    ]
    if changed:
        _rebuild_memory_after_structure_change(story.id, min(changed))
    return (
        db.query(Chapter.id, Chapter.volume_id, Chapter.chapter_number)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )


# ─── 章节级角色设定 ────────────────────────────────
@router.get("/chapters/{chapter_id}/characters")
def get_chapter_characters(chapter: Chapter = Depends(get_owned_chapter)):
    own_text = (chapter.character_profiles or "").strip()
    if own_text:
        return {"characters": own_text, "source": "chapter"}
    group = chapter.asset_group
    group_text = (group.character_profiles or "").strip() if group else ""
    if group_text:
        return {
            "characters": group_text,
            "source": "asset_group",
            "group_id": group.id,
            "group_name": group.name,
        }
    text = (chapter.story.character_profiles or "").strip() if chapter.story else ""
    return {"characters": text, "source": "story" if text else "none"}


@router.put("/chapters/{chapter_id}/characters")
def save_chapter_characters(
    payload: CharacterProfilesFreeFormIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    # parse_character_profile 接受多形态（string / list / dict），用 model_dump 还原 dict
    body = payload.model_dump(exclude_none=True)
    chapter.character_profiles = story_service.parse_character_profile(
        body, max_chars=settings.max_character_profile_chars
    )
    db.commit()
    return {"ok": True}


@router.delete("/chapters/{chapter_id}/characters")
def reset_chapter_characters(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    chapter.character_profiles = None
    db.commit()
    return {"ok": True}


# ─── 颜色 / 图数 ──────────────────────────────────
@router.get("/chapters/{chapter_id}/color-mode")
def get_color_mode(chapter: Chapter = Depends(get_owned_chapter)):
    mode = chapter.color_mode if chapter.color_mode in ("bw", "color") else "bw"
    return {"color_mode": mode}


@router.put("/chapters/{chapter_id}/color-mode")
def set_color_mode(
    payload: ColorModeIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    chapter.color_mode = payload.color_mode
    db.commit()
    return {"ok": True}


DEFAULT_IMAGE_COUNT = 10
ALLOWED_IMAGE_COUNTS = [4, 6, 8, 10, 12, 15, 20]


@router.get("/chapters/{chapter_id}/image-count")
def get_image_count(chapter: Chapter = Depends(get_owned_chapter)):
    count = (
        chapter.image_count
        if chapter.image_count in ALLOWED_IMAGE_COUNTS
        else DEFAULT_IMAGE_COUNT
    )
    return {"image_count": count}


@router.put("/chapters/{chapter_id}/image-count")
def set_image_count(
    payload: ImageCountIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    if chapter.images:
        raise Conflict("Cannot change image count after images have been created")
    if payload.image_count not in ALLOWED_IMAGE_COUNTS:
        raise BadRequest(f"image_count must be one of {ALLOWED_IMAGE_COUNTS}")
    chapter.image_count = payload.image_count
    db.commit()
    return {"ok": True}


# ─── 版本历史 ────────────────────────────────────────
from pydantic import BaseModel as PydanticBaseModel


class RevisionOut(PydanticBaseModel):
    id: int
    word_count: int
    created_at: datetime.datetime

    class Config:
        from_attributes = True


class RevisionDetailOut(PydanticBaseModel):
    id: int
    novel_content: str | None
    word_count: int
    created_at: datetime.datetime

    class Config:
        from_attributes = True


@router.get("/chapters/{chapter_id}/revisions", response_model=list[RevisionOut])
def list_revisions(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """列出某章的所有历史版本（倒序，最新在前）。"""
    revs = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.created_at.desc())
        .limit(50)
        .all()
    )
    return revs


@router.get("/chapters/{chapter_id}/revisions/{revision_id}", response_model=RevisionDetailOut)
def get_revision(
    revision_id: int,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """获取某个版本的内容。"""
    rev = db.get(ChapterRevision, revision_id)
    if not rev or rev.chapter_id != chapter.id:
        from app.exceptions import NotFound
        raise NotFound("Revision not found")
    return rev


@router.post("/chapters/{chapter_id}/revisions/{revision_id}/restore")
def restore_revision(
    revision_id: int,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """恢复到某个历史版本。会把当前内容先保存为一个新版本，再恢复。"""
    rev = db.get(ChapterRevision, revision_id)
    if not rev or rev.chapter_id != chapter.id:
        from app.exceptions import NotFound
        raise NotFound("Revision not found")

    old_content = chapter.novel_content
    # 当前内容与目标版本相同 → 无需恢复，也不产生多余快照
    if old_content != rev.novel_content:
        if strip_html_tags(old_content).strip():
            # 恢复是显式重要写入：throttle=False 保证当前内容一定先入快照（去重仍生效）
            snapshot_chapter_revision(db, chapter, old_content, throttle=False)
        chapter.novel_content = rev.novel_content
        if chapter.facts_content_hash is None and chapter.facts_task_id is None:
            chapter.facts_content_hash = FACTS_SYNC_PENDING_HASH
        db.commit()
        _schedule_blueprint_progress(chapter.story_id)
        _schedule_chapter_facts(chapter.story_id, chapter.chapter_number)

    # content_version 回给客户端：恢复也是服务端写入，编辑器手里的令牌从这里开始才算新的
    # （不回的话，恢复后第一次自动保存会拿旧令牌撞一次 409 误报）
    return {"ok": True, "restored_from": rev.id, "content_version": chapter.content_version}


# ─── 交付清单核对 / 定向修复（2026-09-23 P1+P2） ─────────────────────────
# 契约写在 app/services/chapter_contract.py：把「这一章要交什么」变成显式清单，
# 零 LLM 逐条核对。这里把结论暴露给前端（章节列表上的「未达标」标记 + 「修这一章」）。


class ContractCheckIn(PydanticBaseModel):
    """只核对指定章节（网页一次只看几章，避免整本正文来回搬）。"""

    chapter_numbers: list[int] | None = None


class RepairIn(PydanticBaseModel):
    dry_run: bool = False


def _contract_check_sync(story_id: int, numbers: list[int] | None, target: int | None) -> list[dict]:
    """同步核对各章交付清单（零 LLM）。只在 to_thread 里调用，自开 session。"""
    from app.core.database import SessionLocal
    from app.services import blueprint_service
    from app.services.chapter_contract import (
        build_chapter_contract,
        check_contract,
        summarize as summarize_contract,
    )
    from app.services.story_service import get_story_bible
    from app.models.prompt_template import PromptTemplate

    with SessionLocal() as db:
        story = db.get(Story, story_id)
        if story is None:
            return []
        query = db.query(Chapter).filter(Chapter.story_id == story.id)
        if numbers:
            query = query.filter(Chapter.chapter_number.in_(numbers))
        chapters = query.order_by(Chapter.chapter_number).all()

        bp = blueprint_service.get_story_blueprint(db, story.id) or {}
        bible = get_story_bible(db, story.id) or {}
        style_layer = ""
        if getattr(story, "style_template_id", None):
            template = db.get(PromptTemplate, story.style_template_id)
            style_layer = (template.content or "").strip() if template is not None else ""

        out = []
        for ch in chapters:
            text = strip_html_tags(ch.novel_content or "")
            if not text.strip():
                continue
            contract = build_chapter_contract(
                story_id=story.id, chapter_number=ch.chapter_number,
                bp=bp, bible=bible, story=story, target_words=target,
                style_template_active=bool(style_layer),
            )
            summary = summarize_contract(check_contract(text, contract))
            hard_failed = [f for f in summary["failed"] if f["severity"] == "hard"]
            style_warnings = [f for f in summary["failed"] if f["severity"] == "style"]
            out.append({
                "chapter_number": ch.chapter_number,
                # 目录的「未达标」只表示客观硬门槛。词面匹配是待复核信号，
                # 不能把字数已合格的章节也标成未达标；仍单独返回给后续 UX。
                "ok": not hard_failed,
                "failed": hard_failed,
                "warnings": style_warnings,
                "all_ok": summary["ok"],
            })
        return out


@router.post("/stories/{story_id}/contract-check")
async def contract_check(
    payload: ContractCheckIn | None = None,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """取各章交付清单的核对结果（零 LLM、不花钱，可直接用于列表标记）。"""
    from app.services.conversation_tools.anchors import _bible_word_count

    numbers = (payload.chapter_numbers if payload else None) or None
    target = await _bible_word_count(story.id)   # 与写章同一口径（异步，先拿）

    # 全书章节正文（长篇 MB 级）+ 逐章去标签/契约核对全是同步 CPU：放线程池，
    # 否则「交付清单核对」一次点击就把事件循环占满。
    out = await asyncio.to_thread(_contract_check_sync, story.id, numbers, target)
    return {"chapters": out, "checked": len(out)}


@router.post("/stories/{story_id}/chapters/{chapter_number}/repair")
async def repair_chapter_endpoint(
    chapter_number: int,
    payload: RepairIn | None = None,
    story: Story = Depends(get_owned_story),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """「修这一章」：按交付清单定向修复（硬伤最多一次 LLM 调用）。

    与写章流水线共用同一份清单与验收判据（`chapter_repair` → `chapter_contract`
    → `chapter_quality.accept_revision`），所以按钮修的和自动修的是一回事。
    只变好才落盘（落盘走与对话路径同一个 `commit_chapter_html`，含快照）。
    """
    from app.deps import get_text_config_for_task
    from app.services.chapter_repair import repair_chapter

    try:
        cfg = get_text_config_for_task(user, db)
    except Exception as exc:  # noqa: BLE001 未配置模型
        raise BadRequest(f"写作引擎不可用：{exc}") from exc

    dry = bool(payload.dry_run) if payload else False
    result = await repair_chapter(
        story.id, chapter_number, cfg=cfg, user_id=user.id, dry_run=dry,
    )
    if not result.get("ok"):
        raise BadRequest(str(result.get("error") or "修复失败"))
    return result
