"""Canonical role/name map from the story blueprint — deterministic, zero LLM.

The planner keeps named characters in ``characters_state``, but kinship roles such
as "姐姐林岚" often live only in ``premise``.  Those names still must not change
in prose.  This module extracts the role -> name pairs, builds a compact prompt
block, and detects a role being renamed (e.g. 设定「姐姐林岚」, 正文「姐姐叫顾湘」).
"""
from __future__ import annotations

import re

_ROLE_WORDS = (
    "姐姐", "哥哥", "妹妹", "弟弟", "母亲", "父亲", "妈妈", "爸爸",
    "妻子", "丈夫", "未婚妻", "未婚夫", "女儿", "儿子", "爷爷", "奶奶",
    "师父", "师傅", "老板", "司机", "刑警队长", "同事", "搭档", "叔叔", "阿姨",
)
# A captured 3-char candidate commonly ends with a verb/particle ("林岚失").
_STOP_EDGE = frozenset(
    "因是在的被将已又也就没和与对把让给从向到为要会能可想说看走来去世年岁前时后里中外上下"
    "失踪叫名做成为着过了嫁娶离回出进住到死活着"
)
_NAME_CHARS = re.compile(r"[\u4e00-\u9fff]{2,3}")
_ROLE_RE = re.compile("|".join(re.escape(role) for role in sorted(_ROLE_WORDS, key=len, reverse=True)))


def _valid_name(candidate: str) -> str | None:
    """Pick the 2–3 char name prefix; trim a trailing verb/punctuation if needed."""
    match = re.match(r"[\u4e00-\u9fff]{2,3}", candidate or "")
    if not match:
        return None
    candidate = match.group(0)
    if len(candidate) < 2:
        return None
    if candidate[0] in _STOP_EDGE:
        return None
    if candidate[-1] not in _STOP_EDGE:
        return candidate
    trimmed = candidate[:-1]
    if len(trimmed) >= 2 and trimmed[-1] not in _STOP_EDGE:
        return trimmed
    return None


def _name_after(text: str, start: int, known: set[str]) -> str | None:
    """Read the name right after a role word, preferring a known roster name."""
    tail = re.sub(r"^\s*(?:名字叫|名叫|叫做|叫|是|名为)\s*", "", text[start:start + 8])
    for length in (3, 2):
        candidate = tail[:length]
        if len(candidate) != length:
            continue
        if any(candidate.startswith(name) and len(name) >= 2 for name in known):
            return next(name for name in known if candidate.startswith(name) and len(name) >= 2)
    return _valid_name(tail[:3]) or _valid_name(tail[:2])


def canon_roles(bp: dict | None) -> dict[str, str]:
    """Role word -> canonical name, e.g. {"姐姐": "林岚"}.

    Sources: ``characters_state`` names + role/name mentions in ``premise``.
    Only role words whose following text yields a plausible Chinese name are kept.
    """
    bp = bp or {}
    known = {
        str(c.get("name") or "").strip()
        for c in (bp.get("characters_state") or [])
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    }
    premise = str(bp.get("premise") or "")
    roles: dict[str, str] = {}
    for match in _ROLE_RE.finditer(premise):
        role = match.group(0)
        if role in roles:
            continue
        name = _name_after(premise, match.end(), known)
        if name:
            roles[role] = name
    return roles


def canon_names(bp: dict | None) -> list[str]:
    """All canonical names: roster + role names."""
    bp = bp or {}
    names = [
        str(c.get("name") or "").strip()
        for c in (bp.get("characters_state") or [])
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    ]
    names += list(canon_roles(bp).values())
    return list(dict.fromkeys(name for name in names if len(name) >= 2))


def canon_prompt_block(bp: dict | None) -> str:
    """A compact, non-negotiable canon block for the writer prompt."""
    bp = bp or {}
    roles = canon_roles(bp)
    names = canon_names(bp)
    if not roles and not names:
        return ""
    lines = ["【设定硬约束（本章不得违反）】"]
    for role, name in roles.items():
        lines.append(f"- {role}的名字是「{name}」，不得改成别的名字。")
    if names:
        lines.append(f"- 具名人物只使用：{'、'.join(names)}。")
    lines.append("- 不要给亲属、同事、路人临时起新名字；需要新角色时用身份描述（如「值班员」）。")
    return "\n".join(lines)


def role_name_mismatches(
    text: str, roles: dict[str, str], registered: set[str] | None = None,
) -> list[dict[str, str]]:
    """Find a role that is followed by a different name in prose.

    ``text`` is plain prose (tags stripped). A role followed by "的/在/说" etc.
    yields no name and is not a mismatch.
    """
    registered = registered or set()
    findings: list[dict[str, str]] = []
    for role, expected in roles.items():
        if not role or not expected:
            continue
        for match in re.finditer(re.escape(role), text):
            name = _name_after(text, match.end(), registered | {expected})
            if not name or name == expected:
                continue
            if name in registered:
                # Another real character's name after a kinship word still reads wrong,
                # but a deterministic replace would damage that character; report only.
                findings.append({"role": role, "expected": expected, "written": name, "sentence": _sentence(text, match.start())})
                continue
            findings.append({"role": role, "expected": expected, "written": name, "sentence": _sentence(text, match.start())})
    return findings


def _sentence(text: str, index: int) -> str:
    start = max(text.rfind(mark, 0, index) for mark in "。！？\n") + 1
    ends = [text.find(mark, index) for mark in "。！？\n"]
    end = min((pos for pos in ends if pos >= 0), default=len(text))
    return text[start:end + 1][:120]
