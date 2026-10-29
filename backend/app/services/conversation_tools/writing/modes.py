"""文体策略：write_chapter 的编排骨架统一，差异只在「规划/生成/质检/修订」。"""
from __future__ import annotations
from app.exceptions import AppError, BadRequest, UpstreamError

from pydantic_ai import RunContext
from shared.text_stats import count_content_words

from app.core.logging import get_logger
from app.services.usage_tracker import UsageScope, usage_scope_ctx

from ..anchors import _bible_platform, _bible_word_count
from ..deps import _ConvDeps
from ..textutils import _content_to_html, _html_to_text
from ._beats import _get_or_generate_beats
from ._commit import _after_write_sync, _commit_chapter_html
from ._context import _prior_item_evidence, _world_rule_evidence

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
            check_contract,
            render_for_writer,
            summarize as summarize_contract,
            with_beats,
            word_range_bounds,
        )

        contract = with_beats(info["contract"], beats) if info.get("contract") else None
        contract_block = render_for_writer(contract) if contract else ""
        target = info["target_words"] if "target_words" in info else await _bible_word_count(ctx.deps.story_id)

        body = await stream_chapter_body(
            cfg,
            chapter_title=title,
            contract_block=contract_block,
            chapter_summary=info["summary"],
            style_note=info["style_note"],
            style_profile=info["style_profile"],
            style_layer=info["style_layer"],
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
            on_chunk=ctx.deps.progress,
            # 本层自带 best-of-2 机械修订闭环（下方），关闭 writer 内质量门防双重修订烧 token
            run_quality_gate=False,
        )
        body = (body or "").strip()
        if len(body) < 200:
            raise RuntimeError("章节写作失败：生成内容过短")
        chapter_run.record_stage(_run["run_id"], "draft", "ok", {"chars": len(body)})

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
        _REVISE_MAX_ITEMS = 6    # 一次只修最重要的 6 项；硬伤不能被风格噪声挤掉

        from app.services.chapter_quality import (
            TEMPLATE_PATTERN,
            QualityItem,
            accept_revision,
            check_chapter_quality_items,
            severity_rank,
            should_attempt_revision,
        )
        from app.services.chapter_tier_b import (
            ChapterBudget,
            author_asked_for_check,
            semantic_check_reason,
        )
        from app.services.chapter_writer import revise_chapter_body

        # 本章 LLM 额度：机械修订闭环与 Tier B 语义修复共用一个计数器，
        # 于是「修→检→再修」的天花板可算（见 chapter_tier_b 的预算说明）。
        budget = ChapterBudget(run_id=ctx.deps.chapter_run_id)

        hero = info["protagonist_name"]

        def _length_distance(text: str) -> int:
            if not target:
                return 0
            lo, hi = word_range_bounds(target)
            words = count_content_words(text)
            return max(lo - words, words - hi, 0)

        def _revision_score(items: list[QualityItem], text: str) -> tuple[int, int, int]:
            hard, style = severity_rank(items)
            return hard, _length_distance(text), style

        def _pending(text: str):
            """本章「还差什么」= 交付契约未达标项 + 机械指纹项（零 LLM）。

            字数由契约判（`target=None` 传给机械检查，避免同一条算两遍）。
            这样写手拿到的清单、写后核对、修复路由用的是**同一份清单**。
            """
            items: list[QualityItem] = []
            verdict = None
            if contract is not None:
                verdict = check_contract(text, contract)
                items += [
                    QualityItem(code=r.item_id, severity=r.severity, message=r.detail)
                    for r in verdict if not r.ok
                ]
            _m, mech = check_chapter_quality_items(text, hero=hero, target=None)
            return items + mech, verdict

        items1, verdict1 = _pending(body)
        rank1 = severity_rank(items1)
        quality_note = ""
        drift_rejected: float | None = None  # 因文风漂移被拒的那次修订距离
        rounds = 0                           # 轨迹默认值（不触发修订时为 0）
        accepted = False                     # 是否真的采纳了修订稿（旧台账写死了 False）
        accept_reason = ""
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
            items1, verdict1 = _pending(body)
            best_items, best_verdict = items1, verdict1
            quality_note += f"；{_free_note}"
        chapter_run.record_stage(
            _run["run_id"], "deterministic",
            "fixed" if _free_fixed is not None else "clean",
            len([r for r in (verdict1 or []) if not r.ok]),
        )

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
                # 每轮开修前先领额度：领不到就停（预算见 chapter_tier_b）。
                while budget.take_repair(
                    progressive_length=(accept_reason == "length-closer" and _length_distance(current_body) > 0)
                ):
                    revised = await revise_chapter_body(
                        cfg,
                        current_body,
                        [
                            item.message for item in sorted(
                                current_items, key=lambda item: item.severity != "hard"
                            )[:_REVISE_MAX_ITEMS]
                        ],
                        chapter_title=title,
                        style_baseline=info.get("style_baseline", ""),
                        target_words=target,
                    )
                    rounds += 1
                    if not revised or revised == current_body:
                        break  # 修订无变化：终止（防死循环）
                    items2, verdict2 = _pending(revised)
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
                        cand_length_distance=_length_distance(revised),
                        cur_length_distance=_length_distance(current_body),
                    )
                    drift_ok = drift is None or drift <= REVISE_PAIR_DRIFT_LIMIT
                    if ok and drift_ok:
                        current_body, current_items = revised, items2
                        if _revision_score(current_items, current_body) < _revision_score(best_items, best_body):
                            best_body, best_items = current_body, current_items
                            best_verdict = verdict2
                            accepted, accept_reason = True, reason
                    else:
                        if ok and not drift_ok:
                            # 问题确实少了，但文风被改跑偏了 → 宁可保留原稿
                            drift_rejected = drift
                        break
                    # 修到「剩下的问题不值得再花一次 LLM」就停：硬伤清零且表达层
                    # 未达批量门槛时，继续第二轮只会重复劳动。
                    worth_more, _ = should_attempt_revision(current_items, max_items=_REVISE_MAX_ITEMS)
                    if not worth_more:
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

        from ._guard import _author_write_intent, _hard_length_gate

        # 内置修订也算进本轮修订预算：agent 拿到「已写完」回执后不能再自动补修两轮。
        # 但作者同一轮明确要求改稿时不占用他的额度——作者主权不能被自动打磨吃掉。
        _author_draft, _author_edit, _author_targets = _author_write_intent(
            str(getattr(ctx.deps, "user_message", "") or "")
        )
        if not _author_edit:
            ctx.deps.turn_revises_used = int(getattr(ctx.deps, "turn_revises_used", 0)) + rounds

        _hard_length_gate(ctx.deps, chapter_number, body, target)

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
        # 现在与修订闭环共用同一份清单（_pending），并在写章结果里如实汇报。
        # Tier B 可能已替换正文；必须对最终入库稿重算，不能汇报初稿的旧判定。
        best_items, best_verdict = _pending(body)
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
        return (
            f"已写完第{chapter_number}{self.unit}《{title}》（{count_content_words(chapter_html)} 字"
            f"{final_chapter_note}{quality_note}）。"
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

        chapter_html = _content_to_html(body)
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
