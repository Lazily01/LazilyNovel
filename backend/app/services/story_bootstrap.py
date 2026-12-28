"""统一建书管线（三入口共用）：同步落库 + 后台补全（任务可观测、步骤幂等）。

历史问题（2026-09 评审 P0/P1）：
- ai.py apply-outline 与 market.py 各自实现「落库 + 后台补全」，两份复制实现漂移；
- 后台补全用裸 spawn：失败仅写日志、任务中心不可见、重启即丢、不可重试。

本服务收敛为单一实现：
- create_story_from_outline()  同步落库：Story / 卷 / 首章 / 大纲树(story.plots) /
  圣经(AnalysisResult) / 蓝图骨架 / 确认表 / 角色DNA + 情绪节拍表(CraftDoc)
- spawn_post_bootstrap()        后台补全：策划案/蓝图 → 创作材料 → 卷章补全 → 图谱种子，
  登记 TaskManager(kind=story_bootstrap) 可查可追踪；步骤失败标记任务失败（不再静默），
  已完成部分不回滚（可降级，材料齐就行）。

入口：
- 一句话向导   ai.py /ai/apply-outline
- 市场扫榜候选 market.py /create-story（候选文本 → outline_vols + 最小 bible）
- 导入小说     走各自专用链路（不上本服务，规划由作者提供）
"""
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.exceptions import BadRequest
from app.services.story_progress import fingerprint
from app.services.blueprint_service._store import plan_signature
from shared.models.story import Story

logger = get_logger("services.story_bootstrap")

# 「第N章：概要」行（市场候选 outline 文本解析用）
_CHAPTER_LINE_RE = re.compile(r"^第([一二三四五六七八九十\d]+)章[:：]\s*(.+)$")


# ─── 文本入口的适配层（市场候选 → 统一参数） ──────────────

def outline_volumes_from_text(text: str, *, volume_title: str = "第一卷") -> list[dict]:
    """把「第N章：概要」逐行文本解析成 outline_vols 结构；无章行返回空列表。"""
    chapters: list[dict] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = _CHAPTER_LINE_RE.match(line)
        if m:
            chapters.append({"name": f"第{m.group(1)}章", "summary": m.group(2).strip()})
    if not chapters:
        return []
    return [{"volume": volume_title, "chapters": chapters}]


