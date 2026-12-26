"""创作蓝图（作品级写作操作系统）：生成/滚动/回填/体检/节拍。

从 app/routers/stories.py（1068 行）按业务域拆分（拆上帝模块）。
对外 API 契约与路由声明顺序保持不变；router 实例在 _router.py。
"""


import asyncio
from copy import deepcopy

from fastapi import Depends
from pydantic import BaseModel as _BM
from sqlalchemy.orm import Session

from app.deps import get_db, get_owned_story, get_text_config
from shared.models.chapter import Chapter
from shared.models.story import Story
from app.schemas.story import ChapterCardIn, ChapterCardSaveIn, ChapterStoryIn, ChapterStorySaveIn
from app.services import blueprint_service, story_service

from app.services.blueprint_service._schema import planning_warnings
from app.routers.stories._router import logger, router  # noqa: F401  (router 供装饰器使用)



# ─── 创作蓝图（作品级写作操作系统） ─────────────────────────
class BlueprintIn(_BM):
    blueprint: dict
    desk: bool = False
    # 作者编辑器回传的「我编辑的是哪一版」（蓝图 payload 里的 version）。给了就做
    # 条件更新，版本不匹配回 409；不给 = 无条件覆盖（老客户端）。
    base_version: int | None = None


class StoryBibleIn(_BM):
    """故事圣经全量保存请求。creation_contract 由服务端维护 ID。"""

    bible: dict


def _story_contract_volumes(story: Story, db: Session) -> list[dict]:
    """优先从现有蓝图恢复卷章 ID；旧书再从 plots 恢复。"""
    from app.services.creation_contract import volumes_from_blueprint, volumes_from_outline_nodes
    from app.services.outline_service import parse_outline

    bp = blueprint_service.get_story_blueprint(db, story.id) or {}
    volumes = volumes_from_blueprint(bp)
    if volumes:
        return volumes
    return volumes_from_outline_nodes(parse_outline(story.plots))


def _project_contract_to_blueprint(
    story: Story,
    db: Session,
    bible: dict,
    *,
    force: bool = False,
) -> None:
    """把故事圣经契约投影到蓝图；不覆盖蓝图独有章纲/节拍。"""
    from app.services.blueprint_service import (
        blueprint_from_materials,
        get_story_blueprint,
        save_story_blueprint,
    )

    bp = get_story_blueprint(db, story.id)
    if bp is None:
        return
    contract = bible.get("creation_contract") or {}
    if not force and bp.get("story_ref") == contract.get("contract_id"):
        return
    target_words = bible.get("word_count")
    volumes = _story_contract_volumes(story, db)
    projected = blueprint_from_materials(
        bible,
        volumes,
        [],
        length_type=story.length_type or "long",
        target_words=int(target_words) if isinstance(target_words, (int, float)) else None,
        genre=story.genre or "",
    )
    bp["full_story"] = projected.get("full_story") or ""
    bp["story_ref"] = projected.get("story_ref") or ""
    bp.setdefault("spec", {})["profile_id"] = projected.get("spec", {}).get("profile_id") or ""
    old_by_id = {
        str(c.get("character_id")): c
        for c in (bp.get("characters_state") or [])
        if isinstance(c, dict) and c.get("character_id")
    }
    old_by_name = {
        str(c.get("name")): c
        for c in (bp.get("characters_state") or [])
        if isinstance(c, dict) and c.get("name")
    }
    new_chars = []
    for c in projected.get("characters_state") or []:
        old = old_by_id.pop(str(c.get("character_id")), None)
        if old is not None:
            old_by_name.pop(str(c.get("name")), None)
        else:
            old = old_by_name.pop(str(c.get("name")), None) or {}
        if old.get("state") and not c.get("state"):
            c["state"] = old["state"]
        new_chars.append(c)
    # 抽取出来的未知人物仍保留在蓝图里；有契约身份的卡片优先。
    extras = list({id(c): c for c in [*old_by_id.values(), *old_by_name.values()]}.values())
    bp["characters_state"] = new_chars + extras
    bp["foreshadowing"] = projected.get("foreshadowing") or []

    # 只补稳定 ID，不把已有蓝图章节里的 story/节拍替换成简化投影。
    def merge_ids(target: dict, source: dict) -> None:
        if not isinstance(target, dict) or not isinstance(source, dict):
            return
        if source.get("volume_id"):
            target["volume_id"] = source["volume_id"]
        source_chapters = {
            str(c.get("number") or c.get("chapter_id")): c
            for c in (source.get("chapters") or [])
            if isinstance(c, dict)
        }
        for chapter in target.get("chapters") or []:
            if not isinstance(chapter, dict):
                continue
            found = source_chapters.get(str(chapter.get("number") or chapter.get("chapter_id")))
            if found:
                if found.get("chapter_id"):
                    chapter["chapter_id"] = found["chapter_id"]
                if found.get("beat_ids"):
                    chapter["beat_ids"] = found["beat_ids"]

    for target_act, source_act in zip(bp.get("acts") or [], projected.get("acts") or []):
        if not isinstance(target_act, dict) or not isinstance(source_act, dict):
            continue
        if source_act.get("volume_id"):
            target_act["volume_id"] = source_act["volume_id"]
        source_volumes = {
            str(v.get("name") or ""): v
            for v in (source_act.get("volumes") or [])
            if isinstance(v, dict)
        }
        for target_vol in target_act.get("volumes") or []:
            if not isinstance(target_vol, dict):
                continue
            source_vol = source_volumes.get(str(target_vol.get("name") or ""))
            if source_vol:
                merge_ids(target_vol, source_vol)
        merge_ids(target_act, source_act)
    save_story_blueprint(db, story.id, bp)


