"""Canonical role/name map from the story blueprint — deterministic, zero LLM.

The planner keeps named characters in ``characters_state``, but kinship roles such
as "姐姐林岚" often live only in ``premise``.  Those names still must not change
in prose.  This module extracts the role -> name pairs, builds a compact prompt
block, and detects a role being renamed (e.g. 设定「姐姐林岚」, 正文「姐姐叫顾湘」).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

_ROLE_WORDS = (
    "姐姐", "哥哥", "妹妹", "弟弟", "母亲", "父亲", "妈妈", "爸爸",
    "妻子", "丈夫", "未婚妻", "未婚夫", "女儿", "儿子", "爷爷", "奶奶",
    "叔叔", "阿姨",
)
# A captured 3-char candidate commonly ends with a verb/particle ("林岚失").
_STOP_EDGE = frozenset(
    "因是在的被将已又也就没和与对把让给从向到为要会能可想说看走来去世年岁前时后里中外上下"
    "失踪叫名做成为着过了嫁娶离回出进住到死活着"
    "推问笑站转拿坐躺听喊哭叹答盯望点抬低拍打敲按拉跑跳踢抓握放开关"
)
# 「姐姐是护士」「老板点头」不是名字；误读后全局替换会改坏正文。
_NON_NAME_WORDS = frozenset({
    "护士", "医生", "警察", "老师", "老板", "司机", "同事", "刑警", "队长",
    "经理", "律师", "学生", "工人", "农民", "服务员", "保安", "前台", "病人",
    "患者", "女人", "男人", "老人", "孩子", "姑娘", "小伙子", "母亲", "父亲",
    "姐姐", "哥哥", "妹妹", "弟弟", "邻居", "亲戚", "朋友", "同学",
    "明天", "今天", "昨天", "现在", "刚才", "以后", "之前", "之后", "后来",
    "这里", "那里", "自己", "大家", "什么", "怎么", "因为", "所以", "但是",
    "然后", "接着", "于是", "终于", "突然", "忽然", "一直", "已经", "正在",
})
_NAME_CHARS = re.compile(r"[\u4e00-\u9fff]{2,3}")
_ROLE_RE = re.compile("|".join(re.escape(role) for role in sorted(_ROLE_WORDS, key=len, reverse=True)))


def _valid_name(candidate: str) -> str | None:
    """Pick the 2–3 char name prefix; trim a trailing verb/punctuation if needed."""
    match = re.match(r"[\u4e00-\u9fff]{2,3}", candidate or "")
    if not match:
        return None
    candidate = match.group(0)
    if len(candidate) < 2 or candidate in _NON_NAME_WORDS:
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
    tail = re.sub(r"^\s*(?:名字叫|名叫|叫做|叫|名为)\s*", "", text[start:start + 8])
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


def canon_names(bp: dict | None, bible: dict | None = None) -> list[str]:
    """All canonical names: roster + role names + bible protagonist."""
    bp = bp or {}
    names = [
        str(c.get("name") or "").strip()
        for c in (bp.get("characters_state") or [])
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    ]
    names += list(canon_roles(bp).values())
    if isinstance(bible, dict):
        hero = str((bible.get("protagonist") or {}).get("name") or "").strip()
        if hero:
            names.append(hero)
    return list(dict.fromkeys(name for name in names if len(name) >= 2))


@dataclass(frozen=True)
class CanonSnapshot:
    """A versioned, run-scoped view of the setting contract."""

    version: str
    roles: dict[str, str]
    names: tuple[str, ...]
    aliases: dict[str, tuple[str, ...]]
    visible_after: dict[str, int] = field(default_factory=dict)

    def visible_names(self, chapter_number: int | None = None) -> tuple[str, ...]:
        if not chapter_number:
            return self.names
        return tuple(
            name for name in self.names
            if self.visible_after.get(name, 0) <= chapter_number
        )

    def prompt_block(self, chapter_number: int | None = None) -> str:
        names = self.visible_names(chapter_number)
        visible = set(names)
        roles = {role: name for role, name in self.roles.items() if name in visible}
        if not roles and not names:
            return ""
        lines = ["【设定硬约束（本章不得违反）】"]
        for role, name in roles.items():
            lines.append(f"- {role}的名字是「{name}」，不得改成别的名字。")
        if names:
            lines.append(f"- 具名人物只使用：{'、'.join(names)}。")
        lines.append("- 不要给亲属、同事、路人临时起新名字；需要新角色时用身份描述（如「值班员」）。")
        return "\n".join(lines)

    def validate(self, text: str) -> list[dict[str, str]]:
        return role_name_mismatches(
            text,
            self.roles,
            set(self.names),
            {name: set(aliases) for name, aliases in self.aliases.items()},
        )


def build_canon_snapshot(bp: dict | None, bible: dict | None = None) -> CanonSnapshot:
    bp = bp or {}
    roles = canon_roles(bp)
    names = canon_names(bp, bible)
    aliases_raw = bp.get("aliases") or {}
    aliases: dict[str, tuple[str, ...]] = {}
    if isinstance(aliases_raw, dict):
        for name, values in aliases_raw.items():
            if isinstance(values, (list, tuple)):
                aliases[str(name)] = tuple(str(v).strip() for v in values if str(v).strip())
    if isinstance(bible, dict):
        hero = str((bible.get("protagonist") or {}).get("name") or "").strip()
        hero_aliases = (bible.get("protagonist") or {}).get("aliases") or []
        if hero and isinstance(hero_aliases, (list, tuple)):
            aliases.setdefault(hero, tuple(str(v).strip() for v in hero_aliases if str(v).strip()))
    visible_after: dict[str, int] = {}
    for entry in (bp.get("characters_state") or []):
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        chapter = entry.get("first_chapter", entry.get("introduced_chapter", entry.get("chapter")))
        if name and isinstance(chapter, int) and chapter > 0:
            visible_after[name] = chapter
    payload = json.dumps(
        {"roles": roles, "names": names, "aliases": aliases, "visible_after": visible_after},
        ensure_ascii=False, sort_keys=True, default=list,
    )
    version = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return CanonSnapshot(
        version=version, roles=roles, names=tuple(names),
        aliases=aliases, visible_after=visible_after,
    )


def canon_prompt_block(bp: dict | None, bible: dict | None = None) -> str:
    """A compact, non-negotiable canon block for the writer prompt."""
    bp = bp or {}
    roles = canon_roles(bp)
    names = canon_names(bp, bible)
    if not roles and not names:
        return ""
    lines = ["【设定硬约束（本章不得违反）】"]
    for role, name in roles.items():
        lines.append(f"- {role}的名字是「{name}」，不得改成别的名字。")
    if names:
        lines.append(f"- 具名人物只使用：{'、'.join(names)}。")
    lines.append("- 不要给亲属、同事、路人临时起新名字；需要新角色时用身份描述（如「值班员」）。")
    return "\n".join(lines)


def _explicit_or_known_name(text: str, start: int, known: set[str]) -> str | None:
    """Only trust an explicit naming cue or a known roster name in prose.

    Bare text after a role is too often a profession/relationship ("姐姐是护士").
    """
    tail = text[start:start + 12]
    cue = re.match(r"\s*(?:名字叫|名叫|叫做|叫|名为)\s*", tail)
    if cue:
        return _valid_name(tail[cue.end():cue.end() + 3])
    rest = tail.lstrip()
    for name in known:
        if len(name) >= 2 and rest.startswith(name):
            return name
    # 裸错名兜底：角色后紧跟两字人名 + 动作/停用字（如「姐姐顾湘推门」）。
    # 只接受第三字落在停用集且两字词不在身份/时间词表的候选，避免「姐姐是护士」误报。
    if len(rest) >= 3:
        two = rest[:2]
        third = rest[2]
        if (
            two not in _NON_NAME_WORDS
            and two[0] not in _STOP_EDGE
            and two[1] not in _STOP_EDGE
            and third in _STOP_EDGE
        ):
            return two
    return None


def role_name_mismatches(
    text: str, roles: dict[str, str], registered: set[str] | None = None,
    aliases: dict[str, set[str]] | None = None,
) -> list[dict[str, str]]:
    """Find a role that is followed by a different name in prose.

    ``text`` is plain prose (tags stripped). A role followed by "的/在/说" etc.
    yields no name and is not a mismatch. Bare unknown words are not treated as
    names unless preceded by an explicit naming cue. Accepted aliases of the
    expected name do not count as a mismatch.
    """
    registered = registered or set()
    aliases = aliases or {}
    findings: list[dict[str, str]] = []
    for role, expected in roles.items():
        if not role or not expected:
            continue
        accepted = {expected} | set(aliases.get(expected) or ())
        for match in re.finditer(re.escape(role), text):
            name = _explicit_or_known_name(text, match.end(), registered | accepted)
            if not name or name in accepted:
                continue
            findings.append({
                "role": role, "expected": expected, "written": name,
                "sentence": _sentence(text, match.start()),
            })
    return findings


def _sentence(text: str, index: int) -> str:
    start = max(text.rfind(mark, 0, index) for mark in "。！？\n") + 1
    ends = [text.find(mark, index) for mark in "。！？\n"]
    end = min((pos for pos in ends if pos >= 0), default=len(text))
    return text[start:end + 1][:120]
