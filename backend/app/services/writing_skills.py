"""分阶段纯提示词写作技能（Prompt-Only SKILL.md 解析、校验与绑定）。

安全边界：
- 仅接受纯文本写作指引与轻量 YAML frontmatter（name / description / stages）；
- 拒绝或剥离任何可执行字段（scripts / tools / command / bash / mcp / hooks）；
- 技能内容按阶段（planning / drafting / review / refine）按需注入，避免不同阶段规则互相污染。
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from app.services.style_constraint_schema import dump_constraint, parse_constraint

VALID_STAGES = ("planning", "drafting", "review", "refine")
MAX_SKILL_CHARS = 2400
MAX_SKILLS_PER_STORY = 8

_DISALLOWED_FRONTMATTER_KEYS = frozenset({
    "script", "scripts", "tool", "tools", "command", "commands",
    "bash", "shell", "exec", "execute", "mcp", "hook", "hooks",
    "allowed-tools", "allowed_tools", "runtime",
})

_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", re.DOTALL)


def _normalize_stages(raw: object) -> list[str]:
    items: list[str] = []
    if isinstance(raw, str):
        cleaned = raw.strip().strip("[]")
        parts = re.split(r"[,，\s]+", cleaned)
        items = [p.strip().strip("'\"") for p in parts if p.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(x).strip().lower() for x in raw if str(x).strip()]
    out: list[str] = []
    for stage in items:
        s = stage.lower()
        if s in VALID_STAGES and s not in out:
            out.append(s)
    return out or ["drafting"]


def parse_prompt_skill_markdown(
    raw_text: str,
    *,
    fallback_name: str = "自定义技能",
    fallback_stages: list[str] | None = None,
) -> dict[str, Any]:
    """解析纯文本 SKILL.md，剥离任何脚本/工具声明并限制长度。"""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("技能内容不能为空")

    name = (fallback_name or "自定义技能").strip()[:80]
    description = ""
    stages = _normalize_stages(fallback_stages or ["drafting"])
    stripped_fields: list[str] = []
    body = text

    match = _FRONTMATTER_RE.match(text)
    if match:
        header = match.group(1)
        body = text[match.end():].strip()
        for line in header.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or ":" not in stripped:
                continue
            key, val = stripped.split(":", 1)
            k = key.strip().lower()
            v = val.strip().strip("'\"")
            if k in _DISALLOWED_FRONTMATTER_KEYS:
                stripped_fields.append(k)
                continue
            if k == "name" and v:
                name = v[:80]
            elif k == "description" and v:
                description = v[:240]
            elif k in ("stage", "stages") and v:
                stages = _normalize_stages(v)

    if not body:
        raise ValueError("技能正文不能为空（frontmatter 之外需包含纯文本指引）")

    # 剥离可执行代码块（如 ```bash / ```sh / ```python），仅保留纯写作指引
    def _strip_exec_fence(m: re.Match[str]) -> str:
        lang = (m.group(1) or "").strip().lower()
        if lang in ("bash", "sh", "zsh", "powershell", "cmd", "python", "py", "js", "ts", "javascript", "typescript"):
            stripped_fields.append(f"code:{lang}")
            return ""
        return m.group(0)

    body = re.sub(r"```([A-Za-z0-9_-]+)\s*\n.*?```", _strip_exec_fence, body, flags=re.DOTALL).strip()
    if not body:
        raise ValueError("剥离可执行代码块后无剩余纯文本写作指引")

    truncated = len(body) > MAX_SKILL_CHARS
    if truncated:
        body = body[:MAX_SKILL_CHARS].strip()

    return {
        "ok": True,
        "id": f"skill-{uuid.uuid4().hex[:8]}",
        "name": name,
        "description": description,
        "stages": stages,
        "content": body,
        "enabled": True,
        "stripped_fields": sorted(set(stripped_fields)),
        "truncated": truncated,
    }


def normalize_stage_skills(raw_skills: object) -> list[dict[str, Any]]:
    """校验并清洗挂载在作品上的分阶段纯提示词技能列表。"""
    if not isinstance(raw_skills, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_skills):
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        parsed = parse_prompt_skill_markdown(
            content,
            fallback_name=str(item.get("name") or f"技能{idx + 1}"),
            fallback_stages=item.get("stages") if isinstance(item.get("stages"), list) else None,
        )
        skill_id = str(item.get("id") or parsed["id"]).strip()[:48]
        out.append({
            "id": skill_id,
            "name": str(item.get("name") or parsed["name"]).strip()[:80],
            "description": str(item.get("description") or parsed["description"]).strip()[:240],
            "stages": _normalize_stages(item.get("stages") or parsed["stages"]),
            "content": parsed["content"],
            "enabled": bool(item.get("enabled", True)),
        })
        if len(out) >= MAX_SKILLS_PER_STORY:
            break
    return out


def get_story_stage_skills(story: Any) -> list[dict[str, Any]]:
    parsed = parse_constraint(getattr(story, "style_constraint", None))
    return normalize_stage_skills(parsed.get("stage_skills") or [])


def save_story_stage_skills(story: Any, raw_skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parsed = parse_constraint(getattr(story, "style_constraint", None))
    cleaned = normalize_stage_skills(raw_skills)
    parsed["stage_skills"] = cleaned
    story.style_constraint = dump_constraint(parsed)
    return cleaned


def render_skills_for_stage(story: Any, stage: str, *, limit: int = 2400) -> str:
    """提取绑定到指定阶段且启用的纯提示词技能文本。"""
    if stage not in VALID_STAGES:
        return ""
    blocks: list[str] = []
    total = 0
    for skill in get_story_stage_skills(story):
        if not skill.get("enabled", True):
            continue
        if stage not in (skill.get("stages") or []):
            continue
        block = f"### {skill['name']}\n{skill['content']}"
        if total + len(block) > limit:
            remaining = limit - total
            if remaining > 60:
                blocks.append(block[:remaining].strip())
            break
        blocks.append(block)
        total += len(block)
    return "\n\n".join(blocks).strip()