def _ensure_story_contract(story: Story, db: Session) -> dict:
    """老书读故事圣经时惰性补契约；已有 ID 不重新生成。"""
    from app.services.creation_contract import attach_creation_contract, normalize_creation_contract
    from app.services.creation_profiles import PROFILES

    bible = story_service.get_story_bible(db, story.id) or {}
    if not isinstance(bible, dict):
        bible = {}
    profile = PROFILES.get(story.length_type or "long") or PROFILES["long"]
    if not isinstance(bible.get("creation_contract"), dict):
        bible = attach_creation_contract(
            bible, _story_contract_volumes(story, db), profile=profile,
        )
        story_service.save_story_bible(db, story.id, bible)
        _project_contract_to_blueprint(story, db, bible, force=True)
        db.commit()
    else:
        # 老书可能已有契约但缺少后来新增的字段；原地归一化，ID 不变。
        contract_changed = False
        normalized = normalize_creation_contract(
            bible,
            _story_contract_volumes(story, db),
            profile=profile,
            existing=bible.get("creation_contract"),
        )
        if normalized != bible.get("creation_contract"):
            bible["creation_contract"] = normalized
            if normalized.get("full_story") and not bible.get("full_story"):
                bible["full_story"] = normalized["full_story"]
            story_service.save_story_bible(db, story.id, bible)
            contract_changed = True
        # 蓝图仍可能是旧投影（没有 ID）；只补一次，不每次读都加版本。
        _project_contract_to_blueprint(story, db, bible, force=contract_changed)
        db.commit()
    return bible


@router.get("/{story_id}/story-bible")
def get_story_bible_endpoint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """故事圣经 + 建书契约。前端规划页以这里为唯一人物卡/完整故事源。"""
    bible = _ensure_story_contract(story, db)
    return {
        "bible": bible,
        "contract": bible.get("creation_contract") or {},
    }


