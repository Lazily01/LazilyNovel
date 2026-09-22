"""统一建书管线（三入口共用）：同步落库 + 后台补全（任务可观测、步骤幂等）。

历史问题（2026-09 评审 P0/P1）：
- ai.py apply-outline 与 market.py 各自实现「落库 + 后台补全」，两份复制实现漂移；
- 后台补全用裸 spawn：失败仅写日志、任务中心不可见、重启即丢、不可重试。

本服务收敛为单一实现：
- create_story_from_outline()  同步落库：Story / 卷 / 首章 / 大纲树(story.plots) /
  圣经(AnalysisResult) / 蓝图骨架 / 确认表 / 角色DNA + 情绪节拍表(CraftDoc)
- spawn_post_bootstrap()        后台补全：完整蓝图(LLM) → 卷章补全(LLM) → 图谱种子，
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
    outline_vols: list[dict],
    bible: dict | None = None,
    dna: str = "",
    beats: str = "",
):
    """按大纲创建作品（Story + 卷 + 首章 + 圣经 + 蓝图骨架）。

    创作材料（角色DNA/情绪节拍表）**只在入口传了才落库**；没传则由
    spawn_post_bootstrap 的第 0 步后台补生成 —— 本函数不再跑任何 LLM
    （改因见下方「创作材料」段的注释：请求内跑 600s 的调用会被前端 60s 超时截断）。
    返回 (story, bp_volumes)；bp_volumes 传给后台补全做完整蓝图材料。
    事务边界：本函数末尾统一 commit（任一步异常由调用方 rollback）。
    """
    if not outline_vols:
        raise BadRequest("大纲不能为空")
    bible = bible or {}

    from shared.models.story import Volume as VolumeModel
    from app.services.outline_service import serialize_outline

    # 向导/入口传中文枚举，归一化为标准枚举值（与原 apply-outline 同策略）
    audience = {"男频": "male", "女频": "female", "全频": "all"}.get(
        (audience_raw or "").strip(), (audience_raw or "").strip()
    )
    length_type = "short" if "短" in (length_raw or "") else "long"

    # 文风一句话也进圣经：它是「创作纪律」，蓝图由圣经确定性派生时才带得上
    # （此前只写 story.style_constraint，蓝图 discipline 恒空 —— 写手每章读不到文风约束）。
    if (style_note or "").strip() and not bible.get("style_notes"):
        bible["style_notes"] = style_note.strip()

    story = Story(
        user_id=user.id,
        title=(title or "未命名故事").strip(),
        description=(premise or "").strip()[:500],
        genre=(genre or "其他").strip(),
        audience=audience,
        length_type=length_type,
        style_constraint=(
            json.dumps({"tone": (style_note or "").strip()}, ensure_ascii=False)
            if style_note else None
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
        v = VolumeModel(
            story_id=story.id,
            title=volume_title,
            volume_number=vi,
        )
        db.add(v)
        db.flush()
        vid = f"n_v{vi}"
        outline_nodes.append({"id": vid, "text": volume_title, "order": node_order, "parentId": None})
        node_order += 1
        bp_vol = {
            k: vol.get(k)
            for k in ("goal", "climax", "opponents", "cost", "theme", "next_entry")
            if vol.get(k)
        }
        bp_vol["volume"] = volume_title
        bp_vol["chapters"] = []
        bp_volumes.append(bp_vol)
        for ch in vol.get("chapters", []):
            chapter_index += 1
            from shared.models.chapter import Chapter as ChapterModel
            ch_name = (ch.get("name") or f"第{chapter_index}章").strip()
            ch_summary = (ch.get("summary") or "").strip()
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
                "id": f"n_v{vi}_c{chapter_index}",
                "text": f"{ch_name}：{ch_summary}" if ch_summary else ch_name,
                "order": node_order,
                "parentId": vid,
            })
            node_order += 1
            bp_vol["chapters"].append({"number": chapter_index, "name": ch_name, "summary": ch_summary})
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
    )
    bp["spec"]["total_chapters"] = chapter_index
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

    步骤：创作材料(LLM，仅缺失时) → 完整蓝图(LLM) → 卷纲/章纲补全(LLM) → 图谱种子(圣经→图谱)。
    任一步失败：任务标记 failed（任务中心可见），但后续步骤继续尝试。
    """
    if story_id in _INFLIGHT:
        logger.info("story_bootstrap: story %s 补全已在进行，跳过重复 spawn", story_id)
        return None
    _INFLIGHT.add(story_id)

    from app.core.background import spawn
    from app.services.task_manager import TaskManager

    tm = TaskManager()
    task_id = tm.create_task(
        "story_bootstrap",
        metadata={"story_id": story_id, "steps": ["craft_materials", "blueprint_full", "complete_chapters", "graph_seed", "outline_sync"]},
        user_id=str(user_id),
    )

    async def _run() -> None:
        failures: list[str] = []
        warnings: list[str] = []
        try:
            from app.core.database import SessionLocal

            # 0) 创作材料（角色DNA / 情绪节拍表）：入口没传时由这里补生成。
            #
            # ⚠️ 2026-09-17 从 create_story_from_outline 挪来（为什么挪见该函数的注释）：
            # 它原先在**建书请求内** await，单次 LLM timeout=600s，而前端默认请求超时只有 60s
            # → 前端断连报「创建失败」、后端继续跑完并建成书，用户重试就多出重复的书。
            # 放在第一步：写作锚点（anchors._build_craft_anchor）立刻要用 dna/beats，越早越好；
            # 本步幂等 —— 只补 content 为空的 kind，已齐备则直接跳过。
            try:
                from app.models.craft_doc import CraftDoc
                from app.services.craft_material_generator import generate_craft_materials
                from shared.models.story import Story

                with SessionLocal() as db:
                    story_row = db.get(Story, story_id)
                    title = (story_row.title if story_row else "") or ""
                    present = {
                        r.kind
                        for r in db.query(CraftDoc)
                        .filter(
                            CraftDoc.story_id == story_id,
                            CraftDoc.kind.in_(("dna", "beats")),
                        )
                        .all()
                        if (r.content or "").strip()
                    }
                missing = [k for k in ("dna", "beats") if k not in present]
                if not missing:
                    logger.info("story_bootstrap: story %s 创作材料已齐备，跳过", story_id)
                else:
                    tm.update_task(
                        task_id,
                        message="正在生成创作材料（角色DNA / 情绪节拍表）…",
                        progress=10,
                    )
                    gen = await generate_craft_materials(
                        cfg,
                        title=title,
                        bible=bible or {},
                        outline=bp_volumes,
                    )
                    with SessionLocal() as db:
                        for kind, label in (("dna", "角色DNA档案"), ("beats", "情绪节拍表")):
                            if kind not in missing:
                                continue
                            content = (gen.get(kind) or "").strip()
                            if not content:
                                continue
                            row = (
                                db.query(CraftDoc)
                                .filter(CraftDoc.story_id == story_id, CraftDoc.kind == kind)
                                .first()
                            )
                            if row:
                                row.content = content
                                row.title = label
                            else:
                                db.add(CraftDoc(
                                    user_id=user_id,
                                    story_id=story_id,
                                    kind=kind,
                                    title=label,
                                    content=content,
                                ))
                        db.commit()
            except Exception as exc:  # noqa: BLE001 可降级：材料缺失不阻断写作
                failures.append(f"创作材料: {exc}")
                logger.warning("story_bootstrap 创作材料失败 story=%s: %s", story_id, exc)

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
                # 命名护栏与「要不要重跑蓝图」无关：向导建的书蓝图在请求内就已
                # 确定性派生好（already_full=True，本步直接跳过），名单照样要查。
                warnings.extend(detect_name_conflicts(bp))
                if already_full:
                    logger.info("story_bootstrap: story %s 蓝图已完整，跳过", story_id)
                else:
                    tm.update_task(task_id, message="正在整理创作蓝图…", progress=20)
                    full: dict | None = None

                    if bible or bp_volumes:
                        # 计划内：入口已给策划案（向导 / 一句话 / 市场 / 导入）
                        full = blueprint_from_materials(
                            bible or None, bp_volumes, [],
                            length_type=length_type or "long",
                            target_words=_bible_target_words(bible),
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
                            if bible_gen or vols_gen:
                                full = blueprint_from_materials(
                                    bible_gen or None, vols_gen, [],
                                    length_type=length_type or "long",
                                    target_words=_bible_target_words(bible_gen),
                                )
                                if bible_gen:
                                    try:
                                        _save_story_bible(story_id, bible_gen)
                                    except Exception as exc:  # noqa: BLE001
                                        logger.debug("story_bootstrap: 圣经落库失败 story=%s: %s", story_id, exc)
                        if full is None:
                            logger.info("story_bootstrap: story %s 无素材，改用三源合一生成本蓝图", story_id)
                            from app.services.blueprint_service import generate_blueprint

                            with SessionLocal() as _bdb:
                                full = await generate_blueprint(_bdb, story_id, cfg, length_type or "long")
                    if full:
                        with SessionLocal() as db:
                            save_story_blueprint(db, story_id, full)
                            db.commit()
                        warnings.extend(detect_name_conflicts(full))
            except Exception as exc:  # noqa: BLE001 可降级：骨架蓝图仍可用
                failures.append(f"完整蓝图: {exc}")
                logger.warning("story_bootstrap 完整蓝图失败 story=%s: %s", story_id, exc)

            # 2) 卷纲/章纲补全（addon 自身只补缺失卷，天然幂等）
            try:
                from app.services.blueprint_service_addon import complete_missing_chapters

                tm.update_task(task_id, message="正在补全卷纲与章纲…", progress=55)
                with SessionLocal() as db:
                    await complete_missing_chapters(db, story_id, cfg)
                    db.commit()
            except Exception as exc:  # noqa: BLE001 可降级
                failures.append(f"卷章补全: {exc}")
                logger.warning("story_bootstrap 卷章补全失败 story=%s: %s", story_id, exc)

            # 3) 图谱种子：圣经 → 分析引擎图谱（失败不阻断，世界观页仍可用圣经兜底）
            if bible:
                try:
                    tm.update_task(task_id, message="正在写入世界观图谱…", progress=85)
                    from app.core.analysis_engine import ensure_analysis_engine_importable

                    ensure_analysis_engine_importable()
                    from src.services.graph_seed import seed_bible_to_graph

                    await seed_bible_to_graph(str(story_id), bible)
                except Exception as exc:  # noqa: BLE001 可降级
                    failures.append(f"图谱种子: {exc}")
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
                failures.append(f"大纲树补齐: {exc}")
                logger.warning("story_bootstrap 大纲树补齐失败 story=%s: %s", story_id, exc)

            if failures:
                # 补全可降级，但必须让失败可见（此前是纯静默）——标记任务失败
                tm.fail_task(task_id, "；".join(failures))
            else:
                result: dict = {"story_id": story_id}
                warnings = list(dict.fromkeys(w for w in warnings if w))
                if warnings:
                    # 命名提醒：书是好的（不算失败），但作者需要看到 —— 挂任务信息与结果
                    text = "；".join(warnings)
                    tm.update_task(task_id, message=f"命名提醒：{text}"[:200])
                    result["warnings"] = warnings
                    logger.info("story_bootstrap: story %s 命名提醒：%s", story_id, text)
                tm.complete_task(task_id, result=result)
        finally:
            _INFLIGHT.discard(story_id)

    spawn(_run(), name=f"story-bootstrap-{story_id}")
    return task_id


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
        bible = data.get("bible") or {}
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
        return bible, vols
    except Exception as exc:  # noqa: BLE001 规划失败不致命：退回骨架
        logger.warning("story_bootstrap: 策划案生成失败：%s", exc)
        return {}, []


def _story_brief(story_id: int) -> str:
    """作品自身信息 → 策划输入（书名/题材/时空/读者/视角/标签/篇幅）。"""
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
            length = "长篇" if (st.length_type or "long") == "long" else "短篇"
            return "\n".join(
                x for x in [
                    f"书名：{st.title}",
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
        if (act.get("line") or "").strip():
            return True
        for vol in act.get("volumes") or []:
            if isinstance(vol, dict) and (vol.get("chapters") or []):
                return True
        if (act.get("chapters") or []):
            return True
    return False


def detect_name_conflicts(bp: dict | None) -> list[str]:
    """命名护栏：蓝图里的人和主角名字打架时给出可读提醒（加进任务失败信息）。

    这次实测的病根是「两次生成各起一套名字」，已在结构上消除；这里守的是**残渣**
    —— 策划模型自己把主角名写岔（同一姓氏的两个名字，如主角「林深」而卷目标写
    「林墨」）。返回的每条都会进任务详情，作者不用翻日志就能看到。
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
    hero = names[0]
    clash = [
        n for n in names[1:]
        if n != hero and len(n) == len(hero) and n[0] == hero[0]
        and n[1:] != hero[1:]
    ]
    if clash:
        warnings.append(
            f"主角「{hero}」与其他角色名字高度相似（{'、'.join(clash[:3])}）"
            "——疑似策划时写岔，写手容易写混，建议改名区分"
        )
    return warnings



def _save_story_bible(story_id: int, bible: dict) -> None:
    """把策划案里的「故事圣经」落库（分析结果 story_bible）。"""
    import json as _json

    from app.core.database import SessionLocal
    from app.models.analysis_result import AnalysisResult

    with SessionLocal() as db:
        db.add(
            AnalysisResult(
                story_id=story_id,
                analysis_type="story_bible",
                summary=str(bible.get("premise") or bible.get("genre") or "建书策划案")[:200],
                payload=_json.dumps(bible, ensure_ascii=False),
                findings_count=len(bible.get("supporting_cast") or []),
            )
        )
        db.commit()
