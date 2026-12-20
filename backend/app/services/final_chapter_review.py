"""只读核对大纲末章的明确剧情目标；结果是证据状态，不负责改稿。"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.services.text_model import TextModelConfig, complete_chat


@dataclass(frozen=True)
class FinalGoal:
    requirement: str
    confirmed: bool
    evidence: str = ""


@dataclass(frozen=True)
class FinalChapterReview:
    goals: tuple[FinalGoal, ...]

    @property
    def confirmed(self) -> bool:
        return bool(self.goals) and all(goal.confirmed for goal in self.goals)

    def receipt(self) -> str:
        if self.confirmed:
            excerpts = "；".join(f"{goal.requirement}：{goal.evidence}" for goal in self.goals[:3])
            return f"终章目标有原文证据（{excerpts}）；全书闭环仍待人工核实"
        missing = "、".join(goal.requirement for goal in self.goals if not goal.confirmed)
        return f"终章目标未证实/待修订（{missing or '无可核对的明确目标'}）"


def _outline_goals(summary: str) -> tuple[str, ...]:
    """将章纲事件拆成编号目标，避免模型省略难兑现的半句。

    「让读者看见/读者共同看见」这类是作者视角的元指令，正文永远无法逐字证明，
    留着只会让终章永远报「未证实」；直接剔除，不参与硬性核对。
    """
    source = (summary or "").strip()
    if "：" in source[:16]:
        source = source.split("：", 1)[1]
    parts = [
        part.strip(" ：:，,；;。.!！?？ \n")
        for part in re.split(r"[，,；;。.!！?？\n]+", source)
    ]
    return tuple(part for part in parts if part and "读者" not in part)


_PROMPT = """你是只核对证据的小说终章编辑，不改稿，不评价文笔。

【大纲末章必须兑现的目标（编号固定，不可省略）】
{goals}

【故事核心问题（只用来理解目标所指核心，不可当作正文证据）】
{premise}

【最终正文】
{body}

逐项判断目标是否已在正文中实际发生。
1. 硬性事实标准：角色的主观计划、未证实的猜测、悬念疑问、暗示、将来打算、单纯出现目标关键词，都不算目标兑现。核心事件必须在正文中确切发生或明确揭示。
2. 真相与因果查证：若目标是揭示某项核心真相或解开谜团，正文必须直接交代关键事实（究竟发生了什么、核心因果为何）；仅出现新线索、相似物件或角色的猜测不等于答案。
3. 实体与物件归属：若目标涉及发现、获取特定物品或证物，正文必须证明该物品确属目标所指并在正文中实际发现或显现，且不能与已有设定逻辑互斥。
4. 证据拆解：先将每项目标拆成必须同时成立的事实要件，再按事实挑选逐字引句。引句缺任一核心要素就标 unverified。
5. 引句规范：每个目标可引用 1～3 条正文中连续、逐字相同的短原句（每条不超过 100 字）。复合目标可由这些引句共同证明；但引句本身必须写出这些事实，不能靠词面相似拼凑结论。若证据不足，标 unverified。即便全部目标成立，也不等于全书所有悬念闭环。

严格只返回 JSON 对象：{{"checks":[{{"index":1,"status":"confirmed或unverified","evidence":["逐字原句1","逐字原句2"]}}]}}。
未证实的 evidence 用空数组。
checks 必须包含上面每个编号且仅包含这些编号。"""

_VERIFY_PROMPT = """你是独立的证据复核员。只看每项的目标与对应逐字正文引句，
判断这一组引句合起来是否足以证明目标已实际发生。复合目标可由几条
引句共同证明，但每个关键事实仍须明确写在引句里。
核心真相与关键事件须有确切发生的事实与因果交代。背景只帮助辨认目标所指，
绝不能拿背景补全引句中没有写出的因果结论。相似物件、新线索、暗示、猜测、
人物打算或仍未回答的疑问一律 unverified。不要假设未引用的正文另有解释。

【故事核心问题，仅作目标释义】
{premise}

【目标与待核原句】
{cases}

