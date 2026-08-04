"""一致性检查 service —— 拿章节正文 + 故事世界状态，让 LLM 找冲突。

设计原则：
- 用世界状态（角色 / 伏笔 / 关键冲突）作为「设定参考」
- 让 LLM 输出严格 JSON：[{"sentence": "...", "issue": "...", "severity": "high|medium|low"}]
- 不依赖 Graphiti 高级检索，世界状态拉一次缓存即可
- 流式不友好（输出是 JSON 数组），所以用普通响应即可，前端展示加 loading 占位
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.core.logging import get_logger
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.consistency")


_CHECK_PROMPT_TEMPLATE = """你是一位严谨的小说编辑，正在检查一章正文与已有设定是否冲突。

【当前章节正文】
{chapter_text}

【已有设定 / 世界状态】
{world_state_text}

【任务】
请逐句对照「已有设定」检查正文，找出**与设定冲突**的句子。

冲突类型示例：
- 角色性格 / 身份 / 能力前后矛盾（如设定是「高冷」却写得「热情似火」）
- 伏笔被遗忘或重复展开
- 时间线 / 地点穿越（如「他还没去过京城」却写「他在京城遇见了…」）
- 物品 / 法术规则不一致（如设定是「一年只能用一次」却频繁使用）
- 其他重要事实矛盾

**严格按 JSON 数组格式输出**，不要任何额外说明、不要 markdown 代码块、不要前缀后缀，
只输出 JSON 数组本身：

[
  {{
    "sentence": "正文中冲突的原句（精确摘录，不要改写）",
    "issue": "冲突点说明（哪个设定被违反，怎么违反的，1-2 句）",
    "severity": "high"
  }},
  {{
    "sentence": "...",
    "issue": "...",
    "severity": "medium"
  }}
]

severity 只能是 "high" / "medium" / "low"。
high = 严重违反核心设定（角色身份/伏笔关键节点）
medium = 与设定不一致但可补救
low = 风格/小细节不一致

