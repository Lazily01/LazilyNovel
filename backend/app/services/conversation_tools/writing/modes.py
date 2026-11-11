"""文体策略：write_chapter 的编排骨架统一，差异只在「规划/生成/质检/修订」。"""
from __future__ import annotations
import asyncio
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


def _human_style_note(metrics: dict) -> str:
    """把机械指标翻成人话，供作者判断“像不像人写的”，不自动改稿。"""
    parts: list[str] = []
    if metrics.get("dialogue_pct", 100) < 20:
        parts.append(f"对话占比 {metrics.get('dialogue_pct', 0)}% 偏低（真人网文常见 28–38%）")
    if metrics.get("avg_sentence", 0) > 20:
        parts.append(f"平均句长 {metrics.get('avg_sentence', 0)} 字偏长（真人常见 8–13 字）")
    if metrics.get("avg_paragraph", 0) > 40:
        parts.append(f"段落中位 {metrics.get('avg_paragraph', 0)} 字偏长（真人常见 16–24 字）")
    if metrics.get("body_feeling", 0) > 1:
        parts.append(f"身体反应 {metrics.get('body_feeling', 0)} 次偏多")
    return "；文风体检：" + "；".join(parts) if parts else ""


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
            summarize as summarize_contract,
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
            # 本层自带 best-of-2 机械修订闭环（下方），关闭 writer 内质量门防双重修订烧 token
            run_quality_gate=False,
        )
        body = await stream_chapter_body(cfg, **draft_kwargs)
        body = (body or "").strip()
        if len(body) < 200:
            raise RuntimeError("章节写作失败：生成内容过短")

        # 文风候选重写：首稿对话/段落/身体反应明显偏离时，生成第二个整章候选，
        # 按 style_quality_score 择优；不是逐条补丁，不会把文字越改越平。
        if (info.get("style_profile") or info.get("style_note")) and target:
            from app.services.chapter_quality import (
                inspect_text,
                needs_style_retry,
                style_quality_score,
            )

            first_metrics = inspect_text(body, info.get("protagonist_name") or "")
            if needs_style_retry(first_metrics):
                from app.services.style_families import family_for_pack

                family = family_for_pack(info.get("style_pack_id") or "")
                vector = (family or {}).get("voice_vector") or {}
                dialogue_min = int(float((vector.get("dialogue_ratio") or [0.25])[0]) * 100)
                para_max = int((vector.get("paragraph_len_median") or [15, 30])[1])
                sentence_max = int((vector.get("avg_sentence_len") or [8, 15])[1])
                simile_max = float((vector.get("simile_per_1000") or [0, 1])[1])
                retry_note = (
                    (info.get("style_note") or "当前文风")
                    + f"【本次必须优先满足 voice_vector】对话占比 {dialogue_min}% 以上；"
                    + f"段落中位 {para_max} 字以内、单段不超过 80 字；平均句长 {sentence_max} 字以内；"
                    + f"比喻每千字不超过 {simile_max:g} 句；身体反应不超过 1 次。"
                    + "不要用旁白总结代替对话，不要把整章写成大段叙述。"
                )
                retry_kwargs = {**draft_kwargs, "style_note": retry_note, "on_chunk": None}
                retry_body = await stream_chapter_body(cfg, **retry_kwargs)
                retry_body = (retry_body or "").strip()
                if len(retry_body) >= 200:
                    retry_metrics = inspect_text(retry_body, info.get("protagonist_name") or "")
                    if style_quality_score(retry_metrics) > style_quality_score(first_metrics):
                        body = retry_body
                        chapter_run.record_stage(
                            _run["run_id"], "style_retry", "ok",
                            {"first": style_quality_score(first_metrics), "retry": style_quality_score(retry_metrics)},
                        )
        chapter_run.record_stage(_run["run_id"], "draft", "ok", {"chars": len(body)})

        # 质量判定统一走 controller：检查、修复准入、回归验收不再各写一套。
        from app.services.chapter_quality import severity_rank
        from app.services.chapter_quality_controller import (
            QualityPolicy,
            evaluate_chapter_quality,
            judge_auto_repair,
            repairable_items,
            should_repair,
        )
        from app.services.chapter_tier_b import (
            ChapterBudget,
            author_asked_for_check,
            semantic_check_reason,
        )
        from app.services.chapter_contract import word_range_bounds
        from app.services.chapter_writer import expand_chapter_body, patch_chapter_body

        quality_policy = QualityPolicy.auto_chapter()
        budget = ChapterBudget(run_id=ctx.deps.chapter_run_id)
        hero = info["protagonist_name"]

        snapshot = evaluate_chapter_quality(body, contract=contract, hero=hero)
        items1 = list(snapshot.items)
        verdict1 = list(snapshot.contract_results)
        rank1 = severity_rank(items1)
        quality_note = ""
        rounds = 0
        accepted = False
        accept_reason = ""
        best_snapshot = snapshot
        best_items = items1
        best_verdict = verdict1

        # ── 零成本先修（2026-09-23）：整章主角名/设定角色名写岔这类硬伤，确定性替换
        # 就能解决，没有任何理由为它花一次 LLM 修订。命中就替换，然后只重跑零成本核对；
        # 修不掉的部分照样走下面的付费链路（省的是这一次调用，不是这一章的检查）。
        from app.services.chapter_repair import deterministic_canon_fix

        _free_fixed = deterministic_canon_fix(
            body, [r for r in verdict1 if not r.ok] if verdict1 else [], contract
        )
        if _free_fixed is not None:
            body, _free_note = _free_fixed
            best_snapshot = evaluate_chapter_quality(body, contract=contract, hero=hero)
            items1 = list(best_snapshot.items)
            verdict1 = list(best_snapshot.contract_results)
            best_items, best_verdict = items1, verdict1
            quality_note += f"；{_free_note}"
        chapter_run.record_stage(
            _run["run_id"], "deterministic",
            "fixed" if _free_fixed is not None else "clean",
            len([r for r in (verdict1 or []) if not r.ok]),
        )

        if items1:
            worth, why = should_repair(best_snapshot)
            failures = [
                item.message for item in sorted(
                    repairable_items(best_snapshot), key=lambda item: item.severity != "hard"
                )[:6]
            ]
            current_words = count_draft_words(body)
            underlength = bool(
                target
                and current_words < word_range_bounds(target)[0]
                and any(item.code == "length" for item in items1)
            )
            if not worth:
                if why == "no-issue":
                    quality_note = (
                        f"；质量自检发现 {len(items1)} 处表达层/文风信号，已记录给作者，"
                        "不自动改稿（文风问题不走逐条打补丁）"
                    )
                else:
                    quality_note = (
                        f"；机械自检发现 {len(items1)} 处表达层痕迹（未达自动修订门槛，如实报告）"
                        if why == "below-threshold"
                        else f"；机械自检发现 {len(items1)} 处问题（超出定向修订上限，未自动修）"
                    )
            elif underlength and not quality_policy.allows_append(current_words, target):
                quality_note = (
                    f"；当前 {current_words} 字，缺口超过目标 20%，"
                    "不再用追加方式硬补，已保留草稿交作者决定"
                )
            elif not budget.take_repair():
                quality_note = "；自动修复预算已用满，已保留原稿"
            else:
                rounds = 1
                repair_kind = "定向补写"
                repair_units = 1
                revised_text = body
                repair_error = ""
                if underlength:
                    expansion = await expand_chapter_body(
                        cfg,
                        body,
                        chapter_title=title,
                        chapter_summary=info.get("summary", ""),
                        beats=beats,
                        target_words=target,
                        needed_words=max(100, target - current_words),
                        style_note=info.get("style_note", ""),
                        style_profile=info.get("style_profile", ""),
                        style_layer=info.get("style_layer", ""),
                        style_baseline=info.get("style_baseline", ""),
                        continuity_context=info.get("anchors", ""),
                        author_request=str(getattr(ctx.deps, "user_message", "") or ""),
                    )
                    repair_error = expansion.error
                    revised_text = expansion.text
                    repair_units = expansion.added_words
                else:
                    repair_kind = "段落补丁"
                    patch = await patch_chapter_body(
                        cfg,
                        body,
                        failures,
                        chapter_title=title,
                        style_baseline=info.get("style_baseline", ""),
                        target_words=target,
                        style_layer=(info.get("style_layer") or info.get("style_profile")
                                     or info.get("style_note") or ""),
                        continuity_context=info.get("anchors", ""),
                        author_request=str(getattr(ctx.deps, "user_message", "") or ""),
                        extra_instruction=f"只修复本章问题，保留章纲的核心事件：{info.get('summary', '')}",
                    )
                    repair_error = patch.error
                    revised_text = patch.text
                    repair_units = patch.operations
                if repair_error or revised_text == body:
                    quality_note = (
                        f"；机械自检发现 {len(items1)} 处问题；{repair_kind}"
                        f"{'失败' if repair_error else '没有产生变化'}，已保留原稿"
                    )
                else:
                    candidate = evaluate_chapter_quality(
                        revised_text, contract=contract, hero=hero,
                    )
                    decision = judge_auto_repair(
                        best_snapshot,
                        candidate,
                        target_words=target,
                        policy=quality_policy,
                    )
                    accept_reason = decision.reason
                    if decision.accepted:
                        body = revised_text
                        best_snapshot = candidate
                        best_items = list(candidate.items)
                        best_verdict = list(candidate.contract_results)
                        accepted = True
                        quality_note = (
                            f"；机械自检 {len(items1)} 处（硬伤 {rank1[0]}），"
                            f"{repair_kind} {repair_units}{'字' if underlength else '处'}后剩 {len(best_items)} 处"
                            f"（{accept_reason}，保留段落 {decision.preserved_ratio:.0%}）"
                        )
                    else:
                        regressions = "、".join(decision.regressions[:4])
                        quality_note = (
                            f"；{repair_kind}被回归验收拒绝（{decision.reason}"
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
                )
            except Exception:  # noqa: BLE001 账本失败不影响写作
                pass
        chapter_run.record_stage(
            _run["run_id"], "repair", "accepted" if accepted else "kept-draft",
            {"attempts": rounds, "reason": accept_reason, "note": quality_note},
        )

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
        # 此前由 agent 每章调 check_chapter（+20~60s/章 + 一个往返）。
        # 2026-09-23 P2：触发条件从「第 1 章 + 每 5 章」改成**按风险**（章号取模与风险无关：
        # 卷末高潮章不查、平庸的第 5 章每次都查），判据与预算见 chapter_tier_b；
        # 语义检查只给作者待复核报告：模型可能误判同名道具或时间写法，
        # 不能让未经核实的疑似结论自动改动已生成正文。
        _hard_left = severity_rank(best_items)[0]
        _tier_b_state = "skipped"
        _tier_b_reason = semantic_check_reason(
            chapter_number=chapter_number,
            hard_failed=_hard_left,
            key_chapters=info.get("key_chapters") or (),
            author_requested=(author_asked_for_check(guidance)
                or author_asked_for_check(getattr(ctx.deps, "user_message", ""))),
        )
        if not budget.can_check():
            quality_note += "；语义检查已用满本章预算（每章 1 次），未再查"
        elif _tier_b_reason is None:
            quality_note += "；语义检查按风险跳过（非关键章且机械自检无硬伤）"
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
                _ws += _world_rule_evidence(ctx.deps.story_id)
                # 查错的钱单独记「查」：否则它混进「写」，作者会以为正文越写越贵。
                from app.services.usage_tracker import usage_purpose

                with usage_purpose("check"):
                    findings = await check_chapter_consistency(body, _ws)
                _tier_b_state = "completed"
                confirmed = [f for f in findings if f.get("status") == "confirmed"]
                uncertain = [f for f in findings if f.get("status") != "confirmed"]
                if not confirmed and not uncertain:
                    quality_note += f"；语义检查未检出疑似矛盾（不保证无误；触发：{_tier_b_reason}）"
                if confirmed:
                    examples = "；".join(
                        f"{str(f.get('sentence') or '')[:45]}：{str(f.get('issue') or '')[:75]}"
                        for f in confirmed[:3]
                    )
                    quality_note += (
                        f"；语义检查确认 {len(confirmed)} 处高置信矛盾，"
                        f"未自动修改正文，需作者核对（触发：{_tier_b_reason}；"
                        f"原句与问题：{examples}）"
                    )
                if uncertain:
                    examples = "；".join(
                        f"{str(f.get('sentence') or '')[:45]}：{str(f.get('verification_note') or f.get('issue') or '')[:75]}"
                        for f in uncertain[:3]
                    )
                    quality_note += (
                        f"；另有 {len(uncertain)} 处模型线索不确定，未计入确认矛盾，"
                        f"请按原文核对（{examples}）"
                    )
            except Exception as exc:  # noqa: BLE001 检查失败不阻塞写作
                _tier_b_state = "failed"
                logger.warning("流水线一致性检查跳过/失败: %s", exc)
                quality_note += "；语义检查失败，未完成逻辑核对，请稍后单独重试"
        chapter_run.record_stage(_run["run_id"], "semantic", _tier_b_state, _tier_b_reason)

        # 交付验收（零 LLM）：契约逐条核对 —— 字数/章纲事件/伏笔/主角名/钩子/出场/
        # 禁止提前/视角。此前这些散在三处（伏笔、章纲、主角名），且只警告不修；
        # 现在与统一质量控制器共用同一份清单，并在写章结果里如实汇报。
        # Tier B 可能已替换正文；必须对最终入库稿重算，不能汇报初稿的旧判定。
        final_snapshot = evaluate_chapter_quality(body, contract=contract, hero=hero)
        best_items = list(final_snapshot.items)
        best_verdict = list(final_snapshot.contract_results)
        contract_summary = summarize_contract(best_verdict) if best_verdict else None
        if contract_summary and not contract_summary["ok"]:
            hard = [item["detail"] for item in contract_summary["failed"] if item["severity"] == "hard"]
            style = [item["detail"] for item in contract_summary["failed"] if item["severity"] == "style"]
            if hard:
                quality_note += f"；交付清单硬性未达标 {len(hard)} 项（{'；'.join(hard[:3])}）"
            if style:
                quality_note += f"；启发式信号待复核 {len(style)} 项（{'；'.join(style[:3])}）"
        # 预算用满 + 仍有未达标项：明确告诉作者「还能再修，但要你点」——报告态不留悬空
        if best_items and not budget.can_repair():
            quality_note += budget.exhausted_note()

        final_chapter_note = ""
        if info.get("leaf_texts") and chapter_number == len(info["leaf_texts"]):
            # Tier B 查矛盾、契约查词面；两者都不能证明终章关键事件已经兑现。
            # 独立只读审查最终稿，最多额外两次短模型调用，记入 check 用量；
            # 要求逐项引用正文原句，失败一律待核，不自动改稿。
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
                quality_note += f"；{final_review.receipt()}"
            except Exception as exc:  # noqa: BLE001 审查失败不丢稿，也不能冒充通过
                logger.warning("终章目标审查失败 story=%s ch=%s: %s", ctx.deps.story_id, chapter_number, exc)
                final_chapter_note = "；终章目标未证实/待复核（审查失败），全书闭环待核"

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
        chapter_run.record_stage(_run["run_id"], "commit", "ok")
        chapter_run.finish_run(_run["run_id"], "succeeded")
        # 收工信号：正文已落库，本轮不该再有工具调用。
        # 2026-09-22 实测书 113：写完后模型又调 get_story_outline + 再写一次同章
        # （第二次被「同章只写一次」拦下），白白多两轮往返 ≈ 26 秒。
        # 系统提示词里说「不需要预先调工具」压不住，把这句话放在**它刚拿到结果的地方**才管用。
        style_note = _human_style_note(best_snapshot.metrics)
        return (
            f"已写完第{chapter_number}{self.unit}《{title}》（{count_content_words(chapter_html)} 字"
            f"{final_chapter_note}{quality_note}{style_note}）。"
            + ("事实同步已排入后台，尚未确认完成；请以章节记忆同步状态为准。" if ctx.deps.auto_sync
               else "本轮未启用自动事实同步。") +
            "这是落库回执，不含最终正文；不要根据章纲或节拍卡推测已写情节、时间线、道具去向或伏笔。"
            "直接按回执确认完成及未达标项，不要再调用工具；若作者明确要求内容摘要，"
            "须先读取入库正文再概述。"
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
            # 剧本的时长/场次/钩子是硬结构门，不能把 0/4 或 1/4 的结果
            # 当成成功正文落库；保留可恢复草稿，交作者决定重写或继续。
            ctx.deps.turn_retained_drafts[chapter_number] = body
            ctx.deps.turn_draft_reasons[chapter_number] = gate_note.lstrip("；")
            raise BadRequest(gate_note.lstrip("；"))
        if revised:
            gate_note = "；初稿未过质量门，已自动定向修订一次" + gate_note

        from app.services.script_writer import script_text_to_html

        chapter_html = script_text_to_html(body)
        _commit_chapter_html(
            ctx, chapter_number, chapter_html,
            expected_content_version=info["content_version"], unit=self.unit,
        )
        _after_write_sync(ctx, chapter_number, kind="episode")
        return (f"已写完第{chapter_number}{self.unit}《{title}》（{count_content_words(chapter_html)} 字{gate_note}）。"
            + ("事实同步已排入后台，尚未确认完成；请以章节记忆同步状态为准。" if ctx.deps.auto_sync
               else "本轮未启用自动事实同步。"))


_WRITE_MODES = (_ProseMode(), _ScriptMode())


def _mode_for(story) -> _ProseMode | _ScriptMode:
    for mode in _WRITE_MODES:
        if mode.matches(story):
            return mode
    return _WRITE_MODES[0]
