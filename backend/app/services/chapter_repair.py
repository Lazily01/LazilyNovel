"""章节修复路由：把「交付契约未达标项」映射到**最省的手段**（零 LLM 优先）。

## 分工

- `chapter_contract` 负责「差什么」（零 LLM 逐条核对）；
- 本模块负责「怎么补」：把未达标项翻成一条**定向指令**（只针对失败项，不整章重写），
  并给出成本与预算判断；
- 调用方（写章流水线 / 服务端「修这一章」入口）负责执行与验收。

预算原则（2026-09-23 定标）：
- **硬伤才修**：字数区间 / 主角规范名 —— 客观、值得花一次调用；
- **启发式项只报告**：章纲和伏笔的词面线索、钩子、出场、禁止提前可疑、视角、机械 AI 指纹 —— 主观或有歧义，
  自动修容易越修越偏（去 AI 味那套已有自己的闭环）；
- 每章**最多一次** LLM 修复，修完只重跑零成本核对，不达标就如实报告 + 让作者一键再修。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.exceptions import Conflict
from app.services.chapter_contract import ChapterContract, ContractResult, SEVERITY_HARD
from app.services.conversation_tools.writing._commit import commit_chapter_html

# 每章最多一次 LLM 修复（跨轮由作者决定）——防「修→检→再修」把一章拖到十分钟
MAX_LLM_REPAIRS_PER_CHAPTER = 1
_REPAIR_REPEAT_COOLDOWN_SECONDS = 120

_INSTRUCTION_BY_ITEM: dict[str, str] = {
    "length": (
        "把字数压到 {lo}~{hi} 字：按此顺序删——纯环境描写 → 重复心理 → "
        "重复情绪 → 解释性旁白；不删核心冲突与对话，不改剧情与章末落点。"
        "若偏短，则把缺的那一拍用动作与对话写足，不要用环境描写或回忆注水。"
    ),
    "story_event": (
        "本章必须真正写出这个核心事件：「{story}」。现在它没有落实——"
        "用场景、动作和对白把它演出来（不要用旁白一句话交代），可以压缩其他次要段落给它腾地方。"
    ),
    "foreshadow_setup": "把伏笔「{seed}」自然埋进本章（一处即可，点到为止、不要点破）。",
    "foreshadow_payoff": "把伏笔「{seed}」在本章回收：给出交代与后果，不必解释全部。",
    "hero_name": "主角统一用规范名「{hero}」（含既定别名），不得换成别的名字。",
    "hook": "章末两三句内补一个落到「{hook}」的钩子。",
    "cast": "{names} 必须在正章里出场（章纲点了名），给他们实际动作或对白。",
    "forbidden": "删掉/改写本章里提前揭晓的部分：{items}。",
}


@dataclass(frozen=True)
class RepairPlan:
    """一次修复的打算（可审计：为什么修、修哪几条、花不花钱）。"""
    kind: str                       # "revise" | "report-only" | "none"
    reason: str                     # "hard-failed" | "no-hard-failure" | "nothing-failed"
    item_ids: tuple[str, ...] = ()
    instruction: str = ""
    cost: str = "free"              # "free" | "llm"
    extra: dict = field(default_factory=dict)


def plan_repair(
    failed: list[ContractResult],
    contract: ChapterContract | None = None,
    body: str | None = None,
) -> RepairPlan:
    """按未达标项决定修不修、怎么修（纯函数，零 LLM）。

    传了 `body` 才会尝试**零成本手段**：命中时 kind="rename"、cost="free"，修好的正文放在
    `extra["body"]`（调用方直接落盘，一次 LLM 都不花）；不命中再退回 kind="revise"。
    """
    if not failed:
        return RepairPlan(kind="none", reason="nothing-failed")
    hard = [r for r in failed if r.severity == SEVERITY_HARD]
    if not hard:
        # 质检看到了文风/语义问题，但不自动改：只返回报告，交作者决定
        # （自动 patch 会把原有语气磨平，真实样章已反复验证）。
        return RepairPlan(
            kind="report-only", reason="no-hard-failure",
            item_ids=tuple(r.item_id for r in failed),
        )

    if body is not None:
        fixed = deterministic_canon_fix(body, failed, contract)
        if fixed is not None:
            fixed_body, note = fixed
            return RepairPlan(
                kind="rename", reason="name-typo-deterministic", cost="free",
                item_ids=tuple(r.item_id for r in hard), instruction=note,
                extra={"body": fixed_body},
            )

    instruction = build_repair_instruction(hard, contract)
    if not instruction:
        return RepairPlan(kind="none", reason="no-instruction", item_ids=tuple(r.item_id for r in hard))
    return RepairPlan(
        kind="revise", reason="hard-failed",
        item_ids=tuple(r.item_id for r in hard),
        instruction=instruction, cost="llm",
    )


def build_repair_instruction(failed: list[ContractResult], contract: ChapterContract | None) -> str:
    """把未达标项翻成定向指令（一条一项，只针对失败项）。"""
    lines: list[str] = []
    for r in failed:
        template = _INSTRUCTION_BY_ITEM.get(_base_id(r.item_id))
        if not template:
            # 没有专用话术的条目：退回它的原始描述（宁可直接告诉修订者，也别静默丢掉一条硬伤）
            lines.append(f"- {r.detail}")
            continue
        params = _params_for(r.item_id, contract)
        try:
            lines.append(f"- {template.format(**params)}")
        except KeyError:
            lines.append(f"- {r.detail}")  # 参数不全就退回原始描述（不猜）
    return "\n".join(lines)


def _base_id(item_id: str) -> str:
    """`foreshadow_setup_3` → `foreshadow_setup`（契约 id 带序号）。"""
    for prefix in ("foreshadow_setup", "foreshadow_payoff"):
        if item_id.startswith(prefix):
            return prefix
    return item_id


def _params_for(item_id: str, contract: ChapterContract | None) -> dict:
    item = contract.by_id(item_id) if contract else None
    if item is None:
        return {}
    p = dict(item.params)
    if item_id == "hook":
        p["hook"] = str(p.get("hook") or "")[:60]
    if item_id == "cast":
        p["names"] = "、".join(p.get("names") or [])
    if item_id == "forbidden":
        p["items"] = "；".join(p.get("items") or [])
    return p


def budget_allows(repairs_already: int, *, limit: int = MAX_LLM_REPAIRS_PER_CHAPTER) -> bool:
    """每章 LLM 修复预算（默认 1 次）。"""
    return repairs_already < limit


# ─── 零成本手段①：主角名写岔（确定性替换，不花钱） ────────────────────────
#
# 判据同时满足才动手（三条都是「排除法」，宁可不动也不改错）：
#  1. 正文里一个主角规范名（含别名）都没有 —— 这是契约里 hero_name 条目失败的含义；
#  2. 存在一个**反复出现**（≥2 次）的等长串，与规范名只差一个字；
#  3. 这个串不是任何登记角色名，也不与任何登记角色名互为子串。
# 第 3 条是关键：同一个「林尘/林晨」若另一个角色真叫林晨，就绝不能替。此时退回 LLM 修订。

_MIN_NAME_FIX_OCCURRENCES = 2


def _cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def _single_char_variants(text: str, name: str) -> dict[str, int]:
    """与 `name` 等长、只差一个汉字的滑动窗口计数（候选错名）。"""
    n = len(name)
    if n < 2:
        return {}
    counts: dict[str, int] = {}
    for i in range(len(text) - n + 1):
        win = text[i : i + n]
        if win == name:
            continue
        diff = [j for j in range(n) if win[j] != name[j]]
        if len(diff) == 1 and _cjk(win[diff[0]]):
            counts[win] = counts.get(win, 0) + 1
    return counts


def _collides_with_registered(name: str, registered: list[str]) -> bool:
    """候选错名与某个登记角色名重合/互为子串 → 不能替（可能是在写那个真角色）。"""
    for r in registered:
        if not r or r == name:
            continue
        if r in name or name in r:
            return True
    return False


def deterministic_name_fix(
    body: str, failed: list[ContractResult], contract: ChapterContract | None
) -> tuple[str, str] | None:
    """把「整章写岔的主角名」确定性替换回规范名。返回 `(新正文, 审计说明)` 或 None。

    只处理 hero_name 一条（cast 成员写岔留 LLM —— 没有「哪一条失败=谁写岔」的强对应，
    猜错代价比省一次调用高）。纯函数，零 LLM，可用单元测试钉住。
    """
    item = contract.by_id("hero_name") if contract else None
    if item is None:
        return None
    if not any(r.item_id == "hero_name" and not r.ok for r in failed):
        return None

    hero = str(item.params.get("hero") or "").strip()
    keys = [str(k) for k in item.params.get("keys") or []]
    registered = [str(r) for r in item.params.get("registered") or []]
    if not hero or len(hero) < 2:
        return None
    if any(k and k in body for k in keys):
        return None  # 规范名/别名已出现 → 不是「整章写岔」，交给 LLM 判断局部用法

    variants = _single_char_variants(body, hero)
    if not variants:
        return None
    # 取出现最多的候选；并列时不猜（说明没有稳定写法）
    top = sorted(variants.items(), key=lambda kv: (-kv[1], kv[0]))
    wrong, count = top[0]
    if count < _MIN_NAME_FIX_OCCURRENCES:
        return None
    if len(top) > 1 and top[1][1] == count:
        return None
    if wrong in registered or _collides_with_registered(wrong, registered):
        return None

    return (
        body.replace(wrong, hero),
        f"确定性改名「{wrong}」→「{hero}」（{count} 处；该串不是任何登记角色名）",
    )


def deterministic_role_name_fix(
    body: str, failed: list[ContractResult], contract: ChapterContract | None
) -> tuple[str, str] | None:
    """把「姐姐叫顾湘」这类设定角色名写岔，确定性替换回规范名。纯函数，零 LLM。

    只处理契约里 `canon_role_*` 的失败项；错名必须是正文里实际出现的串，且不是
    任何登记角色名（否则会改坏另一个真角色）。
    """
    if contract is None:
        return None
    failed_ids = {result.item_id for result in failed if not result.ok}
    if not failed_ids:
        return None
    plain = re.sub(r"<[^>]+>", "", body or "")
    notes: list[str] = []
    for item in contract.items:
        if item.check != "role_name_present" or item.id not in failed_ids:
            continue
        role = str(item.params.get("role") or "")
        expected = str(item.params.get("expected") or "")
        registered = {str(name) for name in item.params.get("registered") or []}
        if not role or not expected:
            continue
        from app.services.canon_names import role_name_mismatches

        aliases = {
            name: set(values)
            for name, values in (item.params.get("aliases") or {}).items()
        }
        for mismatch in role_name_mismatches(plain, {role: expected}, registered, aliases):
            wrong = mismatch["written"]
            if not wrong or wrong == expected or wrong in registered:
                continue
            if wrong in aliases.get(expected, set()):
                continue
            if wrong not in body:
                continue
            body = body.replace(wrong, expected)
            notes.append(f"{role}「{wrong}」→「{expected}」")
    if not notes:
        return None
    return body, "确定性改回设定名" + "；".join(dict.fromkeys(notes))


def deterministic_canon_fix(
    body: str, failed: list[ContractResult], contract: ChapterContract | None
) -> tuple[str, str] | None:
    """先试主角名，再试设定角色名（两者都是零成本、可审计的替换）。"""
    return deterministic_name_fix(body, failed, contract) or deterministic_role_name_fix(body, failed, contract)


# ─── 服务端修复入口（HTTP「修这一章」按钮 / 流水线复用） ──────────────────

async def repair_chapter(
    story_id: int,
    chapter_number: int,
    *,
    cfg,
    user_id: int,
    dry_run: bool = False,
) -> dict:
    """按交付契约修一章：核对 → 路由 → 定向修订 → 复检 → （变好才）落盘。

    最多花 1 次 LLM；`dry_run=True` 只回报差什么（给 UI 按钮显示用）。
    返回审计字典（两个端点共用同一形状）。
    """
    from app.core.database import SessionLocal
    from app.core.background import spawn
    from app.services import blueprint_service
    from app.services.chapter_contract import (
        build_chapter_contract,
        summarize as summarize_contract,
    )
    from app.services.chapter_quality_controller import (
        evaluate_chapter_quality_with_continuity,
        judge_auto_repair,
    )
    from app.services.chapter_writer import (
        ChapterPatchResult,
        expand_chapter_body,
        patch_chapter_body,
    )
    from app.services.conversation_tools.textutils import _content_to_html
    from app.services.story_service import get_story_bible
    from app.models.prompt_template import PromptTemplate
    from shared.models.chapter import Chapter
    from shared.models.story import Story

    with SessionLocal() as db:
        story = db.get(Story, story_id)
        if story is None:
            return {"ok": False, "error": "作品不存在"}
        chapter = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number)
            .first()
        )
        body = _plain_text(chapter.novel_content if chapter else "")
        content_version = chapter.content_version if chapter else 0
        title = (chapter.title if chapter else "") or f"第{chapter_number}章"
        bp = blueprint_service.get_story_blueprint(db, story_id) or {}
        bible = get_story_bible(db, story_id) or {}
        style_layer = ""
        if story.style_template_id:
            template = db.get(PromptTemplate, story.style_template_id)
            style_layer = (template.content or "").strip() if template is not None else ""
        # 与写章主链同口径：跨章重复检查带最近 3 章完整原文
        previous_texts: list[str] = []
        prev_rows = (
            db.query(Chapter.novel_content)
            .filter(
                Chapter.story_id == story_id,
                Chapter.chapter_number >= max(1, chapter_number - 3),
                Chapter.chapter_number < chapter_number,
                Chapter.novel_content.isnot(None),
            )
            .order_by(Chapter.chapter_number.asc())
            .all()
        )
        for (content,) in prev_rows:
            text = _plain_text(content or "")
            if text.strip():
                previous_texts.append(text)

    # 与写章同一口径（作品圣经 word_count → 蓝图 spec → 平台默认），
    # 不用 story.word_count（那是全书累计字数，语义不同）
    from app.services.conversation_tools.anchors import _bible_word_count

    target_words = await _bible_word_count(story_id)

    if not body.strip():
        return {"ok": False, "error": "该章还没有正文"}

    contract = build_chapter_contract(
        story_id=story_id, chapter_number=chapter_number, bp=bp, bible=bible,
        story=story, target_words=target_words,
        style_template_active=bool(style_layer),
    )
    before_snapshot, _ = evaluate_chapter_quality_with_continuity(
        body, contract=contract, previous_texts=previous_texts,
    )
    before = summarize_contract(list(before_snapshot.contract_results))
    failed = [r for r in before_snapshot.contract_results if not r.ok]
    plan = plan_repair(failed, contract, body=body)

    if dry_run or plan.kind in ("none", "report-only"):
        return {
            "ok": True, "changed": False, "plan_reason": plan.reason,
            "plan_kind": plan.kind, "cost": plan.cost,
            "report_only": plan.kind == "report-only",
            "item_ids": list(plan.item_ids), "before": before,
        }

    patch_operations = 0
    repair_kind = "rename"
    if plan.kind == "rename":
        # 零成本路径：确定性改名，不调 LLM
        revised = str(plan.extra.get("body") or "")
        if not revised or revised.strip() == body.strip():
            return {
                "ok": True, "changed": False, "plan_reason": "rename-unchanged",
                "plan_kind": plan.kind, "cost": plan.cost,
                "item_ids": list(plan.item_ids), "before": before,
            }
    else:
        from app.services import chapter_run
        from app.services.usage_tracker import UsageScope, usage_scope_ctx

        recent = chapter_run.latest_run(
            story_id, chapter_number, intent="repair",
            within_seconds=_REPAIR_REPEAT_COOLDOWN_SECONDS,
        )
        request_stage = (recent or {}).get("stages", {}).get("repair_request") or {}
        request_detail = request_stage.get("detail") if isinstance(request_stage, dict) else {}
        recent_budget = (recent or {}).get("budget") or {}
        same_source = (
            isinstance(request_detail, dict)
            and request_detail.get("content_version") == content_version
        )
        if same_source and int(recent_budget.get("revises", 0)) >= MAX_LLM_REPAIRS_PER_CHAPTER:
            return {
                "ok": True, "changed": False, "plan_reason": "repair-cooldown",
                "plan_kind": plan.kind, "cost": plan.cost,
                "item_ids": list(plan.item_ids), "before": before,
                "retry_after_seconds": _REPAIR_REPEAT_COOLDOWN_SECONDS,
            }

        from app.services.chapter_contract import word_range_bounds
        from app.services.chapter_quality_controller import QualityPolicy
        from app.services.chapter_text import count_draft_words

        current_words = count_draft_words(body)
        underlength = bool(
            target_words and current_words < word_range_bounds(target_words)[0]
        )
        if underlength and not QualityPolicy.auto_chapter().allows_append(
            current_words, target_words,
        ):
            return {
                "ok": True, "changed": False,
                "plan_reason": "underlength-gap-too-large",
                "plan_kind": plan.kind, "cost": plan.cost,
                "item_ids": list(plan.item_ids), "before": before,
                "reason": f"缺口超过目标 {int(QualityPolicy.auto_chapter().max_append_deficit_ratio * 100)}%，不再用追加方式硬补",
            }

        repair_run = chapter_run.start_run(
            story_id, chapter_number, intent="repair",
            budget={"max_revises": MAX_LLM_REPAIRS_PER_CHAPTER},
        )
        repair_run_id = repair_run["run_id"]
        chapter_run.record_stage(
            repair_run_id, "repair_request", "started",
            {"content_version": content_version, "item_ids": list(plan.item_ids)},
        )
        if not chapter_run.take_budget(
            repair_run_id, "revise", max_key="max_revises", count_key="revises",
        ):
            chapter_run.finish_run(repair_run_id, "succeeded")
            return {
                "ok": True, "changed": False, "plan_reason": "repair-budget-exhausted",
                "plan_kind": plan.kind, "cost": plan.cost,
                "item_ids": list(plan.item_ids), "before": before,
            }

        # 成本可视化：这条链路（写作流水线自动修 + UI「修这一章」按钮）此前只声明了
        # 归属为空，账面上看不到它是哪一章花的钱。用途记「改」——这里花的每一分钱
        # 都是在改既有的稿子，不是首次落稿。
        usage_scope_ctx.set(
            UsageScope(story_id=story_id, chapter_number=chapter_number, purpose="revise")
        )
        repair_kind = "append" if underlength else "patch"
        try:
            if underlength:
                expansion = await expand_chapter_body(
                    cfg,
                    body,
                    chapter_title=title,
                    target_words=target_words,
                    needed_words=max(100, target_words - current_words),
                    style_layer=style_layer,
                    author_request=plan.instruction,
                )
                patch = ChapterPatchResult(
                    expansion.text,
                    operations=1 if expansion.added_words else 0,
                    error=expansion.error,
                )
            else:
                # 只把本次 plan 选中的 hard 项交给补丁模型；不要把所有 style 失败项塞进来。
                requested_ids = set(plan.item_ids)
                repair_messages = [r.detail for r in failed if r.item_id in requested_ids]
                patch = await patch_chapter_body(
                    cfg,
                    body,
                    repair_messages or ["按交付清单补齐未达标项"],
                    chapter_title=title,
                    target_words=target_words,
                    extra_instruction=plan.instruction,
                    style_layer=style_layer,
                )
        except Exception as exc:
            chapter_run.finish_run(repair_run_id, "failed", error=str(exc)[:500])
            raise
        if patch.error:
            chapter_run.finish_run(repair_run_id, "failed", error=patch.error[:500])
            return {
                "ok": True, "changed": False, "plan_reason": "patch-failed",
                "plan_kind": plan.kind, "cost": plan.cost,
                "item_ids": list(plan.item_ids), "before": before,
                "patch_error": patch.error,
            }
        revised = patch.text
        patch_operations = patch.operations
        if not revised or revised.strip() == body.strip():
            chapter_run.finish_run(repair_run_id, "succeeded")
            return {
                "ok": True, "changed": False, "plan_reason": "revision-unchanged",
                "plan_kind": plan.kind, "cost": plan.cost,
                "item_ids": list(plan.item_ids), "before": before,
            }

    with SessionLocal() as db:
        current = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number)
            .first()
        )
        if (current.content_version if current else 0) != content_version:
            if plan.kind == "revise":
                chapter_run.finish_run(repair_run_id, "failed", error="source-version-changed")
            raise Conflict(
                "这一章在修复期间已被修改，修复稿未覆盖新稿",
                detail={"current_version": current.content_version if current else 0},
            )

    after_snapshot, _ = evaluate_chapter_quality_with_continuity(
        revised, contract=contract, previous_texts=previous_texts,
    )
    after = summarize_contract(list(after_snapshot.contract_results))
    decision = judge_auto_repair(
        before_snapshot,
        after_snapshot,
        target_words=target_words,
    )
    if not decision.accepted:
        if plan.kind == "revise":
            chapter_run.finish_run(repair_run_id, "succeeded")
        return {
            "ok": True, "changed": False, "plan_reason": decision.reason,
            "plan_kind": plan.kind, "cost": plan.cost,
            "item_ids": list(plan.item_ids), "before": before, "after": after,
            "regressions": list(decision.regressions),
            "preserved_ratio": decision.preserved_ratio,
            "style_drift": decision.style_drift,
        }

    try:
        commit_chapter_html(
            story_id=story_id, user_id=user_id, chapter_number=chapter_number,
            html=_content_to_html(revised), title=title,
            expected_content_version=content_version,
        )
    except Exception as exc:
        if plan.kind == "revise":
            chapter_run.finish_run(repair_run_id, "failed", error=str(exc)[:500])
        raise
    try:
        from app.services.conversation_tools.writing._commit import (
            _sync_written_chapter,
        )

        spawn(_sync_written_chapter(story_id, chapter_number), name=f"repair-sync-{chapter_number}")
    except Exception:  # noqa: BLE001 同步失败不影响修复结果
        pass
    if plan.kind == "revise":
        chapter_run.finish_run(repair_run_id, "succeeded")
    return {
        "ok": True, "changed": True, "plan_reason": plan.reason,
        "plan_kind": plan.kind, "cost": plan.cost,
        "accept_reason": decision.reason, "instruction": plan.instruction,
        "item_ids": list(plan.item_ids), "before": before, "after": after,
        "patch_operations": patch_operations,
        "repair_kind": repair_kind,
        "preserved_ratio": decision.preserved_ratio,
        "style_drift": decision.style_drift,
    }


def _plain_text(html: str) -> str:
    from app.services.chapter_text import html_to_text

    return html_to_text(html or "").strip()
