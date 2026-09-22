"""文体策略：write_chapter 的编排骨架统一，差异只在「规划/生成/质检/修订」。"""
from __future__ import annotations
from app.exceptions import BadRequest, UpstreamError

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.services.usage_tracker import UsageScope, usage_scope_ctx

from ..anchors import _bible_platform, _bible_word_count
from ..deps import _ConvDeps
from ..textutils import _content_to_html, _html_to_text
from ._beats import _get_or_generate_beats
from ._commit import _after_write_sync, _commit_chapter_html

logger = get_logger("services.conversation_tools.writing")

class _ProseMode:
    """小说文体（长篇/短篇）：节拍卡两段式 → 小说机械质量门 → 定向修订一次。"""

    unit = "章"

    def matches(self, story) -> bool:
        return story is None or (story.length_type or "long") != "script"

    async def write(
        self,
        ctx: RunContext[_ConvDeps],
        cfg,
        chapter_number: int,
        info: dict,
        title: str,
        guidance: str,
    ) -> str:
        from app.services.chapter_writer import stream_chapter_body
        from app.services.mode_rules import get_mode_rules, is_literary_platform

        # 成本可视化：标记后续所有 LLM 调用归属于本章
        usage_scope_ctx.set(UsageScope(story_id=ctx.deps.story_id, chapter_number=chapter_number))
        platform = await _bible_platform(ctx.deps.story_id)

        # 两段式写作：先立节拍卡（时间/人物信息权限/道具状态/因果链锁定），
        # 再照着卡流式写正文——治"章内自相矛盾"的结构性方案。
        beats = await _get_or_generate_beats(
            ctx, cfg,
            chapter_number=chapter_number,
            info=info,
            guidance=guidance,
        )

        body = await stream_chapter_body(
            cfg,
            chapter_title=title,
            chapter_summary=info["summary"],
            style_note=info["style_note"],
            style_profile=info["style_profile"],
            style_layer=info["style_layer"],
            prev_ending=info["prev_ending"],
            guidance=guidance,
            genre=info["genre"],
            audience=info["audience"],
            anchors=info["anchors"],
            beats=beats,
            is_first_chapter=(chapter_number == 1),
            mode_rules=get_mode_rules(platform),
            literary=is_literary_platform(platform),
            target_words=await _bible_word_count(ctx.deps.story_id),
            on_chunk=ctx.deps.progress,
            # 本层自带 best-of-2 机械修订闭环（下方），关闭 writer 内质量门防双重修订烧 token
            run_quality_gate=False,
        )
        body = (body or "").strip()
        if len(body) < 200:
            raise RuntimeError("章节写作失败：生成内容过短")

        # 一稿机械自检（零成本）→ best-of-N 定向修订闭环：
        # 最多自动修订 2 轮（代码级硬顶，防「修→检→再修」死循环）；
        # 每轮必须「按严重度真的更好」才推进，否则立即终止；永远采纳最好的那一稿
        # （best-of-N，修坏了自动回退）。
        #
        # 2026-09-23 重写（依据书 118 的 13 次真实修订调用）：
        # · 旧判据只数「问题条数」→ 修好字数但多一条 AI 味被判无改善而丢掉，
        #   修好一条 AI 味但字数仍超标却算改善照收（第 7 章 3354 字 vs 目标 2000
        #   就是这样入的库）；现在先比硬伤、再比表达层（chapter_quality.accept_revision）。
        # · 旧实现只要有问题就调一次修订（1 条破折号也调）→ 实测 9 章里 4 次白花
        #   约 25 秒且没带来改善；现在按门槛触发（有硬伤 / 表达层 ≥3 条）。
        # · 修订请求补上字数口径（此前修订者根本不知道目标字数）。
        # 触发/验收常量（2026-09-23 P0）。旧实现把「问题条数上限」写成 6 且只要有问题
        # 就修；现在「值不值得修」交给 should_attempt_revision（硬伤 / 表达层批量），
        # 这里只留每章最多几轮 + 一次修订最多带几条意见。
        _REVISE_MAX_ITEMS = 6    # 问题太多时一次定向修订修不干净，改为只报告
        _REVISE_MAX_ROUNDS = 2   # 每章最多两轮（进入循环才计）

        from app.services.chapter_quality import (
            TEMPLATE_PATTERN,
            accept_revision,
            check_chapter_quality_items,
            severity_rank,
            should_attempt_revision,
        )
        from app.services.chapter_writer import revise_chapter_body

        target = await _bible_word_count(ctx.deps.story_id)
        hero = info["protagonist_name"]
        _m1, items1 = check_chapter_quality_items(body, hero=hero, target=target)
        rank1 = severity_rank(items1)
        quality_note = ""
        drift_rejected: float | None = None  # 因文风漂移被拒的那次修订距离
        rounds = 0                           # 轨迹默认值（不触发修订时为 0）
        accepted = False                     # 是否真的采纳了修订稿（旧台账写死了 False）
        accept_reason = ""
        best_items = items1
        if items1:
            worth, why = should_attempt_revision(items1, max_items=_REVISE_MAX_ITEMS)
            if not worth:
                quality_note = (
                    f"；机械自检发现 {len(items1)} 处表达层痕迹（未达自动修订门槛，如实报告）"
                    if why == "below-threshold"
                    else f"；机械自检发现 {len(items1)} 处问题（超出定向修订上限，未自动修）"
                )
            else:
                best_body = body
                current_body, current_items = body, items1
                first_body = body  # 累计漂移的锚 = 初稿（此前只对上一稿比，改着改着离初稿多远无人知晓）
                while rounds < _REVISE_MAX_ROUNDS:
                    revised = await revise_chapter_body(
                        cfg,
                        current_body,
                        [i.message for i in current_items],
                        chapter_title=title,
                        style_baseline=info.get("style_baseline", ""),
                        target_words=target,
                    )
                    rounds += 1
                    if not revised or revised == current_body:
                        break  # 修订无变化：终止（防死循环）
                    _m2, items2 = check_chapter_quality_items(revised, hero=hero, target=target)
                    # 文风配对漂移：同一章「修订前→修订后」的指纹距离。
                    # 这是唯一能当硬门槛的口径（跨章比较会混入内容差异，无法区分
                    # 漂移与正常波动——实测人工章节自身对同一基准就有 0.08~0.24）。
                    # 阈值 0.18 来自 8 组真实修订实测（中位 0.051 / 最大 0.168）。
                    from app.services.style_baseline import (
                        REVISE_PAIR_DRIFT_LIMIT,
                        paired_drift,
                    )

                    drift = paired_drift(current_body, revised)
                    ok, reason = accept_revision(
                        cand_items=items2,
                        cur_items=current_items,
                        cand_template_count=len(TEMPLATE_PATTERN.findall(revised)),
                        cur_template_count=len(TEMPLATE_PATTERN.findall(current_body)),
                    )
                    drift_ok = drift is None or drift <= REVISE_PAIR_DRIFT_LIMIT
                    if ok and drift_ok:
                        current_body, current_items = revised, items2
                        if severity_rank(current_items) < severity_rank(best_items):
                            best_body, best_items = current_body, current_items
                            accepted, accept_reason = True, reason
                    else:
                        if ok and not drift_ok:
                            # 问题确实少了，但文风被改跑偏了 → 宁可保留原稿
                            drift_rejected = drift
                        break
                if best_body != body:
                    body = best_body
                    # 累计漂移：对初稿的距离。只可见不设闸 —— 跨版本阈值从未定标
                    # （配对阈值 0.18 只管相邻两稿），先让它被看见。
                    from app.services.style_baseline import paired_drift as _pd

                    _cum = _pd(first_body, body)
                    quality_note = (
                        f"；机械自检 {len(items1)} 处（硬伤 {rank1[0]}），"
                        f"自动修订 {rounds} 轮后剩 {len(best_items)} 处（{accept_reason}）"
                        + (f"，距初稿累计漂移 {_cum:.3f}" if _cum is not None else "")
                    )
                elif drift_rejected is not None:
                    quality_note = (
                        f"；机械自检 {len(items1)} 处问题，但自动修订把文风改跑偏了"
                        f"（配对距离 {drift_rejected:.3f} > 0.{int(REVISE_PAIR_DRIFT_LIMIT*1000):03d}），"
                        "已保留原稿并如实报告"
                    )
                else:
                    quality_note = (
                        f"；机械自检发现 {len(items1)} 处问题（自动修订未改善，保留原稿，问题如实报告）"
                    )
            # 修订轨迹落库（B3）：触发原因 + 每轮结果，离线诊断失败类用
            try:
                from app.services.revise_trace import append_revise_trace

                append_revise_trace(
                    kind="pipeline", story_id=ctx.deps.story_id, chapter=chapter_number,
                    failures_first=[str(i.message)[:120] for i in items1[:8]],
                    rounds=rounds,
                    failures_best=len(items1) if rounds == 0 else len(best_items),
                    drift_rejected=drift_rejected,
                    # 旧写法在 body = best_body 之后才比 → 恒 False（0/92 条为真，
                    # 台账因此回答不了「到底采纳了没有」）；这里用真实采纳标志。
                    accepted=accepted,
                    accept_reason=accept_reason,
                    severity_first={"hard": rank1[0], "style": rank1[1]},
                    severity_best={"hard": severity_rank(best_items)[0], "style": severity_rank(best_items)[1]},
                )
            except Exception:  # noqa: BLE001 账本失败不影响写作
                pass

        # ── 架构收口（2026-09-22）：LLM 一致性检查收进流水线 ──
        # 此前由 agent 每章调 check_chapter（+20~60s/章 + 一个往返）；现在分级：
        # 第 1 章与每 5 章（节奏节点）自动跑，发现问题用同一套修订闭环修一轮；
        # 其余章省掉。作者明确要求时仍可单独调 check_chapter。
        if chapter_number == 1 or chapter_number % 5 == 0:
            try:
                from src.services.consistency_service import (
                    check_chapter_consistency,
                    load_world_state,
                )

                _ws = await load_world_state(str(ctx.deps.story_id))
                findings = await check_chapter_consistency(body, _ws)
                _issues = [
                    str(f.get("issue") or f.get("description") or f)[:120]
                    for f in (findings or [])[:5]
                ]
                if _issues:
                    from app.services.chapter_writer import revise_chapter_body
                    from app.services.style_baseline import paired_drift

                    fixed = await revise_chapter_body(
                        cfg, body, [f"一致性：{x}" for x in _issues],
                        chapter_title=title,
                        style_baseline=info.get("style_baseline", ""),
                    )
                    _drift = paired_drift(body, fixed) if fixed else None
                    _ok = bool(fixed) and fixed != body and (
                        _drift is None or _drift <= 0.18
                    )
                    if _ok:
                        body = fixed
                    quality_note += (
                        f"；一致性检查 {len(findings)} 处"
                        + ("（已自动修订一轮）" if _ok else "（保留原稿，如实报告）")
                    )
                else:
                    quality_note += "；一致性检查通过"
            except Exception as exc:  # noqa: BLE001 检查失败不阻塞写作
                logger.warning("流水线一致性检查跳过/失败: %s", exc)

        # 连续性自检（零 LLM）：对照蓝图，本章该埋/该收的伏笔是否真的写了
        consistency_warnings: list[str] = []
        try:
            from app.core.database import SessionLocal
            from app.services import blueprint_service
            from app.services.blueprint_service import (
                check_chapter_consistency,
                check_chapter_names,
                check_chapter_story_adherence,
            )

            with SessionLocal() as _db:
                _bp = blueprint_service.get_story_blueprint(_db, ctx.deps.story_id)
            if _bp:
                consistency_warnings = check_chapter_consistency(body, _bp, chapter_number)
                consistency_warnings += check_chapter_story_adherence(body, _bp, chapter_number)
                consistency_warnings += check_chapter_names(body, _bp, chapter_number)
        except Exception as exc:  # noqa: BLE001 自检失败不阻塞写作
            logger.debug("连续性自检跳过: %s", exc)
        if consistency_warnings:
            quality_note += f"；蓝图对照：{'；'.join(consistency_warnings[:3])}"

        _commit_chapter_html(ctx, chapter_number, _content_to_html(body), unit=self.unit, title=title)
        _after_write_sync(ctx, chapter_number, kind="chapter")
        # 收工信号：正文已落库，本轮不该再有工具调用。
        # 2026-09-22 实测书 113：写完后模型又调 get_story_outline + 再写一次同章
        # （第二次被「同章只写一次」拦下），白白多两轮往返 ≈ 26 秒。
        # 系统提示词里说「不需要预先调工具」压不住，把这句话放在**它刚拿到结果的地方**才管用。
        return (
            f"已写完第{chapter_number}{self.unit}《{title}》（{len(body)} 字{quality_note}）。"
            "本章已完成，直接回复作者一句话即可，不要再调用任何工具。"
        )