@router.put("/{story_id}/story-bible")
def save_story_bible_endpoint(
    body: StoryBibleIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """保存故事圣经并同步蓝图的契约投影（不覆盖蓝图里的章节正文规划）。"""
    from app.exceptions import BadRequest
    from app.services.creation_contract import attach_creation_contract
    from app.services.creation_profiles import PROFILES
    if not isinstance(body.bible, dict):
        raise BadRequest("bible 必须是对象")
    existing = story_service.get_story_bible(db, story.id) or {}
    merged = {**existing, **body.bible}
    profile = PROFILES.get(story.length_type or "long") or PROFILES["long"]
    volumes = _story_contract_volumes(story, db)
    merged = attach_creation_contract(merged, volumes, profile=profile)
    story_service.save_story_bible(db, story.id, merged)
    _project_contract_to_blueprint(story, db, merged, force=True)
    db.commit()
    return {"ok": True, "bible": merged, "contract": merged.get("creation_contract") or {}}


@router.get("/{story_id}/blueprint")
def get_blueprint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    desk: bool = False,
):
    """读最新创作蓝图；无则返回空骨架。附带 total_words（面板超限检测用）。

    惰性初始化：导入书/老书蓝图缺 foreshadowing/characters_state 时，
    后台把图谱产物组装进蓝图（零 LLM，幂等；图谱未跑完则维持现状）。
    """
    blueprint = blueprint_service.get_story_blueprint(db, story.id)
    if blueprint is None:
        blueprint = blueprint_service.empty_blueprint(story.length_type or "long")
    # 导入书蓝图同步（幂等：未初始化→完整初始化；已初始化→内部判断增量，
    # 伏笔/人物有新增才写库）。函数内部轻判断，不阻塞读。
    if desk:
        # 工作台只读快照，不能因为查看大纲而触发版本更新或后台模型任务。
        from app.services.blueprint_service._desk import desk_snapshot
        return desk_snapshot(db, story, blueprint)
    if blueprint.get("initialized_from_analysis") or not (blueprint.get("foreshadowing") or blueprint.get("characters_state")):
        try:
            from app.core.background import spawn
            from app.services.blueprint_init import initialize_blueprint_from_analysis
            from app.core.database import SessionLocal as _SL

            async def _init() -> None:
                try:
                    with _SL() as s:
                        await initialize_blueprint_from_analysis(s, story)
                except Exception as exc:
                    from app.core.logging import get_logger as _gl
                    _gl("routers.blueprint").warning("蓝图惰性初始化失败: %s", exc)

            spawn(_init())
        except Exception:
            pass  # 惰性初始化失败不阻塞读蓝图
    from app.services.blueprint_service._desk import project_progress

    states = project_progress(db, story, blueprint)
    total_words = sum(c["words"] for c in states)
    return {
        "blueprint": blueprint,
        "planning_warnings": planning_warnings(blueprint),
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


class DraftDecision(_BM):
    chapter_id: int
    base_version: int
    confirmed: bool


@router.post("/{story_id}/health/draft")
def decide_draft(body: DraftDecision, story: Story = Depends(get_owned_story), db: Session = Depends(get_db)):
    """按正文版本确认或撤回数字短章。只改进度标记，绝不替换正文或调用模型。"""
    from app.exceptions import Conflict, NotFound
    from app.models.analysis_result import AnalysisResult
    from app.services.chapter_status import CONFIRMED, content_status
    from app.services.health_check import build_health_report

    chapter = db.query(Chapter).filter_by(story_id=story.id, id=body.chapter_id).populate_existing().with_for_update().first()
    if chapter is None:
        raise NotFound("章节不存在")
    if chapter.content_version != body.base_version or content_status(chapter.novel_content) != "draft":
        raise Conflict("正文已变更，请重新打开检查后再确认")
    records = db.query(AnalysisResult).filter_by(
        story_id=story.id, chapter_id=chapter.id, analysis_type=CONFIRMED,
    )
    existing = records.first()
    if body.confirmed:
        if existing is None:
            existing = AnalysisResult(story_id=story.id, chapter_id=chapter.id, analysis_type=CONFIRMED)
            db.add(existing)
        existing.payload = str(chapter.content_version)
        existing.summary = f"第{chapter.chapter_number}章已由作者确认为正文"
    elif existing:
        records.delete(synchronize_session=False)
    db.flush()
    bp = blueprint_service.get_story_blueprint(db, story.id)
    if bp:
        version = int(bp.get("version") or 0)
        blueprint_service.save_story_blueprint(
            db, story.id, blueprint_service.roll_blueprint(db, story.id, bp), base_version=version,
        )
    db.commit()
    from app.services.conversation_tools import _invalidate_story_cache

    _invalidate_story_cache(story.id)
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
    """确定性滚动（零 LLM）：仅同步已写章数/当前卷/下一章入口。

    弹窗读取前兜底刷新；人物/伏笔状态仍须正文证据或作者确认。
    """
    from app.services.blueprint_service import roll_blueprint

    from app.exceptions import Conflict

    # 建书后台补章/材料投影可能和打开弹窗时的滚动同时发生。滚动是可重算的
    # 派生数据，遇到版本竞争应从最新蓝图重算，不能把一个 409 噪音丢给前端。
    for attempt in range(3):
        blueprint = blueprint_service.get_story_blueprint(db, story.id)
        if blueprint is None:
            return {"ok": True, "skipped": True}
        base_version = int(blueprint.get("version") or 0)
        before = deepcopy(blueprint)
        rolled = roll_blueprint(db, story.id, blueprint)
        if rolled == before:
            return {"ok": True, "blueprint": rolled}
        try:
            # 高频滚动：原地更新（不堆版本历史，历史由 absorb/generate/导入 保留）
            blueprint_service.update_story_blueprint_inplace(
                db, story.id, rolled, base_version=base_version,
            )
            db.commit()
            return {"ok": True, "blueprint": rolled}
        except Conflict:
            db.rollback()
            if attempt == 2:
                raise
    return {"ok": True, "skipped": True}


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
        # 草案基于这一版生成的：确认应用时客户端把它当 base_version 回传，
        # 中间若有 AI 滚动/别处保存，落库立刻 409 而不是把新内容顶掉。
        "base_version": blueprint.get("version"),
    }


