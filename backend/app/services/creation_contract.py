"""建书契约：把一次开书确认的内容整理成可长期引用的稳定身份。

LLM 负责写故事、人物和伏笔；服务端负责给这些对象分配 ID。之后大纲重排、
改名、插入章节或正文抽取，都必须通过这些 ID 找到同一个对象，而不是靠姓名
包含关系猜。完整契约保存在 ``story_bible.creation_contract``，蓝图只保存
当前写作需要的投影。
"""
from __future__ import annotations

import re
import uuid
from copy import deepcopy
from typing import Any


CONTRACT_VERSION = 1

_PROFILE_BUDGETS: dict[str, dict[str, int]] = {
    "short": {
        "core_characters": 4,
        "foreshadowing_plan": 8,
        "active_foreshadowing": 4,
    },
    "medium": {
        "core_characters": 10,
        "foreshadowing_plan": 15,
        "active_foreshadowing": 8,
    },
    "long": {
        "core_characters": 18,
        "foreshadowing_plan": 24,
        "active_foreshadowing": 12,
    },
    "script": {
        "core_characters": 8,
        "foreshadowing_plan": 10,
        "active_foreshadowing": 6,
    },
}


def _text(value: object, limit: int | None = None) -> str:
    out = str(value or "").strip()
    return out[:limit] if limit else out


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def new_contract_id(prefix: str) -> str:
    """供蓝图增量补章等非建书入口分配同类稳定 ID。"""
    return _new_id(prefix)


def _normalise_name(value: object) -> str:
    return re.sub(r"\s+", "", _text(value)).casefold()


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _profile_budgets(profile: dict[str, Any] | None) -> dict[str, int]:
    profile_id = str((profile or {}).get("id") or "long")
    return deepcopy(_PROFILE_BUDGETS.get(profile_id, _PROFILE_BUDGETS["long"]))


def _legacy_characters(bible: dict[str, Any]) -> list[dict[str, Any]]:
    """把旧圣经的三类角色入口归一成同一种原始卡。"""
    out: list[dict[str, Any]] = []
    protagonist = bible.get("protagonist")
    if isinstance(protagonist, dict) and _text(protagonist.get("name")):
        out.append({**protagonist, "role_type": "protagonist", "role": "protagonist"})
    for item in bible.get("supporting_cast") or []:
        if isinstance(item, dict) and _text(item.get("name")):
            out.append({
                **item,
                "role_type": "supporting",
                "role": _text(item.get("role")) or "supporting",
            })
    for item in bible.get("emotion_agents") or []:
        if isinstance(item, dict) and _text(item.get("name")):
            out.append({
                **item,
                "role_type": "emotion_agent",
                "role": "emotion_agent",
                "function": item.get("feedback") or item.get("function") or "",
            })
    return out


def _character_profile(raw: dict[str, Any]) -> dict[str, str]:
    nested = raw.get("profile") if isinstance(raw.get("profile"), dict) else {}
    keys = (
        "personality", "motivation", "starting_state", "arc", "fear", "desire",
        "inner_conflict", "pain_point", "drive", "speech", "mannerism", "senses", "role", "function", "contempt",
        "feedback", "habit",
    )
    profile: dict[str, str] = {}
    for key in keys:
        value = _text(nested.get(key) if nested.get(key) is not None else raw.get(key))
        if value:
            profile[key] = value
    return profile


def _normalise_scope(value: object, profile_id: str) -> str:
    raw = _text(value).lower()
    if raw in {"story", "book", "long", "short", "全书"}:
        return "story"
    if raw in {"volume", "卷"}:
        return "volume"
    if raw in {"stage", "phase", "阶段"}:
        return "stage"
    return "stage" if profile_id in {"medium", "script"} else "story"


def _normalise_fs_status(value: object) -> str:
    raw = _text(value).lower()
    if raw in {"resolved", "paid_off", "completed", "已收", "已回收"}:
        return "resolved"
    if raw in {"active", "live", "已埋", "active"}:
        return "active"
    if raw in {"dormant", "暂停"}:
        return "dormant"
    if raw in {"dropped", "废弃", "已弃"}:
        return "dropped"
    return "planned"