class _ScriptMode:
    """短剧文体：五件套三栏 → 节拍流剧本题 → 剧本质量门 → 量化修复重试一次。"""

    unit = "集"

    def matches(self, story) -> bool:
        return story is not None and story.length_type == "script"

    async def write(
        self,
        ctx: RunContext[_ConvDeps],
        cfg,
        chapter_number: int,
        info: dict,
        title: str,
        guidance: str,
    ) -> str:
        from app.services.script_writer import (
            generate_episode_with_quality,
            load_script_outline,
        )

        from app.core.database import SessionLocal

        # 成本可视化：标记后续所有 LLM 调用归属于本集
        usage_scope_ctx.set(UsageScope(story_id=ctx.deps.story_id, chapter_number=chapter_number))
        with SessionLocal() as db:
            outline = load_script_outline(db, ctx.deps.story_id)
        if outline is None:
            raise RuntimeError("该短剧还没有骨架五件套，请先在「新建短剧」里生成大纲")
        if outline.get("pending"):
            raise RuntimeError("短剧骨架尚未生成完成，请先重新生成大纲")

        # ── 写前记忆锚点（与小说同源）：图谱角色规范名/未收伏笔/活跃冲突 + 前集结尾，
        #    防后集忘记前情（人设漂移/伏笔断线/细节对不上）。零 LLM 成本，空则静默。
        from ..anchors import _build_writing_anchors_text

        ep_items = outline.get("episodes") or []
        ep_current = ep_items[chapter_number - 1] if 0 < chapter_number <= len(ep_items) else {}
        lead_names = [
            str(c.get("name") or "").strip()
            for c in (outline.get("characters") or [])
            if c.get("tier") == "lead" and str(c.get("name") or "").strip()
        ]
        prev_ending = ""
        if chapter_number > 1:
            from shared.models.chapter import Chapter

            with SessionLocal() as db:
                prev = (
                    db.query(Chapter)
                    .filter(
                        Chapter.story_id == ctx.deps.story_id,
                        Chapter.chapter_number == chapter_number - 1,
                    )
                    .first()
                )
                if prev:
                    prev_ending = _html_to_text(prev.novel_content or "")[-600:]
        anchors = await _build_writing_anchors_text(
            ctx.deps.story_id,
            str(ep_current.get("synopsis") or ""),
            prev_ending,
            lead_names[0] if lead_names else "",
            chapter_number,
        )

        def on_delta(delta: str) -> None:
            if ctx.deps.progress:
                ctx.deps.progress(delta)

        try:
            body, report, revised = await generate_episode_with_quality(
                cfg, outline, chapter_number, guidance, on_delta=on_delta, anchors=anchors,
            )
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

        body = (body or "").strip()
        if len(body) < 60:
            raise UpstreamError("短剧写作失败：生成内容过短")

        gates = report.get("gates") or []
        passed = [g for g in gates if g.get("ok")]
        if len(passed) == len(gates) and gates:
            gate_note = f"；剧本质量门 {len(gates)}/{len(gates)} 通过"
        else:
            fails = [g for g in gates if not g.get("ok")]
            detail = "；".join(f"{g.get('name')}：{g.get('detail') or '不满足'}" for g in fails[:4])
            gate_note = f"；剧本质量门 {len(passed)}/{len(gates)} 通过（未过：{detail}），需要可让我重写本集"
        if revised:
            gate_note = "；初稿未过质量门，已自动定向修订一次" + gate_note

        _commit_chapter_html(ctx, chapter_number, _content_to_html(body), unit=self.unit)
        _after_write_sync(ctx, chapter_number, kind="episode")
        return f"已写完第{chapter_number}{self.unit}《{title}》（{len(body)} 字{gate_note}）。"


_WRITE_MODES = (_ProseMode(), _ScriptMode())


def _mode_for(story) -> _ProseMode | _ScriptMode:
    for mode in _WRITE_MODES:
        if mode.matches(story):
            return mode
    return _WRITE_MODES[0]