如果**没有任何冲突**，输出空数组：[]
"""


def _format_world_state(state: dict[str, Any]) -> str:
    """把 get_story_world_state 的 dict 输出转成给 LLM 看的紧凑文本。"""
    lines: list[str] = []

    # 角色
    chars = state.get("characters") or []
    if chars:
        lines.append("# 角色")
        for c in chars[:20]:  # 限 20 个，避免 prompt 爆长
            name = c.get("name") or c.get("entity_name") or "（无名）"
            attrs = c.get("attributes") or {}
            summary = attrs.get("summary") or attrs.get("description") or ""
            role = attrs.get("role") or attrs.get("identity") or ""
            line = f"- {name}"
            if role:
                line += f"（{role}）"
            if summary:
                line += f"：{summary[:120]}"
            lines.append(line)

    # 伏笔
    fores = state.get("foreshadowing") or []
    if fores:
        lines.append("\n# 伏笔（待回收 / 已回收）")
        for f in fores[:15]:
            name = f.get("name") or f.get("entity_name") or "（未命名伏笔）"
            attrs = f.get("attributes") or {}
            status = attrs.get("status", "pending")
            desc = attrs.get("description") or attrs.get("summary") or ""
            line = f"- {name} [{status}]"
            if desc:
                line += f"：{desc[:120]}"
            lines.append(line)

    # 关键冲突边
    conflicts = state.get("conflicts") or []
    if conflicts:
        lines.append("\n# 已知冲突 / 关系")
        for e in conflicts[:10]:
            name = e.get("name") or e.get("relation_name") or ""
            fact = e.get("fact") or e.get("description") or ""
            if fact:
                lines.append(f"- {name}: {fact[:150]}" if name else f"- {fact[:150]}")

    # 关键事件
    events = state.get("recent_events") or []
    if events:
        lines.append("\n# 关键事件")
        for e in events[:10]:
            fact = e.get("fact") or e.get("description") or ""
            if fact:
                lines.append(f"- {fact[:150]}")

    return "\n".join(lines) if lines else "（图谱中暂无足够设定信息）"


def _strip_html(html: str) -> str:
    """把 ProseMirror HTML 转成纯文本，保留段落分隔。"""
    if not html:
        return ""
    # 段落标签换成换行
    text = re.sub(r"</p\s*>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?\s*>", "\n", text, flags=re.IGNORECASE)
    # 其余标签全删
    text = re.sub(r"<[^>]+>", "", text)
    # 解 HTML 实体
    import html as _html
    text = _html.unescape(text)
    return text.strip()


def _parse_findings(raw: str) -> list[dict[str, Any]]:
    """LLM 输出 → 严格 list[dict]。容错：去 markdown 围栏，截取首个 JSON 数组。"""
    if not raw:
        return []
    text = raw.strip()
    # 去 markdown 代码块围栏
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    # 抠出首个 [ 到末尾 ] 的内容
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end < start:
        return []
    snippet = text[start:end + 1]

    try:
        items = json.loads(snippet)
    except Exception as exc:
        logger.warning("一致性检查：JSON 解析失败 %s", exc)
        return []

    if not isinstance(items, list):
        return []

    cleaned: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        sentence = str(it.get("sentence", "")).strip()
        issue = str(it.get("issue", "")).strip()
        severity = str(it.get("severity", "medium")).strip().lower()
        if severity not in ("high", "medium", "low"):
            severity = "medium"
        if sentence and issue:
            cleaned.append({"sentence": sentence, "issue": issue, "severity": severity})
    return cleaned


async def check_chapter_consistency(
    chapter_html: str,
    world_state: dict[str, Any],
    cfg: TextModelConfig,
) -> list[dict[str, Any]]:
    """对一章正文做一致性检查，返回冲突列表。

    Returns:
        list of {"sentence": str, "issue": str, "severity": "high"|"medium"|"low"}
    """
    text = _strip_html(chapter_html)
    if not text or len(text) < 40:
        return []

    # 截断保护：长章只看前 8000 字（约一章网文长度）
    if len(text) > 8000:
        text = text[:8000]

    state_text = _format_world_state(world_state)
    if state_text == "（图谱中暂无足够设定信息）":
        # 没有设定，没法检查；返回提示而非冲突
        return [
            {
                "sentence": "（无法检查）",
                "issue": "知识图谱暂无设定数据。请先生成几章正文让图谱学习角色 / 伏笔，或在右侧栏点「重新构建图谱」。",
                "severity": "low",
            }
        ]

    prompt = _CHECK_PROMPT_TEMPLATE.format(
        chapter_text=text,
        world_state_text=state_text,
    )

    raw = await complete_chat(
        messages=[{"role": "user", "content": prompt}],
        cfg=cfg,
        max_tokens=2048,
    )
    return _parse_findings(raw)


# ─── 修稿建议 ────────────────────────────────────────

_REVISE_PROMPT = """你是一位小说编辑，需要修改一句与设定冲突的正文。

【冲突句子】
{sentence}

【冲突说明】
{issue}

【前文】
{context_before}

【后文】
{context_after}

【任务】
请改写这句冲突句子，使其符合设定，同时保持原文的文风和语气。

严格按 JSON 格式输出，不要任何额外说明：
{{"suggestion": "修改后的句子", "explanation": "修改理由（一句话）"}}
"""


async def revise_sentence(
    sentence: str,
    issue: str,
    context_before: str,
    context_after: str,
    cfg: TextModelConfig,
) -> dict[str, str]:
    """根据冲突点生成修稿建议。

    Returns:
        {"original": str, "suggestion": str, "explanation": str}
    """
    prompt = _REVISE_PROMPT.format(
        sentence=sentence,
        issue=issue,
        context_before=context_before[-500:] if context_before else "（无前文）",
        context_after=context_after[:500] if context_after else "（无后文）",
    )

    raw = await complete_chat(
        messages=[{"role": "user", "content": prompt}],
        cfg=cfg,
        max_tokens=512,
    )

    # 解析 JSON
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        return {"original": sentence, "suggestion": "", "explanation": "解析失败，请重试"}
    try:
        data = json.loads(text[start:end + 1])
    except Exception:
        return {"original": sentence, "suggestion": "", "explanation": "解析失败，请重试"}

    return {
        "original": sentence,
        "suggestion": str(data.get("suggestion", "")).strip(),
        "explanation": str(data.get("explanation", "")).strip(),
    }