def _normalise_volumes(
    volumes: list[dict[str, Any]] | None,
    existing: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    old_volumes = (existing or {}).get("volumes") or []
    old_by_id = {
        str(v.get("volume_id")): v
        for v in old_volumes
        if isinstance(v, dict) and v.get("volume_id")
    }
    old_by_name = {
        _normalise_name(v.get("name")): v
        for v in old_volumes
        if isinstance(v, dict) and _normalise_name(v.get("name"))
    }
    out: list[dict[str, Any]] = []
    chapter_number = 0
    for vi, raw_vol in enumerate(volumes or [], 1):
        if not isinstance(raw_vol, dict):
            continue
        name = _text(raw_vol.get("volume") or raw_vol.get("name") or f"第{vi}卷", 120)
        old_vol = old_by_id.get(_text(raw_vol.get("volume_id"))) or old_by_name.get(_normalise_name(name)) or {}
        old_chapters = [c for c in (old_vol.get("chapters") or []) if isinstance(c, dict)]
        old_ch_by_id = {
            _text(c.get("chapter_id")): c for c in old_chapters if c.get("chapter_id")
        }
        old_ch_by_num = {
            _as_int(c.get("number")): c for c in old_chapters if _as_int(c.get("number"))
        }
        old_ch_by_name = {
            _normalise_name(c.get("name")): c for c in old_chapters if _normalise_name(c.get("name"))
        }
        chapters: list[dict[str, Any]] = []
        for raw_ch in raw_vol.get("chapters") or []:
            if not isinstance(raw_ch, dict):
                continue
            chapter_number += 1
            number = _as_int(raw_ch.get("number")) or chapter_number
            chapter_number = max(chapter_number, number)
            chapter_name = _text(raw_ch.get("name") or f"第{number}章", 120)
            old_ch = (
                old_ch_by_id.get(_text(raw_ch.get("chapter_id")))
                or old_ch_by_num.get(number)
                or old_ch_by_name.get(_normalise_name(chapter_name))
                or {}
            )
            chapters.append({
                "chapter_id": _text(raw_ch.get("chapter_id") or old_ch.get("chapter_id"))
                or _new_id("ch"),
                "number": number,
                "name": chapter_name,
                "summary": _text(raw_ch.get("summary") or old_ch.get("summary"), 600),
                "story": _text(raw_ch.get("story") or old_ch.get("story"), 1000),
                "beat_ids": [
                    _text(x) for x in (raw_ch.get("beat_ids") or old_ch.get("beat_ids") or [])
                    if _text(x)
                ],
            })
        out.append({
            "volume_id": _text(raw_vol.get("volume_id") or old_vol.get("volume_id"))
            or _new_id("vol"),
            "name": name,
            "goal": _text(raw_vol.get("goal") or old_vol.get("goal"), 600),
            "opponents": _text(raw_vol.get("opponents") or old_vol.get("opponents"), 300),
            "cost": _text(raw_vol.get("cost") or old_vol.get("cost"), 300),
            "climax": _text(raw_vol.get("climax") or old_vol.get("climax"), 600),
            "next_entry": _text(raw_vol.get("next_entry") or old_vol.get("next_entry"), 300),
            "chapters": chapters,
        })
    return out


def _character_id_for_name(
    name: str,
    characters: list[dict[str, Any]],
) -> str | None:
    needle = _normalise_name(name)
    if not needle:
        return None
    for character in characters:
        names = [_normalise_name(character.get("name"))]
        names.extend(_normalise_name(alias) for alias in character.get("aliases") or [])
        if needle in names:
            return _text(character.get("character_id"))
    return None


def _chapter_id_for_number(
    number: object,
    volumes: list[dict[str, Any]],
) -> str | None:
    wanted = _as_int(number)
    if not wanted:
        return None
    for volume in volumes:
        for chapter in volume.get("chapters") or []:
            if _as_int(chapter.get("number")) == wanted:
                return _text(chapter.get("chapter_id"))
    return None


def normalize_creation_contract(
    bible: dict[str, Any] | None,
    volumes: list[dict[str, Any]] | None,
    *,
    profile: dict[str, Any] | None = None,
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成/更新稳定建书契约；已有 ID 优先保留。"""
    source = deepcopy(existing or (bible or {}).get("creation_contract") or {})
    if not isinstance(source, dict):
        source = {}
    bible = bible or {}
    profile_id = _text((profile or {}).get("id") or source.get("profile_id") or "long")
    contract_id = _text(source.get("contract_id")) or _new_id("cc")

    normalized_volumes = _normalise_volumes(volumes, source)
    old_characters = [
        c for c in (source.get("characters") or []) if isinstance(c, dict)
    ]
    old_by_id = {
        _text(c.get("character_id")): c for c in old_characters if c.get("character_id")
    }
    old_by_name = {
        _normalise_name(c.get("name")): c for c in old_characters if _normalise_name(c.get("name"))
    }
    characters: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    # 编辑故事圣经时，legacy 字段是本次提交的内容，source 只提供旧 ID。
    # 因此 legacy 先参与匹配；source 中只保留本次没有提交的契约专属角色。
    legacy_characters = _legacy_characters(bible)
    raw_characters = list(legacy_characters)
    legacy_names = {_normalise_name(c.get("name")) for c in legacy_characters}
    raw_characters.extend(
        c for c in (source.get("characters") or [])
        if isinstance(c, dict) and _normalise_name(c.get("name")) not in legacy_names
    )
    for raw in raw_characters:
        if not isinstance(raw, dict):
            continue
        name = _text(raw.get("name"), 80)
        key = _normalise_name(name)
        if not name or key in seen_names:
            continue
        seen_names.add(key)
        old = old_by_id.get(_text(raw.get("character_id"))) or old_by_name.get(key) or {}
        aliases = [
            _text(alias, 40) for alias in (raw.get("aliases") or old.get("aliases") or [])
            if _text(alias)
        ]
        profile_data = _character_profile({**old, **raw})
        role = _text(raw.get("role") or old.get("role") or "supporting", 80)
        role_type = _text(raw.get("role_type") or old.get("role_type"))
        if not role_type:
            if role == "protagonist":
                role_type = "protagonist"
            elif role == "emotion_agent":
                role_type = "emotion_agent"
            elif any(word in role for word in ("反派", "宿敌", "对手", "敌")):
                role_type = "antagonist"
            else:
                role_type = "supporting"
        characters.append({
            "character_id": _text(raw.get("character_id") or old.get("character_id"))
            or _new_id("char"),
            "role": role,
            "role_type": role_type,
            "name": name,
            "aliases": list(dict.fromkeys(aliases)),
            "profile": profile_data,
            "initial_state": _text(
                raw.get("initial_state") or raw.get("starting_state")
                or old.get("initial_state") or raw.get("state"),
                300,
            ),
            "locked_fields": list(dict.fromkeys(
                _text(x) for x in (raw.get("locked_fields") or old.get("locked_fields") or [])
                if _text(x)
            )),
            "status": _text(raw.get("status") or old.get("status") or "confirmed", 20),
        })

    foreshadowing: list[dict[str, Any]] = []
    old_fs = [f for f in (source.get("foreshadowing") or []) if isinstance(f, dict)]
    old_fs_by_id = {
        _text(f.get("foreshadow_id")): f for f in old_fs if f.get("foreshadow_id")
    }
    old_fs_by_seed = {
        _normalise_name(f.get("seed")): f for f in old_fs if _normalise_name(f.get("seed"))
    }
    legacy_fs = [
        f for f in (bible.get("foreshadowing_plan") or []) if isinstance(f, dict)
    ]
    raw_fs = list(legacy_fs)
    legacy_fs_ids = {
        _normalise_name(f.get("seed") or f.get("name")) for f in legacy_fs
    }
    raw_fs.extend(
        f for f in old_fs
        if _normalise_name(f.get("seed") or f.get("name")) not in legacy_fs_ids
    )
    for raw in raw_fs:
        if not isinstance(raw, dict):
            continue
        seed = _text(raw.get("seed") or raw.get("name"), 300)
        if not seed:
            continue
        old = (
            old_fs_by_id.get(_text(raw.get("foreshadow_id")))
            or old_fs_by_seed.get(_normalise_name(seed))
            or {}
        )
        owner_id = _text(raw.get("owner_character_id") or old.get("owner_character_id"))
        if not owner_id:
            owner_id = _character_id_for_name(
                _text(raw.get("owner") or raw.get("owner_name")), characters,
            ) or ""
        setup_number = _as_int(raw.get("setup_chapter") or old.get("setup_chapter"))
        payoff_number = _as_int(raw.get("payoff_chapter") or old.get("payoff_chapter"))
        setup_id = _text(raw.get("setup_chapter_id") or old.get("setup_chapter_id"))
        payoff_id = _text(raw.get("payoff_chapter_id") or old.get("payoff_chapter_id"))
        echo_numbers = [
            number for number in (
                _as_int(x) for x in (raw.get("echo_chapters") or old.get("echo_chapters") or [])
            )
            if number
        ]
        echo_ids = [
            _text(x) for x in (raw.get("echo_chapter_ids") or old.get("echo_chapter_ids") or [])
            if _text(x)
        ]
        if not setup_id:
            setup_id = _chapter_id_for_number(setup_number, normalized_volumes) or ""
        if not payoff_id:
            payoff_id = _chapter_id_for_number(payoff_number, normalized_volumes) or ""
        if not echo_ids:
            echo_ids = [
                chapter_id for number in echo_numbers
                if (chapter_id := _chapter_id_for_number(number, normalized_volumes))
            ]
        foreshadowing.append({
            "foreshadow_id": _text(raw.get("foreshadow_id") or old.get("foreshadow_id"))
            or _new_id("fs"),
            "seed": seed,
            "scope": _normalise_scope(raw.get("scope") or old.get("scope"), profile_id),
            "setup_chapter_id": setup_id,
            "setup_chapter": setup_number,
            "echo_chapter_ids": echo_ids,
            "echo_chapters": echo_numbers,
            "payoff_chapter_id": payoff_id,
            "payoff_chapter": payoff_number,
            "payoff": _text(raw.get("payoff") or old.get("payoff"), 500),
            "owner_character_id": owner_id,
            "owner": _text(raw.get("owner") or old.get("owner"), 80),
            "status": _normalise_fs_status(raw.get("status") or old.get("status")),
        })

    beats: list[dict[str, Any]] = []
    old_beats = [b for b in (source.get("beats") or []) if isinstance(b, dict)]
    old_beat_by_id = {
        _text(b.get("beat_id")): b for b in old_beats if b.get("beat_id")
    }
    for raw in bible.get("beats") or source.get("beats") or []:
        if not isinstance(raw, dict):
            continue
        old = old_beat_by_id.get(_text(raw.get("beat_id"))) or {}
        beats.append({
            "beat_id": _text(raw.get("beat_id") or old.get("beat_id")) or _new_id("beat"),
            "volume_id": _text(raw.get("volume_id") or old.get("volume_id")),
            "chapter_start_id": _text(raw.get("chapter_start_id") or old.get("chapter_start_id")),
            "chapter_end_id": _text(raw.get("chapter_end_id") or old.get("chapter_end_id")),
            "emotion": _text(raw.get("emotion") or old.get("emotion"), 300),
            "turn": _text(raw.get("turn") or old.get("turn"), 500),
            "cost": _text(raw.get("cost") or old.get("cost"), 500),
            "hook": _text(raw.get("hook") or old.get("hook"), 500),
        })

    mainline = bible.get("mainline") if isinstance(bible.get("mainline"), dict) else {}
    full_story = _text(
        bible.get("full_story") or source.get("full_story") or bible.get("story_overview"),
        20_000,
    )
    if not full_story and mainline:
        # 老版圣经只有主线三段式；补成可读的旧版故事总览，明确标注来源，
        # 不冒充新版模型生成的完整故事。
        parts = [
            f"开局：{_text(mainline.get('opening'))}",
            f"中期：{_text(mainline.get('midpoint'))}",
            f"结局：{_text(mainline.get('ending'))}",
        ]
        full_story = "（旧版主线补全）\n" + "\n".join(p for p in parts if not p.endswith("："))
    return {
        "contract_version": CONTRACT_VERSION,
        "contract_id": contract_id,
        "profile_id": profile_id,
        "full_story": full_story,
        "mainline": deepcopy(mainline),
        "characters": characters,
        "foreshadowing": foreshadowing,
        "volumes": normalized_volumes,
        "beats": beats,
        "budgets": {
            **(source.get("budgets") or {}),
            **_profile_budgets(profile),
        },
    }


def attach_creation_contract(
    bible: dict[str, Any] | None,
    volumes: list[dict[str, Any]] | None,
    *,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """在圣经上挂契约，并返回同一个 bible（方便调用方直接使用）。"""
    out = dict(bible or {})
    out["creation_contract"] = normalize_creation_contract(
        out, volumes, profile=profile, existing=out.get("creation_contract"),
    )
    if out["creation_contract"].get("full_story") and not out.get("full_story"):
        out["full_story"] = out["creation_contract"]["full_story"]
    return out


def volumes_from_outline_nodes(nodes: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把 plots 树转成契约用的卷章数组（服务端 ID 由 normalize 分配）。"""
    children: dict[str | None, list[dict[str, Any]]] = {}
    for node in nodes or []:
        if isinstance(node, dict):
            children.setdefault(node.get("parentId"), []).append(node)
    for items in children.values():
        items.sort(key=lambda item: item.get("order") or 0)
    roots = children.get(None, [])
    volumes: list[dict[str, Any]] = []
    chapter_number = 0
    for root in roots:
        chapters: list[dict[str, Any]] = []
        for node in children.get(root.get("id"), []):
            chapter_number += 1
            text = _text(node.get("text"))
            name, _, summary = text.partition("：")
            chapters.append({
                "number": chapter_number,
                "name": name.strip() or f"第{chapter_number}章",
                "summary": summary.strip(),
            })
        volumes.append({
            "volume": _text(root.get("text") or f"第{len(volumes) + 1}卷"),
            "chapters": chapters,
        })
    return volumes


def volumes_from_blueprint(bp: dict[str, Any] | None) -> list[dict[str, Any]]:
    """把蓝图 acts 还原成契约输入，保留已有卷章 ID。"""
    out: list[dict[str, Any]] = []
    length_type = (bp or {}).get("length_type") or "long"
    for act in (bp or {}).get("acts") or []:
        if not isinstance(act, dict):
            continue
        source_volumes = (act.get("volumes") or [act]) if length_type == "long" else [act]
        for vol in source_volumes or []:
            if not isinstance(vol, dict):
                continue
            out.append({
                "volume_id": vol.get("volume_id") or act.get("volume_id"),
                "volume": vol.get("name") or act.get("name") or f"第{len(out) + 1}卷",
                "goal": vol.get("goal") or act.get("goal"),
                "opponents": vol.get("opponents") or act.get("opponents"),
                "cost": vol.get("cost") or act.get("cost"),
                "climax": vol.get("climax") or act.get("climax"),
                "next_entry": vol.get("next_entry") or act.get("next_entry"),
                "chapters": [
                    {
                        "chapter_id": ch.get("chapter_id"),
                        "number": ch.get("number"),
                        "name": ch.get("name"),
                        "summary": ch.get("summary"),
                        "story": ch.get("story"),
                        "beat_ids": ch.get("beat_ids"),
                    }
                    for ch in (vol.get("chapters") or [])
                    if isinstance(ch, dict)
                ],
            })
    return out