def bible_from_candidate(description: str) -> dict:
    """把候选设定文本拼成最小 bible（完整化交给后台蓝图补全，不在这里二次 LLM）。

    前端组装格式：首行钩子 + 「主角反差：…」「金手指：…」「关键人物：…」逐行。
    """
    hook = ""
    hero = golden = supporting = ""
    for line in (description or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if not hook:
            hook = line
            continue
        m = re.match(r"^主角反差[:：]\s*(.+)$", line)
        if m:
            hero = m.group(1).strip()
            continue
        m = re.match(r"^金手指[:：]\s*(.+)$", line)
        if m:
            golden = m.group(1).strip()
            continue
        m = re.match(r"^关键人物[:：]\s*(.+)$", line)
        if m:
            supporting = m.group(1).strip()
    bible: dict[str, Any] = {
        "core_conflict": hook[:200] or "（待补全）",
    }
    if golden:
        bible["golden_finger"] = golden[:120]
    if hero:
        bible["protagonist"] = {"personality": hero[:120]}
    if supporting:
        bible["supporting_cast"] = [{"name": supporting[:40], "role": "关键人物"}]
    return bible


# ─── 同步落库（三入口共用） ───────────────────────────────

async def create_story_from_outline(
    db: Session,
    user: Any,  # shared.models.user.User（类型标注走 Any 避免 import 环）
    *,
    title: str,
    premise: str = "",
    genre: str = "",
    audience_raw: str = "",
    length_raw: str = "",
    style_note: str = "",
    style_pack_id: str = "",
    platform_pack_id: str = "",
    perspective: str = "",
    outline_vols: list[dict],
    bible: dict | None = None,
    dna: str = "",
    beats: str = "",
    author_prompt: str = "",
    source_draft: Any | None = None,
    custom_style_constraint: dict | None = None,
):
    """按大纲创建作品（Story + 卷 + 首章 + 圣经 + 蓝图骨架）。

    创作材料（角色DNA/情绪节拍表）**只在入口传了才落库**；没传则由
    spawn_post_bootstrap 在规划蓝图后补生成 —— 本函数不再跑任何 LLM
    （改因见下方「创作材料」段的注释：请求内跑 600s 的调用会被前端 60s 超时截断）。
    返回 (story, bp_volumes)；bp_volumes 传给后台补全做完整蓝图材料。
    事务边界：本函数末尾统一 commit（任一步异常由调用方 rollback）。
    """
    if not outline_vols:
        raise BadRequest("大纲不能为空")
    bible = dict(bible or {})
    chapter_count = 0
    for vi, vol in enumerate(outline_vols, 1):
        if not isinstance(vol, dict):
            raise BadRequest(f"第{vi}卷格式错误")
        chapters = vol.get("chapters")
        if not isinstance(chapters, list) or not chapters:
            raise BadRequest(f"第{vi}卷没有章节规划")
        if not isinstance(vol.get("volume") or "", str):
            raise BadRequest(f"第{vi}卷名称格式错误")
        for ci, chapter in enumerate(chapters, 1):
            if not isinstance(chapter, dict) or any(
                not isinstance(chapter.get(key) or "", str) for key in ("name", "summary")
            ):
                raise BadRequest(f"第{vi}卷第{ci}章格式错误")
            chapter_count += 1
    requested_chapters = bible.get("total_chapters")
    if requested_chapters is not None:
        if (isinstance(requested_chapters, bool) or not isinstance(requested_chapters, int)
                or requested_chapters < 1 or requested_chapters > 3000):
            raise BadRequest("总章数须为 1–3000 的整数")
        if chapter_count > requested_chapters:
            raise BadRequest(f"首批大纲已有{chapter_count}章，超过设定的总章数{requested_chapters}章")

    from app.services.planning_guard import validate_plan_consistency

    findings = validate_plan_consistency(
        bible=bible, outline=outline_vols, premise=premise, author_prompt=author_prompt,
    )
    errors = [item for item in findings if item["severity"] == "error"]
    if errors:
        raise BadRequest(
            f"规划与硬规则冲突：{errors[0]['message']}",
            detail={"findings": findings},
        )
    if author_prompt.strip():
        # 原始作者输入随作品圣经持久化，供每章写前锚点取回；不靠草稿仍留在客户端。
        bible["author_prompt"] = author_prompt.strip()

    from shared.models.story import Volume as VolumeModel
    from app.services.outline_service import serialize_outline

    # 向导/入口传中文枚举，归一化为标准枚举值（与原 apply-outline 同策略）
    audience = {"男频": "male", "女频": "female", "全频": "all"}.get(
        (audience_raw or "").strip(), (audience_raw or "").strip()
    ) or "all"
    from app.services.creation_profiles import resolve_creation_profile

    creation_profile = resolve_creation_profile(length_raw)
    length_type = str(creation_profile["length_type"])
    if premise and not bible.get("premise"):
        bible["premise"] = premise.strip()[:500]
    # 建书契约是后续大纲/人物/伏笔/正文抽取的稳定身份源。LLM 只负责内容，
    # 这里统一分配 ID；同一份策划案重试时优先保留已有 ID。
    from app.services.creation_contract import attach_creation_contract

    bible = attach_creation_contract(
        bible, outline_vols, profile=creation_profile,
    )
    contract_volumes = bible["creation_contract"].get("volumes") or []

    # 文风 / 平台 / 视角：入口选了就落成**可核对字段**，不只是一行 prompt。
    # 2026-10 审计：此前 style_note 只进规划 prompt，Story 无文风字段、
    # perspective 恒默认 third —— 章契约的 pov 检查读 story.perspective，
    # 于是「选了视角/文风」在建书后即失效。
    from app.services.writing_packs import (
        build_constraint as _build_style_constraint,
        merge_constraint as _merge_style_constraint,
        pov_value as _pov_value,
    )

    has_custom_sample = isinstance(custom_style_constraint, dict) and bool(custom_style_constraint)
    constraint = _build_style_constraint(
        # 贴样章模式下若未显式指定预设包，不按 tone 模糊匹配内置文风包（避免误挂「动作代心理」等）。
        tone="" if (has_custom_sample and not style_pack_id) else style_note,
        style_pack_id=style_pack_id,
        platform_pack_id=platform_pack_id,
        # 前端只带中文平台名（番茄/起点…）：这里按名反查平台包，
        # 否则字数区间/钩子位置/章末形态这些参数永远进不了作品。
        platform_label=str(bible.get("platform") or ""),
    )
    if isinstance(custom_style_constraint, dict) and custom_style_constraint:
        from app.services.style_service import format_style_for_prompt

        constraint = dict(constraint or {})
        raw_profile = custom_style_constraint.get("style_profile")
        if isinstance(raw_profile, dict) and (raw_profile.get("recipe") or raw_profile.get("fingerprint")):
            constraint["style_profile"] = dict(raw_profile)
        else:
            recipe = format_style_for_prompt(custom_style_constraint)
            if recipe:
                constraint["style_profile"] = {
                    "recipe": recipe,
                    "source": "author_sample",
                    "extracted": dict(custom_style_constraint),
                }
        if not constraint.get("style_pack_id") and custom_style_constraint.get("tone"):
            constraint["tone"] = str(custom_style_constraint["tone"]).strip()
        if isinstance(custom_style_constraint.get("taboos"), list):
            existing_rules = list(constraint.get("rules") or [])
            for item in custom_style_constraint["taboos"]:
                rule = f"回避：{str(item).strip()}"
                if str(item).strip() and rule not in existing_rules:
                    existing_rules.append(rule)
            if existing_rules:
                constraint["rules"] = existing_rules
        # 作者样章原文（few-shot）：写章时直接给模型看原文，比只看形容词配方有效。
        sample_excerpt = str(custom_style_constraint.get("sample_excerpt") or "").strip()
        if sample_excerpt:
            constraint["sample_excerpt"] = sample_excerpt[:1200]
        raw_cal = custom_style_constraint.get("calibration")
        if isinstance(raw_cal, dict) and raw_cal:
            constraint["calibration"] = dict(raw_cal)
            cal_fp = raw_cal.get("fingerprint")
            if isinstance(cal_fp, dict) and float(cal_fp.get("char_count") or 0) >= 200:
                prof = dict(constraint.get("style_profile") or {})
                prof.setdefault("fingerprint", dict(cal_fp))
                constraint["style_profile"] = prof
    resolved_style_note = str(
        (constraint or {}).get("tone") or style_note or ""
    ).strip()
    # 选中的包名是权威口径；规划模型自由生成的 style_note 不能覆盖用户选择。
    if resolved_style_note:
        bible["style_notes"] = resolved_style_note
    resolved_platform = str(
        bible.get("platform") or (constraint or {}).get("platform") or ""
    ).strip()
    if resolved_platform:
        bible["platform"] = resolved_platform
    resolved_perspective = _pov_value(perspective) or "third"
    # 建书快照：把“用户确认那一刻”的选项固定进圣经，后续规划/写作/复盘
    # 都读同一份口径，避免前端表单、规划结果和作品字段各说各话。
    creation_spec = {
        "version": 1,
        "profile_id": creation_profile["id"],
        "genre": (genre or "其他").strip(),
        "audience": audience,
        "length": length_type,
        "perspective": resolved_perspective,
        "style": resolved_style_note,
        "style_pack_id": str(
            (constraint or {}).get("style_pack_id") or style_pack_id or ""
        ).strip(),
        "platform": resolved_platform,
        "platform_pack_id": str(
            (constraint or {}).get("platform_pack_id") or platform_pack_id or ""
        ).strip(),
        "word_count": bible.get("word_count"),
        "total_chapters": bible.get("total_chapters"),
    }
    bible["creation_spec"] = {
        key: value for key, value in creation_spec.items()
        if value not in (None, "", 0)
    }

    story = Story(
        user_id=user.id,
        title=(title or "未命名故事").strip(),
        description=(premise or "").strip()[:500],
        genre=(genre or "其他").strip(),
        audience=audience,
        length_type=length_type,
        perspective=resolved_perspective,
        style_constraint=_merge_style_constraint(
            None,
            constraint,
        ),
    )
    db.add(story)
    db.flush()

    # 卷 + 大纲树 + 蓝图卷章材料；只落第 1 章实体（规划与实体分离）
    outline_nodes: list[dict] = []
    node_order = 0
    chapter_index = 0
    bp_volumes: list[dict] = []
    first_chapter_created = False
    for vi, vol in enumerate(outline_vols, 1):
        volume_title = (vol.get("volume") or f"第{vi}卷").strip()
        contract_vol = contract_volumes[vi - 1] if vi <= len(contract_volumes) else {}
        v = VolumeModel(
            story_id=story.id,
            title=volume_title,
            volume_number=vi,
        )
        db.add(v)
        db.flush()
        vid = str(contract_vol.get("volume_id") or f"n_v{vi}")
        outline_nodes.append({"id": vid, "text": volume_title, "order": node_order, "parentId": None})
        node_order += 1
        bp_vol = {
            k: vol.get(k)
            for k in ("goal", "climax", "opponents", "cost", "theme", "next_entry")
            if vol.get(k)
        }
        bp_vol["volume"] = volume_title
        bp_vol["volume_id"] = vid
        bp_vol["chapters"] = []
        bp_volumes.append(bp_vol)
        contract_chapters = contract_vol.get("chapters") or []
        for ci, ch in enumerate(vol.get("chapters", []), 1):
            chapter_index += 1
            from shared.models.chapter import Chapter as ChapterModel
            ch_name = (ch.get("name") or f"第{chapter_index}章").strip()
            ch_summary = (ch.get("summary") or "").strip()
            contract_ch = contract_chapters[ci - 1] if ci <= len(contract_chapters) else {}
            chapter_id = str(contract_ch.get("chapter_id") or f"n_v{vi}_c{chapter_index}")
            if not first_chapter_created:
                db.add(ChapterModel(
                    user_id=user.id,
                    story_id=story.id,
                    volume_id=v.id,
                    chapter_number=chapter_index,
                    title=ch_name,
                    novel_content="",
                    content_source="manual",
                ))
                first_chapter_created = True
            outline_nodes.append({
                "id": chapter_id,
                "text": f"{ch_name}：{ch_summary}" if ch_summary else ch_name,
                "order": node_order,
                "parentId": vid,
            })
            node_order += 1
            bp_vol["chapters"].append({
                "chapter_id": chapter_id,
                "number": chapter_index,
                "name": ch_name,
                "summary": ch_summary,
                **{k: v for k, v in fingerprint(ch).items() if v},
                "beat_ids": contract_ch.get("beat_ids") or [],
            })
    if outline_nodes:
        story.plots = serialize_outline(outline_nodes)

    # 故事圣经落库：AnalysisResult(story_bible)——写引擎每章读取注入的设定地基
    if bible:
        from app.models.analysis_result import AnalysisResult

        summary = (bible.get("core_conflict") or "故事设定")[:80]
        db.add(AnalysisResult(
            story_id=story.id,
            chapter_id=None,
            analysis_type="story_bible",
            summary=summary,
            payload=json.dumps(bible, ensure_ascii=False),
            findings_count=0,
        ))

    # 蓝图骨架：零 LLM 确定性落库（完整化交给后台补全）
    from app.services.blueprint_service import blueprint_from_materials, save_story_blueprint

    target_words = None
    wc = bible.get("word_count")
    if isinstance(wc, (int, float)) and wc > 0:
        target_words = int(wc)
    bp = blueprint_from_materials(
        bible or None,
        bp_volumes,
        [],
        length_type=length_type,
        target_words=target_words,
        genre=story.genre or "",
    )
    # 长篇可以只规划前几卷；总章数是作者的长期目标，不等于首批章纲数。
    bp["spec"]["total_chapters"] = requested_chapters or chapter_index
    bp["spec"]["planned_chapters"] = chapter_index
    bp["progress"]["written_chapters"] = 0
    bp["progress"]["next_entry"] = "第1章"
    if bp_volumes and bp_volumes[0]["chapters"]:
        bp["progress"]["current_volume"] = bp_volumes[0]["volume"]
    save_story_blueprint(db, story.id, bp)

    # 创作材料：确认表（零 LLM，直接拼）+ 角色DNA/情绪节拍表（**入口没传就交给后台补全**）
    #
    # ⚠️ 2026-09-17：这里曾在本请求内 `await generate_craft_materials` ——
    # 它单次 LLM 调用的 timeout 是 600s，而前端默认请求超时只有 60s。
    # 用户在材料预生成完成前点「开始写正文」时：前端 60s 断连、catch 报
    # 「创建失败，请重试」，**后端却继续跑完、书照样建成** → 用户以为失败去重试，
    # 于是多出重复的书（实测 story 97 就这样躺在书架里，前端从未加载过它）；
    # 而且 pendingChatGen 也没写成，第 1 章正文永远空着。
    # 材料本就是可选可后补的（生成器文档原话「失败返回空 dict，不阻断建书」），
    # 与另外三步同性质 —— 已挪到 spawn_post_bootstrap 第 0 步：
    # 既不阻塞建书响应，也能被任务中心观测到。
    from app.models.craft_doc import CraftDoc
    from app.services.craft_material_generator import build_confirmation_doc

    word_count = int(bible.get("word_count") or 0)
    db.add(CraftDoc(
        user_id=user.id,
        story_id=story.id,
        kind="confirmation",
        title="故事规划确认表",
        content=build_confirmation_doc(
            title=story.title, bible=bible, word_count=word_count
        ),
    ))
    materials = {"dna": (dna or "").strip(), "beats": (beats or "").strip()}
    for kind, craft_title in (("dna", "角色DNA档案"), ("beats", "情绪节拍表")):
        content = materials.get(kind)
        if content:
            db.add(CraftDoc(
                user_id=user.id,
                story_id=story.id,
                kind=kind,
                title=craft_title,
                content=content,
            ))

    if source_draft is not None:
        source_draft.status = "created"
        source_draft.story_id = story.id
    db.commit()
    logger.info(
        "story_bootstrap: created story %s (source) for user %s", story.id, user.id
    )
    return story, bp_volumes


# ─── 后台补全（登记任务，步骤幂等，失败可见） ──────────────

_INFLIGHT: set[int] = set()  # 进程内去重：同 story 的补全不重复 spawn


def spawn_post_bootstrap(
    story_id: int,
    user_id: int,
    cfg: Any,
    *,
    bible: dict | None,
    bp_volumes: list[dict],
    length_type: str,
) -> str | None:
    """登记 TaskManager 任务并后台执行补全；返回 task_id（去重命中返回 None）。

    步骤：完整蓝图 → 创作材料(LLM，仅缺失时) → 卷纲/章纲补全 → 图谱种子(圣经→图谱)。
    任一步失败：任务标记 failed（任务中心可见），但后续步骤继续尝试。
    """
    if story_id in _INFLIGHT:
        logger.info("story_bootstrap: story %s 补全已在进行，跳过重复 spawn", story_id)
        return None
    from app.core.database import SessionLocal
    from app.services.blueprint_service import get_story_blueprint
    from app.services.story_service import get_story_bible

    with SessionLocal() as db:
        queued_bp = get_story_blueprint(db, story_id) or {}
        queued_bible = get_story_bible(db, story_id)
    queued_version = int(queued_bp.get("version") or 0)
    queued_bible_signature = _bible_signature(queued_bible)
    _INFLIGHT.add(story_id)

    from app.core.background import spawn
    from app.services.task_manager import TaskManager

    tm = TaskManager()
    task_id = tm.create_task(
        "story_bootstrap",
        metadata={"story_id": story_id, "steps": ["blueprint_full", "craft_materials", "complete_chapters", "graph_seed", "outline_sync"]},
        user_id=str(user_id),
    )

    async def _run() -> None:
        # 关键失败才阻断自动开写；可选资产（材料/图谱种子/大纲树/后续章纲）
        # 失败只进 warnings —— 书已经能写第 1 章，不该因为配角资产没生成就卡住。
        critical_failures: list[str] = []
        warnings: list[str] = []
        from app.services.usage_tracker import UsageScope, usage_scope_ctx

        usage_token = usage_scope_ctx.set(UsageScope(story_id=story_id, purpose="bootstrap"))
        try:
            from app.core.database import SessionLocal
            from app.exceptions import Conflict
            material_bible: dict = {}
            material_volumes: list[dict] = []
            plan_superseded = False
            plan_version = 0
            bible_signature = queued_bible_signature

            # 1) 完整蓝图：**由策划案确定性转换，零 LLM**（幂等：已有章纲则跳过）
            #
            # 2026-09-22 砍掉了一次重复生成。此前这里无论有没有策划案，都再调一次
            # LLM「把素材重新整理成蓝图」——那次调用的 schema 里也有 characters_state，
            # 于是它自己给角色起名，与策划案的人名打架（实测同一本书里出现
            # 陆沉/韩江/林深三个名字，写手拿着冲突名单只能自己编）。
            # 现在：策划案（圣经 + 卷章大纲）只生成一次，蓝图由它确定性派生；
            # 只有「连策划案都没有」时才退回三源合一的 LLM 生成。
            try:
                from app.services.blueprint_service import (
                    blueprint_from_materials,
                    get_story_blueprint,
                    save_story_blueprint,
                )

                with SessionLocal() as db:
                    bp = get_story_blueprint(db, story_id)
                    already_full = _blueprint_has_chapters(bp)
                    plan_version = int((bp or {}).get("version") or 0)
                    material_bible = get_story_bible(db, story_id) or {}
                    story_row = db.get(Story, story_id)
                    story_genre = (story_row.genre or "") if story_row else ""
                material_volumes = _material_volumes_from_blueprint(bp)
                bible_signature = _bible_signature(material_bible)
                if (plan_version != queued_version and plan_signature(bp) != plan_signature(queued_bp)
                        or bible_signature != queued_bible_signature):
                    plan_superseded = True
                    warnings.append("作者已修改规划，旧建书输入的自动补全已跳过")
                # 命名护栏与「要不要重跑蓝图」无关：向导建的书蓝图在请求内就已
                # 确定性派生好（already_full=True，本步直接跳过），名单照样要查。
                warnings.extend(detect_name_conflicts(bp))
                if plan_superseded:
                    logger.info("story_bootstrap: 建书后规划已更新 story=%s，旧输入跳过", story_id)
                elif already_full:
                    logger.info("story_bootstrap: story %s 已有首批章纲，跳过从零规划", story_id)
                else:
                    tm.update_task(task_id, message="正在整理创作蓝图…", progress=20)
                    full: dict | None = None
                    generated_bible: dict = {}

                    if material_bible or material_volumes:
                        # 计划内：入口已给策划案（向导 / 一句话 / 市场 / 导入）
                        full = blueprint_from_materials(
                            material_bible or None, material_volumes, [],
                            length_type=length_type or "long",
                            target_words=_bible_target_words(material_bible),
                            genre=story_genre,
                        )
                        logger.info(
                            "story_bootstrap: story %s 蓝图由策划案派生（零 LLM）", story_id,
                        )
                    else:
                        # 计划外：书只有书名/题材（POST /stories 直建）→ 先跑**一次**
                        # 策划生成，再走同一条确定性转换；素材实在为空才退回三源合一。
                        brief = _story_brief(story_id)
                        if brief:
                            logger.info("story_bootstrap: story %s 用作品自身信息生成策划案", story_id)
                            bible_gen, vols_gen = await _plan_from_brief(brief, cfg)
                            with SessionLocal() as db:
                                current_bible = get_story_bible(db, story_id)
                            if (
                                _bible_signature(current_bible) != bible_signature
                                or _story_brief(story_id) != brief
                            ):
                                plan_superseded = True
                                warnings.append("作者已修改建书资料，过期的自动策划已跳过")
                            elif bible_gen or vols_gen:
                                from app.services.creation_contract import attach_creation_contract
                                from app.services.creation_profiles import PROFILES

                                generated_bible = attach_creation_contract(
                                    bible_gen or {},
                                    vols_gen,
                                    profile=PROFILES.get(length_type or "long") or PROFILES["long"],
                                )
                                full = blueprint_from_materials(
                                    generated_bible or None, vols_gen, [],
                                    length_type=length_type or "long",
                                    target_words=_bible_target_words(generated_bible),
                                    genre=story_genre,
                                )
                    if full is not None and not _blueprint_has_chapters(full):
                        full = None
                    if full is None and not plan_superseded:
                        logger.info("story_bootstrap: story %s 策划案无可用章纲，改用三源合一补全", story_id)
                        from app.services.blueprint_service import generate_blueprint

                        with SessionLocal() as _bdb:
                            full = await generate_blueprint(_bdb, story_id, cfg, length_type or "long")
                    if full:
                        try:
                            with SessionLocal() as db:
                                if generated_bible:
                                    # 第0章 CAS 先锁 Story 再锁规划行；本事务也按同一
                                    # 顺序，避免「蓝图锁 → 新圣经 FK」与种图互等死锁。
                                    db.query(Story.id).filter(Story.id == story_id).with_for_update().one()
                                if _bible_signature(get_story_bible(db, story_id)) != bible_signature:
                                    raise Conflict("故事圣经已更新，过期的自动策划已跳过")
                                plan_version = save_story_blueprint(
                                    db, story_id, full, base_version=plan_version,
                                )
                                # 必须在 CAS 后、事务提交前校验。作者若在模型等待期间改了
                                # 蓝图，版本冲突优先，不应把旧候选的质量问题算作任务失败。
                                if not _blueprint_has_chapters(full):
                                    raise BadRequest("自动规划未生成可用章纲，请在任务中心重试或手动补齐")
                                if length_type == "long":
                                    first_chapters = [ch for vol in _material_volumes_from_blueprint(full)
                                                      for ch in vol["chapters"]][:10]
                                    if len(first_chapters) < 10 or any(
                                        not ch["name"].strip() or not ch["summary"].strip()
                                        for ch in first_chapters
                                    ):
                                        raise BadRequest("长篇自动规划未生成前10章完整章纲，请在任务中心重试或手动补齐")
                                    covered = 0
                                    for act in full.get("acts") or []:
                                        for volume in act.get("volumes") or []:
                                            chapters = volume.get("chapters") or []
                                            if covered < 10 and chapters and not str(volume.get("goal") or "").strip():
                                                raise BadRequest("长篇自动规划缺少前10章所在卷的卷目标，请补齐后再写")
                                            covered += len(chapters)
                                if generated_bible:
                                    _save_story_bible(db, story_id, generated_bible)
                                db.commit()
                        except Conflict:
                            plan_superseded = True
                            material_bible, material_volumes = {}, []
                            warnings.append("作者已修改蓝图，过期的自动策划及后续材料已跳过")
                            logger.info("story_bootstrap: 作者蓝图优先 story=%s", story_id)
                        else:
                            with SessionLocal() as db:
                                saved_bp = get_story_blueprint(db, story_id)
                                material_bible = get_story_bible(db, story_id) or {}
                            bp = saved_bp
                            material_volumes = _material_volumes_from_blueprint(saved_bp)
                            bible_signature = _bible_signature(material_bible)
                            warnings.extend(detect_name_conflicts(full))
            except Exception as exc:  # noqa: BLE001 关键步骤：没有可用蓝图就无法写第 1 章
                critical_failures.append(f"完整蓝图: {exc}")
                logger.warning("story_bootstrap 完整蓝图失败 story=%s: %s", story_id, exc)

            # 先定策划案再补 DNA/节拍：直建书入口原先先用**书名**生成材料，
            # 另一次模型调用才生成圣经/章纲，导致角色姓名和题材两套互相打架。
            # 已有材料由 helper 幂等跳过；策划失败时不凭书名硬编一套。
            try:
                if not plan_superseded and not material_bible and not material_volumes:
                    with SessionLocal() as db:
                        material_bible = get_story_bible(db, story_id) or {}
                if plan_superseded:
                    logger.info("story_bootstrap: 作者已更新蓝图，跳过旧策划材料 story=%s", story_id)
                elif material_bible or material_volumes:
                    tm.update_task(task_id, message="正在生成创作材料（角色DNA / 情绪节拍表）…", progress=40)
                    current = await _complete_craft_materials(
                        story_id, user_id, cfg, material_bible, material_volumes,
                        expected_blueprint_version=plan_version,
                        expected_bible_signature=bible_signature,
                        expected_plan_signature=plan_signature(bp),
                        warnings=warnings,
                    )
                    if current is False:
                        plan_superseded = True
                        warnings.append("作者已修改蓝图，过期的自动创作材料与设定种图已跳过")
                else:
                    logger.info("story_bootstrap: story %s 无可靠策划素材，跳过创作材料", story_id)
            except Exception as exc:  # noqa: BLE001 可降级：材料缺失不阻断写作
                warnings.append(f"创作材料未生成（可稍后重试）: {exc}")
                logger.warning("story_bootstrap 创作材料失败 story=%s: %s", story_id, exc)

            # 2) 卷纲/章纲补全（addon 自身只补缺失卷，天然幂等）
            if not plan_superseded:
                try:
                    from app.services.blueprint_service_addon import complete_missing_chapters

                    tm.update_task(task_id, message="正在补全卷纲与章纲…", progress=55)
                    with SessionLocal() as db:
                        current_plan = get_story_blueprint(db, story_id)
                        current_version = int((current_plan or {}).get("version") or 0)
                        if current_version != plan_version:
                            if plan_signature(current_plan) != plan_signature(bp):
                                raise Conflict("章纲已有修改，请按最新规划重新补齐")
                            plan_version = current_version
                        if _bible_signature(get_story_bible(db, story_id)) != bible_signature:
                            raise Conflict("设定已有修改，请按最新规划重新补齐")
                        completed = await complete_missing_chapters(
                            db, story_id, cfg, expected_version=plan_version,
                        )
                        db.commit()
                        # 补章自身更新了创作契约，以刚提交的版本继续种图。
                        if (completed or {}).get("_debug", {}).get("filled"):
                            material_bible = get_story_bible(db, story_id) or {}
                            bible_signature = _bible_signature(material_bible)
                    plan_version = int((completed or {}).get("version") or plan_version)
                    bp = completed or bp
                    spec = (bp or {}).get("spec") or {}
                    if length_type == "short" and spec.get("total_chapters"):
                        planned = sum(bool(c.get("summary")) for vol in _material_volumes_from_blueprint(bp)
                                      for c in vol["chapters"])
                        if planned < int(spec["total_chapters"]):
                            warnings.append(f"目标 {spec['total_chapters']} 章，当前仅有 {planned} 份可用章纲，缺失部分待补齐")
                except Conflict:
                    plan_superseded = True
                    warnings.append("作者已修改蓝图，过期的自动章纲与设定种图已跳过")
                except Exception as exc:  # noqa: BLE001 可降级：只影响后续章纲，不影响第 1 章
                    warnings.append(f"卷纲/章纲未补全（不影响已规划章节）: {exc}")
                    logger.warning("story_bootstrap 卷章补全失败 story=%s: %s", story_id, exc)

            # 3) 图谱种子：使用最终策划圣经（含直建书后台生成的圣经），
            # 写为第 0 章设定事实；失败不阻断，世界观页仍可用圣经兜底。
            if material_bible and not plan_superseded:
                try:
                    with SessionLocal() as db:
                        current_bp = get_story_blueprint(db, story_id) or {}
                        current_bible = get_story_bible(db, story_id)
                    if (
                        (int(current_bp.get("version") or 0) != plan_version and plan_signature(current_bp) != plan_signature(bp))
                        or _bible_signature(current_bible) != bible_signature
                    ):
                        warnings.append("作者已修改规划，过期的设定种图已跳过")
                        plan_superseded = True
                    else:
                        plan_version = int(current_bp.get("version") or 0)
                        tm.update_task(task_id, message="正在写入世界观图谱…", progress=85)
                        from app.core.analysis_engine import ensure_analysis_engine_importable

                        ensure_analysis_engine_importable()
                        from src.services.graph_seed import seed_bible_to_graph

                        await seed_bible_to_graph(
                            str(story_id), material_bible,
                            expected_blueprint_version=plan_version,
                            expected_bible_signature=bible_signature,
                        )
                except Exception as exc:  # noqa: BLE001 可降级：世界观页仍可用圣经兜底
                    warnings.append(f"世界观图谱种子未写入（可手动同步）: {exc}")
                    logger.warning("story_bootstrap 图谱种子失败 story=%s: %s", story_id, exc)

            # 4) 反向补齐大纲树（plots）：**只在 plots 为空时**做。
            #
            # 蓝图是后台补全会扩写的（完整蓝图 / 卷章补全能把规划铺到后续卷），
            # 而作者在大纲编辑器里看的是 story.plots —— 此前两边独立生长、从不碰面。
            # 实测《长生医武诀》：写了 35 章、蓝图有 100 章规划，而 plots 是 **NULL**
            #（作者打开大纲编辑器看到空白；AI 的「看大纲」工具也一直回「还没有大纲」）。
            #
            # 只在为空时做：plots 一旦有内容就是作者亲手编辑过的，反向覆盖会抹掉改动。
            try:
                from app.services.blueprint_service import sync_outline_from_blueprint

                with SessionLocal() as db:
                    if sync_outline_from_blueprint(db, story_id):
                        logger.info("story_bootstrap: story %s 的大纲树已从蓝图补齐", story_id)
            except Exception as exc:  # noqa: BLE001 可降级：plots 缺失不阻断其他步骤
                warnings.append(f"大纲树未补齐（可从蓝图重新同步）: {exc}")
                logger.warning("story_bootstrap 大纲树补齐失败 story=%s: %s", story_id, exc)

            if critical_failures:
                # 只有关键步骤失败才把任务判死；可选资产失败不阻断自动开写。
                tm.fail_task(task_id, "；".join(critical_failures + warnings))
            else:
                result: dict = {"story_id": story_id}
                warnings = list(dict.fromkeys(w for w in warnings if w))
                if warnings:
                    # 书是好的、可以开写，但作者需要看到哪些资产没生成 —— 挂任务信息与结果
                    text = "；".join(warnings)
                    tm.update_task(task_id, message=f"规划提醒：{text}"[:200])
                    result["warnings"] = warnings
                    logger.info("story_bootstrap: story %s 规划提醒：%s", story_id, text)
                tm.complete_task(task_id, result=result)
        finally:
            usage_scope_ctx.reset(usage_token)
            _INFLIGHT.discard(story_id)

    spawn(_run(), name=f"story-bootstrap-{story_id}")
    return task_id


def resume_interrupted_bootstrap(limit: int = 3) -> list[int]:
    """重启后重排被进程杀死的建书补全（任务协程不会跨进程存活）。

    只认 `RECOVER_ERROR` 的 story_bootstrap 任务：那是启动回收刚刚改判的
    「协程已不存在」，不是内容/配置失败。各步骤本身幂等（蓝图有章纲就跳、
    材料已有就跳），重排一次不会重复产出，也不会覆盖作者已改的规划。
    每次启动最多重排 limit 本，避免重启风暴同时打满模型额度。
    """
    from app.core.database import SessionLocal
    from app.services.task_manager import RECOVER_ERROR, TaskManager, TaskStatus
    from shared.models.story import Story
    from shared.models.user import User

    latest: dict[int, Any] = {}
    for task in TaskManager().list_tasks("story_bootstrap", limit=1000):
        story_id = (task.metadata or {}).get("story_id")
        if not isinstance(story_id, int):
            continue
        previous = latest.get(story_id)
        if previous is None or task.created_at > previous.created_at:
            latest[story_id] = task

    resumed: list[int] = []
    for story_id, task in sorted(latest.items(), key=lambda item: item[1].created_at, reverse=True):
        if len(resumed) >= limit:
            break
        if task.status != TaskStatus.FAILED or task.error != RECOVER_ERROR:
            continue
        try:
            with SessionLocal() as db:
                story = db.get(Story, story_id)
                if story is None:
                    continue
                user = db.get(User, int(task.user_id))
                if user is None:
                    continue
                from app.deps import get_text_config_for_task
                from app.models.task_model import TASK_AGENT

                cfg = get_text_config_for_task(user, db, TASK_AGENT)
                spawn_post_bootstrap(
                    story_id, user.id, cfg,
                    bible=None, bp_volumes=[], length_type=story.length_type or "long",
                )
            resumed.append(story_id)
            logger.warning("story_bootstrap: 重启后重排中断补全 story=%s", story_id)
        except Exception as exc:  # noqa: BLE001 单本失败不影响启动
            logger.warning("story_bootstrap: 重启重排失败 story=%s: %s", story_id, exc)
    return resumed


async def _complete_craft_materials(
    story_id: int, user_id: int, cfg: Any, bible: dict, outline: list[dict],
    *, expected_blueprint_version: int | None = None,
    expected_bible_signature: str | None = None,
    expected_plan_signature: str | None = None,
    warnings: list[str] | None = None,
) -> bool:
    """只补缺失的 DNA/节拍；输入必须来自已确定的策划材料。"""
    from app.core.database import SessionLocal
    from app.models.analysis_result import AnalysisResult
    from app.models.craft_doc import CraftDoc
    from app.services.blueprint_service._store import BLUEPRINT_TYPE
    from app.services.craft_material_generator import generate_craft_materials
    from sqlalchemy.exc import IntegrityError
    from shared.models.story import Story

    with SessionLocal() as db:
        story = db.get(Story, story_id)
        if story is None:
            return False
        title = story.title or ""
        if expected_blueprint_version is not None and expected_plan_signature is None:
            from app.services.blueprint_service import get_story_blueprint

            initial_bp = get_story_blueprint(db, story_id)
            if int((initial_bp or {}).get("version") or 0) != expected_blueprint_version:
                return False
            expected_plan_signature = plan_signature(initial_bp)
        initial = {
            row.kind: (row.id, row.content or "")
            for row in db.query(CraftDoc).filter(
                CraftDoc.story_id == story_id,
                CraftDoc.kind.in_(("dna", "beats")),
            ).all()
        }
    missing = [kind for kind in ("dna", "beats") if not initial.get(kind, (0, ""))[1].strip()]
    if not missing:
        logger.info("story_bootstrap: story %s 创作材料已齐备，跳过", story_id)
        return True

    material_errors: list[str] = []
    generated = await generate_craft_materials(
        cfg, title=title, bible=bible, outline=outline, errors=material_errors,
    )
    if warnings is not None and material_errors:
        warnings.extend(material_errors)
    with SessionLocal() as db:
        if expected_blueprint_version is not None:
            blueprint_row = (
                db.query(AnalysisResult)
                .filter(
                    AnalysisResult.story_id == story_id,
                    AnalysisResult.analysis_type == BLUEPRINT_TYPE,
                )
                .order_by(AnalysisResult.id.desc())
                .with_for_update()
                .first()
            )
            current_version = int((json.loads(blueprint_row.payload) or {}).get("version") or 0) if blueprint_row else 0
            if current_version != expected_blueprint_version and (
                not blueprint_row or plan_signature(json.loads(blueprint_row.payload)) != expected_plan_signature
            ):
                logger.info("story_bootstrap: 蓝图已更新，跳过过期创作材料 story=%s", story_id)
                return False
        if expected_bible_signature is not None:
            bible_row = (
                db.query(AnalysisResult)
                .filter(
                    AnalysisResult.story_id == story_id,
                    AnalysisResult.analysis_type == "story_bible",
                )
                .order_by(AnalysisResult.id.desc())
                .with_for_update()
                .first()
            )
            current_bible = json.loads(bible_row.payload) if bible_row else {}
            if _bible_signature(current_bible) != expected_bible_signature:
                logger.info("story_bootstrap: 圣经已更新，跳过过期创作材料 story=%s", story_id)
                return False
        for kind, label in (("dna", "角色DNA档案"), ("beats", "情绪节拍表")):
            if kind not in missing:
                continue
            content = (generated.get(kind) or "").strip()
            if not content:
                continue
            row = (
                db.query(CraftDoc)
                .filter(CraftDoc.story_id == story_id, CraftDoc.kind == kind)
                .populate_existing()
                .with_for_update()
                .first()
            )
            if row:
                if (row.id, row.content or "") != initial.get(kind):
                    # 模型等待期间作者编辑或新建了材料；迟到结果不能覆盖作者稿。
                    continue
                row.content = content
                row.title = label
            else:
                if kind in initial:
                    continue  # 原行被删除；尊重作者操作，不把它重新生成回来。
                try:
                    with db.begin_nested():
                        db.add(CraftDoc(
                            user_id=user_id, story_id=story_id, kind=kind, title=label, content=content,
                        ))
                        db.flush()
                except IntegrityError:
                    # 另一事务刚插入同 kind；唯一约束仲裁，保留先落库的内容。
                    if db.query(CraftDoc.id).filter(
                        CraftDoc.story_id == story_id, CraftDoc.kind == kind,
                    ).first() is None:
                        raise
        db.commit()
    return True


async def _plan_from_brief(brief: str, cfg) -> tuple[dict, list[dict]]:
    """用向导同款策划器，从「书名/题材/标签」出一份策划案 → (bible, 卷章大纲)。

    复用 app.routers.ai 的 gen-outline 系统提示词，保证与「一句话创作」同一口径；
    任何失败返回 ({}, [])，由调用方退回骨架蓝图，绝不抛给任务。

    返回卷章结构（不是文本）——**同一份策划案直接转蓝图**，中间不再让第二次 LLM
    重写一遍（重写是书名/人名分裂的病根，见 spawn_post_bootstrap 第 1 步注释）。
    """
    try:
        from app.services.text_model import stream_with_system

        from app.routers.ai import _GEN_OUTLINE_SYSTEM

        chunks = [
            c
            async for c in stream_with_system(
                [{"role": "user", "content": brief}],
                cfg,
                system_prompt=_GEN_OUTLINE_SYSTEM,
                max_tokens=8192,
                disable_reasoning=True,
            )
        ]
        raw = "".join(chunks).strip()
        data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        if not isinstance(data, dict):
            return {}, []
        bible = data.get("bible") or {}
        if not isinstance(bible, dict):
            bible = {}
        style_note = str(data.get("style_note") or "").strip()
        if style_note and not bible.get("style_notes"):
            # 文风一句话也进圣经：blueprint_from_materials 会把它转成「创作纪律」
            bible["style_notes"] = style_note
        vols: list[dict] = []
        index = 0
        for v in data.get("outline") or []:
            if not isinstance(v, dict):
                continue
            chapters = []
            for ch in v.get("chapters") or []:
                if not isinstance(ch, dict):
                    continue
                index += 1
                chapters.append({
                    "number": index,
                    "name": (ch.get("name") or f"第{index}章").strip(),
                    "summary": (ch.get("summary") or "").strip(),
                })
            vol = {k: v.get(k) for k in ("goal", "climax", "opponents", "cost", "next_entry") if v.get(k)}
            vol["volume"] = str(v.get("volume") or "").strip() or f"第{len(vols) + 1}卷"
            vol["chapters"] = chapters
            vols.append(vol)
        if not any(vol["chapters"] for vol in vols):
            return {}, []
        first_chapters = [ch for vol in vols for ch in vol["chapters"]][:10]
        if "篇幅：长篇" in brief and (len(first_chapters) < 10 or any(
            not ch["name"] or not ch["summary"] for ch in first_chapters
        )):
            return {}, []
        if "篇幅：长篇" in brief:
            covered = 0
            for vol in vols:
                if covered < 10 and vol["chapters"] and not str(vol.get("goal") or "").strip():
                    return {}, []
                covered += len(vol["chapters"])
        return bible, vols
    except Exception as exc:  # noqa: BLE001 规划失败不致命：退回骨架
        logger.warning("story_bootstrap: 策划案生成失败：%s", exc)
        return {}, []


def _story_brief(story_id: int) -> str:
    """作品自身信息 → 策划输入（作者简介 + 书名/题材/时空/标签等）。"""
    from app.core.database import SessionLocal
    from shared.models.story import Story as _Story

    try:
        with SessionLocal() as db:
            st = db.get(_Story, story_id)
            if st is None:
                return ""
            tags = [
                str(p.get("text"))
                for p in (st.plots or [])
                if isinstance(p, dict) and p.get("text")
            ]
            length = {
                "short": "短篇",
                "medium": "中篇",
                "script": "短剧",
            }.get(st.length_type or "long", "长篇")
            description = (st.description or "").strip()
            return "\n".join(
                x for x in [
                    f"书名：{st.title}",
                    f"故事简介：{description}" if description else "",
                    f"题材：{st.genre or '未指定'}",
                    f"时空：{st.era or '未指定'}",
                    f"读者：{st.audience or '全频'}",
                    f"视角：{st.perspective or '第三人称'}",
                    f"标签：{'、'.join(tags) if tags else '无'}",
                    f"篇幅：{length}",
                ] if x
            )
    except Exception as exc:  # noqa: BLE001 取不到就走三源合一，不阻断
        logger.debug("story_bootstrap: 取作品简介失败 story=%s: %s", story_id, exc)
        return ""


def _bible_target_words(bible: dict | None) -> int | None:
    """圣经里的每章目标字数（前端「每章 X 字」写进 bible.word_count）。"""
    wc = (bible or {}).get("word_count")
    if isinstance(wc, (int, float)) and wc > 0:
        return int(wc)
    return None


def _blueprint_has_chapters(bp: dict | None) -> bool:
    """蓝图是否已有可用章纲（幂等判据）。

    旧判据是「篇级 line 非空」——那是蓝图 LLM 的产物；现在蓝图由策划案确定性
    派生，line 只在策划案给了卷目标时才有，于是旧判据会让「已完整则跳过」永久
    失效、每次重试/重启都白跑一遍。章纲才是真正要保的东西。
    """
    for act in (bp or {}).get("acts") or []:
        if not isinstance(act, dict):
            continue
        for vol in act.get("volumes") or []:
            if isinstance(vol, dict) and (vol.get("chapters") or []):
                return True
        if (act.get("chapters") or []):
            return True
    return False


def _material_volumes_from_blueprint(bp: dict | None) -> list[dict]:
    """Use the persisted blueprint's chapter plan as craft-generation input."""
    volumes: list[dict] = []
    for act in (bp or {}).get("acts") or []:
        if not isinstance(act, dict):
            continue
        parts = [act] if act.get("chapters") and bp.get("length_type") != "long" else act.get("volumes") or [act]
        for vol in parts:
            if not isinstance(vol, dict):
                continue
            volumes.append({
                "volume_id": vol.get("volume_id") or act.get("volume_id"),
                "volume": str(vol.get("name") or act.get("name") or ""),
                "chapters": [
                    {
                        "chapter_id": ch.get("chapter_id"),
                        "name": str(ch.get("name") or ""),
                        "summary": str(ch.get("summary") or ch.get("story") or ""),
                        "beat_ids": ch.get("beat_ids") or [],
                    }
                    for ch in (vol.get("chapters") or [])
                    if isinstance(ch, dict)
                ],
            })
    return volumes


def _bible_signature(bible: dict | None) -> str:
    return json.dumps(bible or {}, ensure_ascii=False, sort_keys=True)


def detect_name_conflicts(bp: dict | None) -> list[str]:
    """命名护栏：只报告名单缺失或完全重名等可确认的问题。

    共享姓氏不是姓名冲突的证据：兄妹、家族人物都可能合理同姓。
    """
    names = [
        str(c.get("name") or "").strip()
        for c in (bp or {}).get("characters_state") or []
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    ]
    warnings: list[str] = []
    if not names:
        # 还没规划（空壳蓝图）不算问题；有计划却没人物卡才是 —— 写手只能自己编名字
        if _blueprint_has_chapters(bp):
            warnings.append("蓝图里没有任何角色名，写手会自己编人名——请补人物卡后重跑规划")
        return warnings
    seen: set[str] = set()
    for n in names:
        if n in seen:
            warnings.append(f"角色名「{n}」在人物名单里重复出现，请确认是否为同一人")
        seen.add(n)
    return warnings



def _save_story_bible(db: Session, story_id: int, bible: dict) -> None:
    """把策划圣经加入蓝图保存的同一事务，避免半新半旧的规划。"""
    import json as _json

    from app.models.analysis_result import AnalysisResult

    db.add(
        AnalysisResult(
            story_id=story_id,
            analysis_type="story_bible",
            summary=str(bible.get("premise") or bible.get("genre") or "建书策划案")[:200],
            payload=_json.dumps(bible, ensure_ascii=False),
            findings_count=len(bible.get("supporting_cast") or []),
        )
    )