def _previous_chapter_ending(story_id: int, chapter_number: int) -> str:
    """上一章结尾原文：去标签后取末 1500 字。同步函数，只在 to_thread 里调用。

    读的是整章正文、去标签也是全章 CPU 活，都随正文长度放大。
    """
    from app.core.database import SessionLocal
    from app.services.conversation_tools.textutils import _html_to_text

    db = SessionLocal()
    try:
        prev = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number)
            .first()
        )
        return _html_to_text(prev.novel_content or "")[-1500:] if prev else ""
    finally:
        db.close()


@router.get("/{story_id}/anchors-preview")
async def preview_anchors(
    story: Story = Depends(get_owned_story),
    chapter: int = 1,
):
    """写章前「本场戏」预览：返回写第N章将注入的锚点全文（零LLM）。

    让作者在写前确认「AI这次记得什么」——可解释的注入，而非黑盒。
    """
    from app.exceptions import BadRequest

    from app.services.conversation_tools.anchors import _build_writing_anchors
    from app.services.conversation_tools.textutils import ANCHOR_BUDGET, _fit_budget_weighted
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
    prev_ending = await asyncio.to_thread(_previous_chapter_ending, story.id, chapter - 1)

    protagonist_name, bible_anchor = await _build_bible_anchor(story.id, chapter)
    craft_anchor = await _build_craft_anchor(story.id, chapter)
    anchor_core, graph_anchor = await _build_writing_anchors(
        story.id, summary, prev_ending, protagonist_name, chapter
    )
    parts: list[tuple[str, float]] = []
    # 与 _context.py 同口径：核心段（未收伏笔+活跃冲突）单独保底，两段合计仍为 0.65
    if anchor_core:
        parts.append((anchor_core, 0.15))
    if graph_anchor:
        parts.append((graph_anchor, 0.50))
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
    """全量保存创作蓝图（作者在规划页编辑后提交）。

    body.base_version 给了就是条件更新：只在这一版仍是库里的最新版时才写，
    否则 409。规划页的整行提交是「以我手里这份为准」的语义，条件更新能挡住
    「AI 滚动/补全刚写进去的字段被一份过期整行覆盖」。
    """
    from app.exceptions import BadRequest

    if not isinstance(body.blueprint, dict):
        raise BadRequest("blueprint 必须是对象")
    if body.desk:
        from app.services.blueprint_service._desk import prepare_desk_save
        prepare_desk_save(db, story, body.blueprint, body.base_version)
    version = blueprint_service.save_story_blueprint(
        db, story.id, body.blueprint, base_version=body.base_version
    )
    db.commit()
    return {"ok": True, "version": version}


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
    latest = blueprint_service.get_story_blueprint(db, story.id) or {}
    return {"blueprint": latest, "planning_warnings": planning_warnings(latest)}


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
    current = blueprint_service.get_story_blueprint(db, story.id)
    db.commit()
    return {"chapter": body.chapter, "story": story_text, "version": (current or {}).get("version")}


