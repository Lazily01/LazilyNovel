"""文体策略：write_chapter 的编排骨架统一，差异只在「规划/生成/质检/修订」。"""
from __future__ import annotations
import asyncio
import re
from typing import Any
from app.exceptions import AppError, BadRequest, UpstreamError

from pydantic_ai import RunContext
from shared.text_stats import count_content_words
from app.services.chapter_text import count_draft_words

from app.core.logging import get_logger
from app.services.usage_tracker import UsageScope, usage_scope_ctx

from ..anchors import _bible_platform, _bible_word_count
from ..deps import _ConvDeps
from ..textutils import _content_to_html, _html_to_text
from ._beats import _get_or_generate_beats
from ._commit import _after_write_sync, _commit_chapter_html
from ._context import _prior_item_evidence, _world_rule_evidence

logger = get_logger("services.conversation_tools.writing")


def _dialogue_polish_hint(dlg_detail: str, *, current_words: int, target: int | None) -> str:
    """按对话占比越界方向生成微修指引，避免偏高时反向要求加对白。"""
    dlg_nums = re.findall(r"(\d+(?:\.\d+)?)%", dlg_detail or "")
    actual_pct = float(dlg_nums[0]) if len(dlg_nums) >= 3 else None
    hi_pct = float(dlg_nums[2]) if len(dlg_nums) >= 3 else None
    if actual_pct is not None and hi_pct is not None and actual_pct > hi_pct:
        return (
            " 检查意见里对话占比高于声线要求：从正文选 2-3 段可压缩的纯寒暄/重复对白，"
            "改成简洁的动作描写或叙述推进（保留原有事件与信息，不新增剧情，"
            "每段尽量与原段等长），把对话占比降回要求区间。"
        )
    headroom = max(0, (target + 200) - current_words) if target else 999
    length_guard = (
        f"当前距字数上限仅剩 {headroom} 字，改写时每段基本与原段等长、避免大幅增字；"
        if target and headroom < 120
        else "每段最多比原段长 40 字，"
    )
    return (
        " 检查意见里对话占比低于声线要求：从正文选 2-4 段纯叙述/转述/心理描写，"
        "改写成两个人物有来有回的直接对话（带引号，保留原有事件与信息，不新增剧情，"
        f"{length_guard}把对话占比补进要求区间；不得用旁白概括替代对白。"
    )


def _human_style_note(metrics: dict) -> str:
    """只对明显失衡的节奏给一句人话参考，不拿死阈值吓唬作者。"""
    parts: list[str] = []
    if metrics.get("dialogue_pct", 100) < 15:
        parts.append(f"本章对话较少（{metrics.get('dialogue_pct', 0)}%）")
    if metrics.get("avg_sentence", 0) > 24:
        parts.append(f"偏多长句（平均 {metrics.get('avg_sentence', 0)} 字）")
    if metrics.get("avg_paragraph", 0) > 75:
        parts.append("部分段落较密")
    if metrics.get("body_feeling", 0) > 3:
        parts.append("生理反应描写略密")
    return "；节奏参考：" + "，".join(parts) if parts else ""