严格只返回 JSON 对象：{{"checks":[{{"index":1,"status":"confirmed或unverified"}}]}}。
只使用上面连续的候选编号 1 至 N，每个编号都必须返回。"""


def final_chapter_guard(summary: str, limit: int = 6) -> str:
    """写前硬约束：把终章必须兑现的事件原文列给写手，禁止替换机制。

    终章审查是事后只读的；实测写手会把「错票反噬」换成「真名验证」。
    事前在锚点里逐条列出，比事后报「未证实」更能保住大纲兑现。
    """
    goals = _outline_goals(summary)[:limit]
    if not goals:
        return ""
    lines = [
        "【终章硬约束·必须逐项兑现，不得替换机制】",
        "以下结局事件要按大纲原文在正文中实际发生，不得用相近机制、对象或因果顶替：",
    ]
    lines.extend(f"{index}. {goal}" for index, goal in enumerate(goals, 1))
    lines.append("写完逐项自检：每条都要有明确发生的正文事实。")
    return "\n".join(lines)


async def review_final_chapter(
    summary: str, body: str, cfg: TextModelConfig, *, premise: str = "",
) -> FinalChapterReview:
    goals = _outline_goals(summary)
    if not goals:
        return FinalChapterReview(())
    prompt = _PROMPT.format(
        goals="\n".join(f"{i}. {goal}" for i, goal in enumerate(goals, 1)),
        premise=(premise or "（未提供）")[:1200],
        body=body[:12000],
    )
    raw = await complete_chat(
        [{"role": "user", "content": prompt}],
        cfg,
        timeout=60,
        max_tokens=1500,
        response_format={"type": "json_object"},
        disable_reasoning=True,
    )
    try:
        parsed = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
        checks = parsed["checks"]
        if not isinstance(checks, list) or len(checks) != len(goals):
            raise ValueError("终章审查目标数量不匹配")
        by_index = {item["index"]: item for item in checks}
        if set(by_index) != set(range(1, len(goals) + 1)):
            raise ValueError("终章审查目标编号不匹配")
        normalized_body = re.sub(r"\s+", "", body)
        results = []
        evidence_groups: dict[int, tuple[str, ...]] = {}
        for index, goal in enumerate(goals, 1):
            item = by_index[index]
            raw_evidence = item.get("evidence") or []
            if isinstance(raw_evidence, str):  # 兼容旧版单引句模型输出。
                raw_evidence = [raw_evidence]
            if not isinstance(raw_evidence, list):
                raw_evidence = []
            evidence = tuple(
                quote for quote in (str(value).strip() for value in raw_evidence[:3])
                if 6 <= len(quote) <= 100 and re.sub(r"\s+", "", quote) in normalized_body
            ) if 1 <= len(raw_evidence) <= 3 else ()
            # 只把逐字校验通过的句子交给独立复核；模型常在另一句漏引号或改标点，
            # 不能因此丢掉已核实的强证据，也不能让伪造句子参与判断。
            confirmed = item.get("status") == "confirmed" and bool(evidence)
            if confirmed:
                evidence_groups[index] = evidence
            results.append(FinalGoal(goal, confirmed, "；".join(evidence) if confirmed else ""))
        candidates = [(i, goal) for i, goal in enumerate(results, 1) if goal.confirmed]
        if candidates:
            cases = "\n".join(
                f"{local_index}. 目标：{goal.requirement}\n   逐字正文引句：\n"
                + "\n".join(f"   - {quote}" for quote in evidence_groups[original_index])
                for local_index, (original_index, goal) in enumerate(candidates, 1)
            )
            verified_raw = await complete_chat(
                [{"role": "user", "content": _VERIFY_PROMPT.format(
                    premise=(premise or "（未提供）")[:1200], cases=cases,
                )}],
                cfg,
                timeout=45,
                max_tokens=700,
                response_format={"type": "json_object"},
                disable_reasoning=True,
            )
            verified = json.loads(
                verified_raw[verified_raw.index("{"):verified_raw.rindex("}") + 1]
            )["checks"]
            if not isinstance(verified, list) or len(verified) != len(candidates):
                raise ValueError("终章证据复核数量不匹配")
            verdicts = {item["index"]: item["status"] for item in verified}
            if set(verdicts) != set(range(1, len(candidates) + 1)):
                raise ValueError("终章证据复核编号不匹配")
            for local_index, (original_index, goal) in enumerate(candidates, 1):
                if verdicts[local_index] != "confirmed":
                    results[original_index - 1] = FinalGoal(goal.requirement, False)
        return FinalChapterReview(tuple(results))
    except (ValueError, KeyError, IndexError, TypeError):
        return FinalChapterReview(tuple(FinalGoal(goal, False) for goal in goals))