@router.put("/{story_id}/blueprint/chapter-story")
def save_chapter_story(
    body: ChapterStorySaveIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """保存作者编辑的单章故事到蓝图（chapter.story[:600]，契约形态定位）。"""
    from app.exceptions import BadRequest
    from app.services.blueprint_service import save_chapter_story

    version = save_chapter_story(
        db, story.id, body.chapter, body.story, base_version=body.base_version,
    )
    if version is None:
        raise BadRequest("蓝图未找到该章节")
    db.commit()
    return {"ok": True, "version": version}


@router.post("/{story_id}/blueprint/chapter-card")
async def generate_chapter_card_endpoint(
    body: ChapterCardIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """AI 生成或补全第 N 章 8 字段结构化设计卡（默认只补空字段）。"""
    from app.exceptions import BadRequest
    from app.services.blueprint_service import generate_chapter_card

    result = await generate_chapter_card(
        db,
        story.id,
        body.chapter,
        cfg,
        length_type=story.length_type or "long",
        fill_missing_only=body.fill_missing_only,
    )
    if result is None:
        raise BadRequest("蓝图未找到该章节，请先生成大纲")
    db.commit()
    return result


@router.put("/{story_id}/blueprint/chapter-card")
def save_chapter_card_endpoint(
    body: ChapterCardSaveIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """保存作者编辑的单章设计卡（带 base_version 乐观锁）。"""
    from app.exceptions import BadRequest
    from app.services.blueprint_service import save_chapter_card

    version, card = save_chapter_card(
        db, story.id, body.chapter, body.card, base_version=body.base_version,
    )
    if version is None or card is None:
        raise BadRequest("蓝图未找到该章节")
    db.commit()
    return {"ok": True, "version": version, "card": card}


def _chapter_plain_body(story_id: int, chapter_number: int) -> tuple[str | None, str]:
    """(章节标题, 纯文本正文)；章节不存在时标题为 None。同步函数，只在 to_thread 里调用。

    整章正文的读 + 去标签都随正文长度放大。
    """
    from app.core.database import SessionLocal
    from app.services.conversation_tools.textutils import _html_to_text

    db = SessionLocal()
    try:
        chapter = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number)
            .first()
        )
        if chapter is None:
            return None, ""
        return chapter.title or "", _html_to_text(chapter.novel_content or "")
    finally:
        db.close()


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
    from app.services import story_service

    title, body = await asyncio.to_thread(_chapter_plain_body, story.id, chapter_number)
    if title is None:
        raise NotFound("章节不存在")
    if not body.strip():
        return {"ok": False, "reason": "章节还没有正文"}

    bible = story_service.get_story_bible(db, story.id)
    premise = str((bible or {}).get("premise") or "")
    rubric = await build_quality_rubric(
        chapter_title=title,
        chapter_body=body,
        story_premise=premise,
        target_words=story_service.get_bible_word_count(db, story.id),
        cfg=cfg,
    )
    if rubric is None:
        return {"ok": False, "reason": "评估失败，请重试"}
    return {"ok": True, "chapter": chapter_number, **rubric}