class _ProseMode:
    """小说文体（长篇/短篇）：节拍卡两段式 → 小说机械质量门 → 定向修订一次。"""

    unit = "章"

    def matches(self, story) -> bool:
        return story is None or (story.length_type or "long") != "script"

    async def _draft(
        self,
        ctx: RunContext[_ConvDeps],
        cfg,
        chapter_number: int,
        info: dict,
        title: str,
        guidance: str,
    ) -> dict:
        """阶段 1：节拍卡 → 交付契约 → 流式写正文（质量门统一放到下一阶段）。"""
        from app.services import chapter_run
        from app.services.chapter_writer import stream_chapter_body
        from app.services.mode_rules import get_mode_rules, is_literary_platform

        _run = chapter_run.start_run(
            ctx.deps.story_id, chapter_number, intent="write",
            canon_version=info.get("canon_version"),
        )
        ctx.deps.chapter_run_id = _run["run_id"]
        chapter_run.record_stage(_run["run_id"], "run", "started")

        # 成本可视化：标记后续所有 LLM 调用归属于本章（用途先按「写」，自动修订处再收窄）
        usage_scope_ctx.set(
            UsageScope(
                story_id=ctx.deps.story_id,
                chapter_number=chapter_number,
                purpose="draft",
            )
        )
        platform = await _bible_platform(ctx.deps.story_id)

        # 两段式写作：先立节拍卡（时间/人物信息权限/道具状态/因果链锁定），
        # 再照着卡流式写正文——治"章内自相矛盾"的结构性方案。
        beats = await _get_or_generate_beats(
            ctx, cfg,
            chapter_number=chapter_number,
            info=info,
            guidance=guidance,
        )

        # 交付契约：节拍卡就绪后补上「章末钩子」项，然后把清单注入写手提示词 ——
        # 写手一开始就知道这章要交什么（此前钩子/禁止提前/出场纪律只写在后半段锚点里，
        # 且从不在写后被核对）。
        from app.services.chapter_contract import (
            render_for_writer,
            with_beats,
        )

        contract = with_beats(info["contract"], beats) if info.get("contract") else None
        contract_block = render_for_writer(contract) if contract else ""
        target = info["target_words"] if "target_words" in info else await _bible_word_count(ctx.deps.story_id)

        draft_kwargs = dict(
            chapter_title=title,
            contract_block=contract_block,
            chapter_summary=info["summary"],
            style_note=info["style_note"],
            style_profile=info["style_profile"],
            style_layer=info["style_layer"],
            style_baseline=info.get("style_baseline", ""),
            style_reference=info.get("style_reference", ""),
            prev_ending=info["prev_ending"],
            prev_source_excerpt=info.get("prev_source_excerpt") or "",
            author_request=(getattr(ctx.deps, "user_message", "") or "").strip(),
            guidance=guidance,
            genre=info["genre"],
            audience=info["audience"],
            anchors=info["anchors"],
            beats=beats,
            is_first_chapter=(chapter_number == 1),
            mode_rules=get_mode_rules(platform),
            literary=is_literary_platform(platform),
            target_words=target,
            contract=contract,
            on_chunk=ctx.deps.progress,
            protagonist_name=info.get("protagonist_name", ""),
            # 本层自带 best-of-2 机械修订闭环（下方），关闭 writer 内质量门防双重修订烧 token
            run_quality_gate=False,
        )
        body = await stream_chapter_body(cfg, **draft_kwargs)
        body = (body or "").strip()
        if len(body) < 200:
            raise RuntimeError("章节写作失败：生成内容过短")

        # 2026-11-12 对抗评审结论：整章文风候选重写弊大于利，已删除（实测会把字数顶爆被拒收）。
        chapter_run.record_stage(_run["run_id"], "draft", "ok", {"chars": len(body)})
        return {
            "run_id": _run["run_id"],
            "beats": beats,
            "contract": contract,
            "target": target,
            "body": body,
        }

    async def _quality_pass(
        self,
        ctx: RunContext[_ConvDeps],
        cfg,
        chapter_number: int,
        info: dict,
        title: str,
        body: str,
        *,
        contract,
        target: int | None,
        beats,
        run_id: str,
    ) -> dict:
        """阶段 2：确定性修复 → 质量评估 → 可选局部抛光 / 一轮定向修订。"""
        from app.services import chapter_run
        from app.services.chapter_contract import word_range_bounds
        from app.services.chapter_quality import severity_rank
        from app.services.chapter_quality_controller import (
            QualityPolicy,
            objective_slop_items,
            should_repair,
        )
        from app.services.chapter_quality_pipeline import (
            normalize_body_for_quality,
            previous_texts_from_info,
            repairable_failures,
            repair_chapter_once,
            slop_repair_hints,
        )
        from app.services.chapter_tier_b import ChapterBudget

        quality_policy = QualityPolicy.auto_chapter()
        budget = ChapterBudget(run_id=ctx.deps.chapter_run_id)
        hero = info["protagonist_name"]
        _quote_corner = info.get("quote_prefer_corner")
        previous_texts = previous_texts_from_info(info)

        # ── 零成本确定性修复 + 跨章评估（与直连质量门共用 chapter_quality_pipeline）──
        normalized = normalize_body_for_quality(
            body,
            contract=contract,
            hero=hero,
            quote_prefer_corner=_quote_corner,
            include_canon_fix=True,
            previous_texts=previous_texts,
        )
        fixed = normalized.fixed
        body = normalized.body
        best_snapshot = normalized.snapshot
        cross_repeats = list(normalized.cross_repeats)
        items1 = list(best_snapshot.items)
        verdict1 = list(best_snapshot.contract_results)
        best_items = items1
        rank1 = severity_rank(items1)
        quality_note = ""
        rounds = 0
        accepted = False
        accept_reason = ""
        trace_meta: dict[str, Any] = {}
        if cross_repeats:
            quality_note = f"；与前文重复句 {len(cross_repeats)} 处"
        counts = fixed.counts
        if counts.get("brick"):
            quality_note += f"；已自动整理 {counts['brick']} 处过长段落分段"
        if counts.get("mobile"):
            quality_note += f"；已按手机阅读拆出 {counts['mobile']} 段短段"
        if counts.get("dash"):
            quality_note += f"；已折叠 {counts['dash']} 处叙述破折号"
        for note in fixed.notes:
            quality_note += f"；{note}"
        base_note = quality_note
        chapter_run.record_stage(
            run_id,
            "deterministic",
            "fixed" if fixed.changed else "clean",
            len([r for r in (verdict1 or []) if not r.ok]),
        )

        if items1:
            worth, why = should_repair(best_snapshot)
            failures = repairable_failures(best_snapshot, limit=6)
            current_words = count_draft_words(body)
            underlength = bool(
                target
                and current_words < word_range_bounds(target)[0]
                and any(item.code == "length" for item in items1)
            )
            if not worth:
                slop_items = objective_slop_items(best_snapshot) if why == "no-issue" else ()
                dialogue_failures = (
                    [str(result.detail) for result in best_snapshot.contract_results
                     if result.item_id == "style_dialogue_ratio" and not result.ok]
                    if why == "no-issue" else []
                )
                if (slop_items or dialogue_failures) and budget.take_repair():
                    rounds = 1
                    slop_failures = slop_repair_hints(body, slop_items, limit=6)
                    polish_extra = (
                        "只清理标出的 AI 痕迹词句、同句/相邻段同事件复述、过密比喻或超长砖头段；"
                        "复述只保留信息更全的一次，不改剧情事实与事件顺序。比喻超限时：把至少一半的"
                        "「像/好像/仿佛/如同/宛如」明喻改写成直接动作、物件或声音描写（不是只删掉「像」字）；"
                        "模板词换成具体动作，高频副词（猛地/轻轻/似乎/明显）能删就删。必须逐项清理本次"
                        "检查意见里的全部命中句/词（模板词、段首那字、连…都/也、不是A是B、没有A没有B、"
                        "重复时间量词、明喻），不是只修一项就交差；处理完自查命中词句都已消失或低于阈值。"
                        "且不得新增任何新的质量项（模板词/身体反应/顿号三连/重复时间量词/相邻段同事件复述）。"
                    )
                    if dialogue_failures:
                        polish_extra += _dialogue_polish_hint(
                            dialogue_failures[0], current_words=current_words, target=target,
                        )
                    outcome = await repair_chapter_once(
                        cfg,
                        body,
                        best_snapshot,
                        contract=contract,
                        hero=hero,
                        target=target,
                        chapter_title=title,
                        failures=[*slop_failures, *dialogue_failures[:1]],
                        style_baseline=info.get("style_baseline", ""),
                        style_layer=(info.get("style_layer") or info.get("style_profile")
                                     or info.get("style_note") or ""),
                        continuity_context=info.get("anchors", ""),
                        author_request=str(getattr(ctx.deps, "user_message", "") or ""),
                        previous_texts=previous_texts,
                        quote_prefer_corner=_quote_corner,
                        policy=quality_policy,
                        judge="polish",
                        extra_instruction=polish_extra,
                        max_failures=6,
                    )
                    accept_reason = outcome.reason
                    trace_meta = {
                        "repair_kind": outcome.repair_kind,
                        "judge": "polish",
                        "repair_error": outcome.error,
                        "before_words": outcome.before_words,
                        "candidate_words": outcome.candidate_words,
                        "regressions": list((outcome.decision.regressions if outcome.decision else ())[:6]),
                        "preserved_ratio": round(outcome.decision.preserved_ratio, 3) if outcome.decision else None,
                        "style_drift": (
                            round(outcome.decision.style_drift, 3)
                            if outcome.decision and outcome.decision.style_drift is not None else None
                        ),
                        "candidate_failures": (
                            [str(i.message)[:100] for i in outcome.candidate_snapshot.items[:6]]
                            if outcome.candidate_snapshot and not outcome.accepted else []
                        ),
                    }
                    if outcome.accepted:
                        body = outcome.body
                        best_snapshot = outcome.snapshot
                        best_items = list(best_snapshot.items)
                        accepted = True
                        quality_note = base_note + f"；已应用局部微修 {outcome.repair_units} 处"
                    else:
                        logger.info(
                            "局部去 AI 微修未采纳 story=%s ch=%s kind=%s reason=%s regressions=%s signals=%d",
                            ctx.deps.story_id, chapter_number, outcome.repair_kind,
                            outcome.reason, trace_meta["regressions"], len(items1),
                        )
                else:
                    logger.debug(
                        "机械/文风信号未触发自动微修 story=%s ch=%s why=%s count=%d",
                        ctx.deps.story_id, chapter_number, why, len(items1),
                    )
            elif underlength and not quality_policy.allows_append(current_words, target):
                quality_note = base_note + (
                    f"；当前 {current_words} 字，缺口超过目标 35%，"
                    "未强行补字，已保留草稿交你决定"
                )
            elif not budget.take_repair():
                if any(item.severity == "hard" for item in best_items):
                    quality_note = base_note + "；部分客观问题未自动改完，可手动微调或点「修这一章」"
            else:
                rounds = 1
                repair_kind = "定向补写" if underlength else "段落补丁"
                outcome = await repair_chapter_once(
                    cfg,
                    body,
                    best_snapshot,
                    contract=contract,
                    hero=hero,
                    target=target,
                    chapter_title=title,
                    chapter_summary=info.get("summary", ""),
                    failures=failures,
                    beats=beats,
                    style_note=info.get("style_note", ""),
                    style_profile=info.get("style_profile", ""),
                    style_layer=info.get("style_layer", ""),
                    style_baseline=info.get("style_baseline", ""),
                    continuity_context=info.get("anchors", ""),
                    author_request=str(getattr(ctx.deps, "user_message", "") or ""),
                    previous_texts=previous_texts,
                    quote_prefer_corner=_quote_corner,
                    policy=quality_policy,
                    judge="auto",
                    underlength=underlength,
                    needed_words=max(100, target - current_words) if underlength and target else None,
                    extra_instruction=f"只修复本章问题，保留章纲的核心事件：{info.get('summary', '')}",
                    max_failures=8,
                )
                accept_reason = outcome.reason
                trace_meta = {
                    "repair_kind": outcome.repair_kind,
                    "judge": "auto",
                    "repair_error": outcome.error,
                    "before_words": outcome.before_words,
                    "candidate_words": outcome.candidate_words,
                    "regressions": list((outcome.decision.regressions if outcome.decision else ())[:6]),
                    "preserved_ratio": round(outcome.decision.preserved_ratio, 3) if outcome.decision else None,
                    "style_drift": (
                        round(outcome.decision.style_drift, 3)
                        if outcome.decision and outcome.decision.style_drift is not None else None
                    ),
                    "candidate_failures": (
                        [str(i.message)[:100] for i in outcome.candidate_snapshot.items[:6]]
                        if outcome.candidate_snapshot and not outcome.accepted else []
                    ),
                }
                if outcome.error or (not outcome.changed and outcome.decision is None):
                    quality_note = base_note + (
                        f"；机械自检发现 {len(items1)} 处问题；{repair_kind}"
                        f"{'失败' if outcome.error else '没有产生变化'}，已保留原稿"
                    )
                elif outcome.accepted:
                    body = outcome.body
                    best_snapshot = outcome.snapshot
                    best_items = list(best_snapshot.items)
                    accepted = True
                    preserved = outcome.decision.preserved_ratio if outcome.decision else 1.0
                    quality_note = base_note + (
                        f"；机械自检 {len(items1)} 处（硬伤 {rank1[0]}），"
                        f"{repair_kind} {outcome.repair_units}{'字' if underlength else '处'}后剩 {len(best_items)} 处"
                        f"（{accept_reason}，保留段落 {preserved:.0%}）"
                    )
                else:
                    regressions = "、".join(
                        (outcome.decision.regressions if outcome.decision else ())[:4]
                    )
                    quality_note = base_note + (
                        f"；{repair_kind}被回归验收拒绝（{outcome.reason}"
                        + (f"：{regressions}" if regressions else "")
                        + "），已保留原稿"
                    )
            # 修订轨迹落库（B3）：触发原因 + 每轮结果，离线诊断失败类用
            try:
                from app.services.revise_trace import append_revise_trace

                append_revise_trace(
                    kind="pipeline", story_id=ctx.deps.story_id, chapter=chapter_number,
                    failures_first=[str(i.message)[:120] for i in items1[:8]],
                    rounds=rounds,
                    failures_best=len(best_items),
                    drift_rejected=None,
                    accepted=accepted,
                    accept_reason=accept_reason,
                    severity_first={"hard": rank1[0], "style": rank1[1]},
                    severity_best={"hard": severity_rank(best_items)[0], "style": severity_rank(best_items)[1]},
                    **trace_meta,
                )
            except Exception:  # noqa: BLE001 账本失败不影响写作
                pass
        chapter_run.record_stage(
            run_id, "repair", "accepted" if accepted else "kept-draft",
            {"attempts": rounds, "reason": accept_reason, "note": quality_note, **trace_meta},
        )
        # 作者可见的剩余文风项：无论修复是否被接受都要报告残余项，不能静默吞掉
        # （历史上回执只说「已写完 X 字」，而模板词/比喻/跨章重复等问题内部 trace 有记录却不说）。
        if best_items:
            # 只提示高信号的模板词/比喻/对话等风格项；词面覆盖率、伏笔词面等启发式
            # 契约信号不进作者回执（它们误报多，已有单独复核口径）。
            heuristic_codes = {
                r.item_id for r in best_snapshot.contract_results if r.severity == "style"
            }
            style_left = [
                item for item in best_items
                if item.severity != "hard" and item.code not in heuristic_codes
            ]
            if style_left and "文风待改" not in quality_note:
                summary = "；".join(str(item.message)[:28] for item in style_left[:2])
                quality_note += f"；文风待改 {len(style_left)} 项：{summary}"
        return {
            "body": body,
            "quality_note": quality_note,
            "rounds": rounds,
            "accepted": accepted,
            "best_snapshot": best_snapshot,
            "best_items": best_items,
            "budget": budget,
        }

    async def _semantic_pass(
        self,
        ctx: RunContext[_ConvDeps],
        chapter_number: int,
        info: dict,
        title: str,
        body: str,
        quality_note: str,
        *,
        guidance: str,
        hard_failed: int,
        budget,
        run_id: str,
    ) -> tuple[str, str]:
        """阶段 3：按风险触发的 LLM 一致性检查（只给待复核报告，不自动改正文）。"""
        from app.services import chapter_run
        from app.services.chapter_tier_b import author_asked_for_check, semantic_check_reason

        _tier_b_state = "skipped"
        _anchors_text = str(info.get("anchors") or "")
        _custody_risk = (
            "离手】" in _anchors_text
            or "当前在" in _anchors_text
            or "已毁坏/封禁/停运" in _anchors_text
            or "已交还" in _anchors_text
        )
        _chapter_topic = f"{title}\n{info.get('summary', '')}"
        _info_risk = any(
            kw in _chapter_topic
            for kw in ("对峙", "摊牌", "质问", "揭露", "密室", "审讯", "试探", "逼问", "暗格", "暗号")
        )
        _tier_b_reason = semantic_check_reason(
            chapter_number=chapter_number,
            hard_failed=hard_failed,
            key_chapters=info.get("key_chapters") or (),
            author_requested=(author_asked_for_check(guidance)
                or author_asked_for_check(getattr(ctx.deps, "user_message", ""))),
            has_custody_risk=_custody_risk,
            has_info_risk=_info_risk,
        )
        if not budget.can_check():
            logger.debug("语义检查额度已用满 story=%s ch=%s", ctx.deps.story_id, chapter_number)
        elif _tier_b_reason is None:
            logger.debug("语义检查按风险跳过 story=%s ch=%s", ctx.deps.story_id, chapter_number)
        else:
            try:
                from src.services.consistency_service import (
                    check_chapter_consistency,
                    load_world_state,
                )

                budget.take_check()
                _ws = await load_world_state(
                    str(ctx.deps.story_id), chapter_end=chapter_number - 1, focus_text=body,
                )
                previous_source = info.get("prev_source_excerpt") or info.get("prev_ending") or ""
                if previous_source:
                    _ws = (
                        f"【第{chapter_number - 1}章已保存原文（版本{info.get('prev_content_version', '未知')}）】\n"
                        "核对承接时间、信息权限、伤情及物证。变化须有合理经过；引用/猜测不提升为已验证事实。\n"
                        + previous_source + "\n\n【提取记忆与设定】\n" + _ws
                    )
                _ws += await _prior_item_evidence(ctx.deps.story_id, chapter_number, body)
                _raw_rules = _world_rule_evidence(ctx.deps.story_id)
                if _raw_rules:
                    from app.services.planning_guard import filter_rule_by_chapter

                    _rule_lines = [
                        (f"- {filter_rule_by_chapter(ln[2:], chapter_number)}"
                         if ln.startswith("- ") else ln)
                        for ln in _raw_rules.splitlines()
                    ]
                    _ws += "\n".join(ln for ln in _rule_lines if ln and ln != "- ")
                # 查错的钱单独记「查」：否则它混进「写」，作者会以为正文越写越贵。
                from app.services.usage_tracker import usage_purpose

                with usage_purpose("check"):
                    findings = await check_chapter_consistency(body, _ws)
                _tier_b_state = "completed"
                confirmed = [f for f in findings if f.get("status") == "confirmed"]
                uncertain = [f for f in findings if f.get("status") != "confirmed"]
                if not confirmed and not uncertain:
                    logger.debug(
                        "语义检查未检出疑似矛盾 story=%s ch=%s trigger=%s",
                        ctx.deps.story_id, chapter_number, _tier_b_reason,
                    )
                if confirmed:
                    examples = "；".join(
                        f"{str(f.get('sentence') or '')[:45]}：{str(f.get('issue') or '')[:75]}"
                        for f in confirmed[:3]
                    )
                    quality_note += (
                        f"；语义检查确认 {len(confirmed)} 处高置信矛盾，"
                        f"未自动修改正文，请核对：{examples}"
                    )
                if uncertain:
                    examples = "；".join(
                        f"{str(f.get('sentence') or '')[:45]}：{str(f.get('verification_note') or f.get('issue') or '')[:75]}"
                        for f in uncertain[:3]
                    )
                    quality_note += (
                        f"；另有 {len(uncertain)} 处疑似前后不一致，建议对照原文核对：{examples}"
                    )
            except Exception as exc:  # noqa: BLE001 检查失败不阻塞写作
                _tier_b_state = "failed"
                logger.warning("流水线一致性检查跳过/失败: %s", exc)
                quality_note += "；语义检查失败，未完成逻辑核对，请稍后单独重试"
        chapter_run.record_stage(run_id, "semantic", _tier_b_state, _tier_b_reason)
        return _tier_b_state, quality_note

    async def _final_chapter_pass(
        self,
        ctx: RunContext[_ConvDeps],
        cfg,
        chapter_number: int,
        info: dict,
        body: str,
    ) -> tuple[str, str]:
        """阶段 5：终章只读审查（最多两次短模型调用）；返回 (回执尾注, quality_note 追加)。"""
        if not (info.get("leaf_texts") and chapter_number == len(info["leaf_texts"])):
            return "", ""
        from app.models.task_model import TASK_CHECK
        from app.services.final_chapter_review import review_final_chapter
        from app.services.usage_tracker import usage_purpose

        try:
            # 包含传输重试的总上限；可选审稿不能把正文提交拖上数分钟。
            async with asyncio.timeout(90):
                with usage_purpose("check"):
                    final_review = await review_final_chapter(
                        info.get("summary") or "", body, ctx.deps.cfg_for(TASK_CHECK) or cfg,
                        premise=getattr(info.get("story"), "description", "") or "",
                    )
            final_chapter_note = (
                "；终章目标有原文证据（仍待人工复核），全书闭环待核"
                if final_review.confirmed else "；终章目标未证实/待修订，全书闭环待核"
            )
            return final_chapter_note, f"；{final_review.receipt()}"
        except Exception as exc:  # noqa: BLE001 审查失败不丢稿，也不能冒充通过
            logger.warning("终章目标审查失败 story=%s ch=%s: %s", ctx.deps.story_id, chapter_number, exc or type(exc).__name__)
            return "；终章目标未证实/待复核（审查失败），全书闭环待核", ""

    async def write(
        self,
        ctx: RunContext[_ConvDeps],
        cfg,
        chapter_number: int,
        info: dict,
        title: str,
        guidance: str,
    ) -> str:
        from app.services import chapter_run, memory_facts
        from app.services.chapter_contract import summarize as summarize_contract
        from app.services.chapter_quality import severity_rank
        from app.services.chapter_quality_pipeline import (
            evaluate_with_continuity,
            previous_texts_from_info,
        )

        draft = await self._draft(ctx, cfg, chapter_number, info, title, guidance)
        run_id = draft["run_id"]
        beats = draft["beats"]
        contract = draft["contract"]
        target = draft["target"]

        quality = await self._quality_pass(
            ctx, cfg, chapter_number, info, title, draft["body"],
            contract=contract, target=target, beats=beats, run_id=run_id,
        )
        body = quality["body"]
        quality_note = quality["quality_note"]
        rounds = quality["rounds"]
        best_items = quality["best_items"]
        best_snapshot = quality["best_snapshot"]
        budget = quality["budget"]

        from ._guard import _author_write_intent, _hard_length_gate

        # 内置修订也算进本轮修订预算：agent 拿到「已写完」回执后不能再自动补修两轮。
        # 但作者同一轮明确要求改稿时不占用他的额度——作者主权不能被自动打磨吃掉。
        _author_draft, _author_edit, _author_targets = _author_write_intent(
            str(getattr(ctx.deps, "user_message", "") or "")
        )
        if not _author_edit:
            ctx.deps.turn_revises_used = int(getattr(ctx.deps, "turn_revises_used", 0)) + rounds

        _hard_length_gate(ctx.deps, chapter_number, body, target)
        unresolved_hard = [item for item in best_items if item.severity == "hard" and item.code != "length"]
        if unresolved_hard:
            reason = "；".join(item.message for item in unresolved_hard[:3])
            ctx.deps.turn_retained_drafts[chapter_number] = body
            ctx.deps.turn_draft_reasons[chapter_number] = reason
            from app.exceptions import BadRequest

            raise BadRequest(f"第{chapter_number}章设定硬约束未通过，已保留草稿，未写入正文：{reason}")

        # ── 架构收口（2026-09-22）：LLM 一致性检查收进流水线 ──
        _hard_left = severity_rank(best_items)[0]
        _tier_b_state, quality_note = await self._semantic_pass(
            ctx, chapter_number, info, title, body, quality_note,
            guidance=guidance, hard_failed=_hard_left, budget=budget, run_id=run_id,
        )

        # 交付验收（零 LLM）：契约逐条核对 —— 字数/章纲事件/伏笔/主角名/钩子/出场/
        # 禁止提前/视角。此前这些散在三处，现在与统一质量控制器共用同一份清单。
        # Tier B 可能已替换正文；必须对最终入库稿重算，不能汇报初稿的旧判定。
        final_snapshot, _ = evaluate_with_continuity(
            body,
            contract=contract,
            hero=info["protagonist_name"],
            previous_texts=previous_texts_from_info(info),
        )
        best_items = list(final_snapshot.items)
        best_verdict = list(final_snapshot.contract_results)
        contract_summary = summarize_contract(best_verdict) if best_verdict else None
        if contract_summary and not contract_summary["ok"]:
            hard = [item["detail"] for item in contract_summary["failed"] if item["severity"] == "hard"]
            style = [item["detail"] for item in contract_summary["failed"] if item["severity"] == "style"]
            if hard:
                quality_note += f"；交付清单硬性未达标 {len(hard)} 项（{'；'.join(hard[:3])}）"
            if style:
                logger.debug("启发式契约提示（仅作日志不打扰作者）story=%s ch=%s: %s",
                             ctx.deps.story_id, chapter_number, style[:3])
        if any(item.severity == "hard" for item in best_items) and not budget.can_repair():
            quality_note += "；仍有客观硬伤未自动改完，可手动调整或点「修这一章」"

        final_chapter_note, final_note = await self._final_chapter_pass(
            ctx, cfg, chapter_number, info, body,
        )
        quality_note += final_note

        chapter_html = _content_to_html(body)
        try:
            _commit_chapter_html(
                ctx, chapter_number, chapter_html,
                expected_content_version=info["content_version"], unit=self.unit, title=title,
                expected_previous_content_version=info.get("prev_content_version"),
            )
        except AppError as exc:
            ctx.deps.turn_retained_drafts[chapter_number] = body
            ctx.deps.turn_draft_reasons[chapter_number] = str(exc)
            raise
        # 只有语义检查「失败」才允许 agent 再补一次；按风险跳过也算流水线已做决定，
        # 不再让 agent 用 check_chapter 把跳过变成额外的一次 LLM 检查。
        if _tier_b_state in ("completed", "skipped"):
            checked = getattr(ctx.deps, "turn_builtin_checked_content", None)
            if checked is None:
                checked = {}
                ctx.deps.turn_builtin_checked_content = checked
            checked[(ctx.deps.story_id, chapter_number)] = chapter_html
        _after_write_sync(ctx, chapter_number, kind="chapter")
        chapter_run.record_stage(run_id, "commit", "ok")
        chapter_run.finish_run(run_id, "succeeded")
        # 收工信号：正文已落库，本轮不该再有工具调用（实测可省两轮往返 ≈ 26 秒）。
        style_note = _human_style_note(best_snapshot.metrics)
        sync_msg = memory_facts.sync_receipt_message(
            ctx.deps.story_id, auto_sync=ctx.deps.auto_sync, panel=True,
        )
        return (
            f"已写完第{chapter_number}{self.unit}《{title}》（{count_content_words(chapter_html)} 字"
            f"{final_chapter_note}{quality_note}{style_note}）。{sync_msg}"
            "\n\n[内部回执指令] 这是落库回执，不含最终正文；不要根据章纲或节拍卡推测已写情节、时间线、道具去向或伏笔。"
            "直接按回执确认完成及未达标项，不要再调用工具；若作者明确要求内容摘要，须先读取入库正文再概述。"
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
        from app.services.chapter_writer import _style_layer_prompt

        from app.core.database import SessionLocal

        # 成本可视化：标记后续所有 LLM 调用归属于本集（用途先按「写」）
        usage_scope_ctx.set(
            UsageScope(
                story_id=ctx.deps.story_id,
                chapter_number=chapter_number,
                purpose="draft",
            )
        )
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
                    prev_ending = _html_to_text(prev.novel_content or "")
        anchors = await _build_writing_anchors_text(
            ctx.deps.story_id,
            str(ep_current.get("synopsis") or ""),
            prev_ending[-600:],
            lead_names[0] if lead_names else "",
            chapter_number,
        )

        if prev_ending:
            from app.services.script_writer import episode_handoff

            anchors += "\n" + episode_handoff(prev_ending, outline)

        def on_delta(delta: str) -> None:
            if ctx.deps.progress:
                ctx.deps.progress(delta)

        try:
            script_guidance = guidance
            style_block = _style_layer_prompt(
                info.get("style_layer") or info.get("style_profile") or info.get("style_note") or "",
            )
            if style_block:
                script_guidance = f"{guidance}\n\n{style_block}".strip()
            body, report, revised = await generate_episode_with_quality(
                cfg, outline, chapter_number, script_guidance, on_delta=on_delta, anchors=anchors,
            )
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

        from app.services import script_quality, script_writer as _sw

        body = script_quality.polish_episode_beats(body or "")
        report = script_quality.validate_episode_text(
            body,
            minutes_per_episode=_sw.episode_minutes(outline),
            speakers=_sw._speakers(outline),
        )
        if len(body) < 60:
            ctx.deps.turn_retained_drafts[chapter_number] = body
            ctx.deps.turn_draft_reasons[chapter_number] = f"第{chapter_number}集生成内容过短，未写入稿纸，已保留草稿"
            raise UpstreamError("短剧写作失败：生成内容过短")

        gates = report.get("gates") or []
        passed = [g for g in gates if g.get("ok")]
        if len(passed) == len(gates) and gates:
            gate_note = f"；剧本质量门 {len(gates)}/{len(gates)} 通过"
        else:
            fails = [g for g in gates if not g.get("ok")]
            detail = "；".join(f"{g.get('name')}：{g.get('detail') or '不满足'}" for g in fails[:4])
            # 剧本时长/角色称谓等启发式质量项只作写前提示，不阻断已生成正文落库；
            # 避免群演称谓或括号标签把整集拦在稿纸外（稿纸 0 字）。
            gate_note = f"；剧本质量门 {len(passed)}/{len(gates)} 通过（提示：{detail}）"
        if revised:
            gate_note = "；初稿未过质量门，已自动定向修订一次" + gate_note

        from app.services.script_writer import script_text_to_html

        chapter_html = script_text_to_html(body)
        _commit_chapter_html(
            ctx, chapter_number, chapter_html,
            expected_content_version=info["content_version"], unit=self.unit,
        )
        from app.services import memory_facts

        _after_write_sync(ctx, chapter_number, kind="episode")
        return (f"已写完第{chapter_number}{self.unit}《{title}》（{count_content_words(chapter_html)} 字{gate_note}）。"
            + memory_facts.sync_receipt_message(
                ctx.deps.story_id, auto_sync=ctx.deps.auto_sync, panel=False,
            ))


_WRITE_MODES = (_ProseMode(), _ScriptMode())


def _mode_for(story) -> _ProseMode | _ScriptMode:
    for mode in _WRITE_MODES:
        if mode.matches(story):
            return mode
    return _WRITE_MODES[0]
