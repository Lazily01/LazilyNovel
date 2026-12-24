"""写作包（文风 / 平台 / 工作流）—— 结构化写作预设数据层。

为什么要有这一层（2026-10 结论）：
    向导里选「文风=热血爽文」「视角=第一人称」，此前只进规划 prompt 的一行文本，
    建书后不落任何字段：正文写作链路读的是故事圣经与 style_constraint，两者都收不到。
    结果是「用户选了，但只有规划那一次模型记得」。

    本模块把选项变成**工件**：
    - styles/    文风包：可执行指令（逐条） + 可判定参数（对话占比/句长/爽点间隔…）
    - platforms/ 平台包：字数区间、钩子位置、章末形态、开篇口径
    - workflows/ 工作流包：有序步骤 + 每步产出 + 落地状态（existing/prompt/todo）

    参数化是重点：一句「要热血」没法验收；dialogue_ratio=[0.35,0.55] 能验收，
    style_fingerprint / chapter_contract 才有阈值可用。

数据来源：LazilyNovel 内置原创预设，每个包 JSON 的 source 字段标明来源。
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from app.services.style_constraint_schema import (
    SCHEMA_VERSION,
    dump_constraint,
    parse_constraint,
)

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "writing_packs"

KIND_STYLES = "styles"
KIND_PLATFORMS = "platforms"
KIND_WORKFLOWS = "workflows"
_KINDS = (KIND_STYLES, KIND_PLATFORMS, KIND_WORKFLOWS)

# 6 个核心声音主档：前端文风选择器首屏优先展示，避免 24 个包真假声线混在一起。
FEATURED_STYLE_PACK_IDS: tuple[str, ...] = (
    "tomato-fast",
    "suspense-mystery",
    "romance-sweet",
    "guyan-elegant",
    "xuanhuan-levelup",
    "literary-restraint",
)

# 保留文学/古典意象的文风包与声音家族：不被「scene_draft 强制大白话/自动削比喻」一刀切。
FIGURATIVE_STYLE_PACK_IDS: frozenset[str] = frozenset({
    "literary-restraint",
    "guyan-elegant",
    "xianxia-classical",
    "fantasy-romance",
})
FIGURATIVE_VOICE_FAMILIES: frozenset[str] = frozenset({
    "literary-restraint",
    "classical-elegance",
})


def preserves_figurative_voice(
    constraint: dict[str, Any] | None = None,
    *,
    style_pack_id: str = "",
) -> bool:
    """判断作品是否属于应保留文学/古典意象与一定比喻密度的声线。"""
    data = constraint if isinstance(constraint, dict) else {}
    pid = (style_pack_id or str(data.get("style_pack_id") or "")).strip()
    if pid in FIGURATIVE_STYLE_PACK_IDS:
        return True
    if pid:
        try:
            from app.services.style_families import family_for_pack

            family = family_for_pack(pid)
            if family and str(family.get("id") or "") in FIGURATIVE_VOICE_FAMILIES:
                return True
        except Exception:  # noqa: BLE001
            pass
    cal = data.get("calibration")
    if isinstance(cal, dict) and cal.get("preserves_figurative") is True:
        return True
    prof = data.get("style_profile")
    if isinstance(prof, dict):
        pcal = prof.get("calibration")
        if isinstance(pcal, dict) and pcal.get("preserves_figurative") is True:
            return True
    return False


def _enrich_style_pack(data: dict[str, Any]) -> dict[str, Any]:
    """补全主档推荐标记、所属声音家族名称和同题试读样段（不改原文件）。"""
    pack = dict(data)
    pack_id = str(pack.get("id") or "")
    if pack_id in FEATURED_STYLE_PACK_IDS:
        pack["featured"] = True
        pack["featured_order"] = FEATURED_STYLE_PACK_IDS.index(pack_id) + 1
    else:
        pack.setdefault("featured", False)
    try:
        from app.services.style_families import family_for_pack, get_family

        family = get_family(str(pack.get("voice_family") or "")) or family_for_pack(pack_id)
        if family:
            pack.setdefault("voice_family_name", family.get("name") or "")
            if not pack.get("sample_excerpt") and family.get("sample_excerpt"):
                pack["sample_excerpt"] = family["sample_excerpt"]
    except Exception:
        pass
    return pack


def _load(kind: str) -> list[dict[str, Any]]:
    """读一类包（进程内缓存）。文件坏了只跳过该文件，不影响建书。"""
    folder = _DATA_DIR / kind
    if not folder.is_dir():
        logger.warning("写作包目录不存在: %s", folder)
        return []
    packs: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 一个坏文件不该拖垮整类
            logger.warning("写作包解析失败 %s: %s", path.name, exc)
            continue
        if not isinstance(data, dict) or not data.get("id"):
            continue
        data.setdefault("kind", kind)
        if kind == KIND_STYLES:
            data = _enrich_style_pack(data)
        packs.append(data)
    if kind == KIND_STYLES:
        packs.sort(
            key=lambda p: (
                0 if p.get("featured") else 1,
                int(p.get("featured_order") or 999),
                str(p.get("name") or ""),
            )
        )
    return packs


@lru_cache(maxsize=8)
def _cached(kind: str) -> tuple[dict[str, Any], ...]:
    return tuple(_load(kind))


def list_packs(kind: str | None = None, form: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """按类/形态列出包。form: novel / short / script。"""
    kinds: Iterable[str] = _KINDS if kind is None else (kind,)
    out: dict[str, list[dict[str, Any]]] = {}
    for k in kinds:
        # 返回浅拷贝：调用方（如 /api/writing-packs?with_body=false）会 pop 字段，
        # 不能污染进程级 lru_cache 里的原始 dict。
        packs = [dict(p) for p in _cached(k)]
        if form:
            packs = [p for p in packs if not p.get("forms") or form in p["forms"]]
        out[k] = packs
    return out


def get_pack(kind: str, pack_id: str) -> dict[str, Any] | None:
    if not pack_id:
        return None
    for pack in _cached(kind):
        if pack.get("id") == pack_id:
            return dict(pack)
    return None


def find_style_by_label(label: str) -> dict[str, Any] | None:
    """把历史中文标签（热血爽文 / 细腻文艺 / …）或包名/id 解析成风格包。

    前端旧草稿与已建作品里存的是中文短语，不能因为改成 pack 就认不出来。
    """
    text = (label or "").strip()
    if not text:
        return None
    low = text.lower()
    for pack in _cached(KIND_STYLES):
        keys = [pack.get("id", ""), pack.get("name", ""), pack.get("source_title", "")]
        keys += list(pack.get("aliases") or [])
        if any(k and (k == text or k.lower() == low) for k in keys):
            return pack
    # 退一步：标签命中数最多者（热血爽文 → 含「热血」「爽文」标签的玄幻/番茄包）
    best, best_hit = None, 0
    for pack in _cached(KIND_STYLES):
        tags = list(pack.get("tags") or [])
        hits = sum(1 for t in tags if t and t in text)
        if hits > best_hit:
            best, best_hit = pack, hits
    return best if best_hit >= 1 else None


def _format_param(value: Any) -> str:
    """包参数 → prompt 里可读的短文本。"""
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and all(isinstance(v, (int, float)) for v in value):
            return f"{value[0]}-{value[1]}"
        return "、".join(str(v) for v in value)
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def style_block(pack_id: str) -> str:
    """风格包 → 注入规划/材料 prompt 的文本段（与写章共用唯一数值口径）。"""
    pack = get_pack(KIND_STYLES, pack_id)
    if not pack:
        return ""
    lines = [f"【文风：{pack.get('name', '')}】"]
    lines += [f"- {item}" for item in (pack.get("instructions") or [])]
    params = pack.get("params") or {}
    vector: dict[str, Any] = {}
    try:
        from app.services.style_families import family_for_pack, resolve_voice_vector

        family = family_for_pack(pack_id)
        vector = resolve_voice_vector(pack_id, params)
        if family and vector:
            readable = ", ".join(f"{k}={_format_param(v)}" for k, v in vector.items())
            lines.append(f"【声音家族：{family.get('name')}（唯一数值口径）】{readable}")
    except Exception:  # noqa: BLE001 包缺家族数据不阻断规划
        vector = {}
    other_params = {
        key: value for key, value in params.items()
        if not (vector and key in ("dialogue_ratio", "simile_per_1000"))
    }
    if other_params:
        readable = ", ".join(f"{k}={_format_param(v)}" for k, v in other_params.items())
        lines.append(f"【可核对参数】{readable}")
    return "\n".join(lines)


def platform_block(platform_id: str) -> str:
    """平台包 → 注入规划/写章 prompt 的文本段。"""
    pack = get_pack(KIND_PLATFORMS, platform_id)
    if not pack:
        return ""
    params = pack.get("params") or {}
    notes = "；".join(pack.get("notes") or [])
    parts = [f"【目标平台：{pack.get('name', '')}（{pack.get('paywall', '')}）】"]
    if params:
        parts.append(", ".join(f"{k}={_format_param(v)}" for k, v in params.items()))
    if notes:
        parts.append(notes)
    return " | ".join(parts)


def find_platform_by_label(label: str) -> dict[str, Any] | None:
    """中文平台名（番茄/起点/七猫…）→ 平台包。建书时前端只带名字，不带 id。"""
    text = (label or "").strip()
    if not text:
        return None
    low = text.lower()
    for pack in _cached(KIND_PLATFORMS):
        keys = [pack.get("id", ""), pack.get("name", ""), pack.get("source_title", "")]
        keys += list(pack.get("aliases") or [])
        if any(k and (k == text or k.lower() == low) for k in keys):
            return pack
    return None


def build_constraint(
    *,
    tone: str = "",
    style_pack_id: str = "",
    platform_pack_id: str = "",
    platform_label: str = "",
) -> dict[str, Any] | None:
    """构造 story.style_constraint 的初值（与作者样章提取的 style_profile 可共存）。"""
    style_pack = get_pack(KIND_STYLES, style_pack_id) or find_style_by_label(tone)
    platform_pack = get_pack(KIND_PLATFORMS, platform_pack_id) or find_platform_by_label(platform_label)
    constraint: dict[str, Any] = {}
    # 用户明确选了包时，以包名作为权威文风名；规划模型返回的 style_note 只是描述，
    # 不能反过来覆盖用户选择，否则同一本书会出现“包规则是 A、作品文风名是 B”。
    resolved_tone = (
        (style_pack or {}).get("name", "").strip()
        or (tone or "").strip()
    )
    if resolved_tone:
        constraint["tone"] = resolved_tone
    if style_pack:
        constraint["style_pack_id"] = style_pack["id"]
        constraint["rules"] = list(style_pack.get("instructions") or [])
        constraint["params"] = dict(style_pack.get("params") or {})
        constraint["style_source"] = style_pack.get("source", "")
        # 把解析后的声音家族向量冻结进快照：家族数据以后更新，老作品口径不变。
        try:
            from app.services.style_families import resolve_voice_vector

            constraint["voice_vector"] = resolve_voice_vector(
                style_pack["id"], constraint["params"],
            )
        except Exception as exc:  # noqa: BLE001 向量解析失败不阻断建书
            logger.warning("文风向量快照失败 pack=%s: %s", style_pack["id"], exc)
    if platform_pack:
        constraint["platform_pack_id"] = platform_pack["id"]
        constraint["platform"] = platform_pack.get("name", "")
        constraint["platform_params"] = dict(platform_pack.get("params") or {})
    if constraint:
        constraint["schema_version"] = SCHEMA_VERSION
    return constraint or None


def creation_pack_block(
    *,
    style_pack_id: str = "",
    style_label: str = "",
    platform_pack_id: str = "",
    platform_label: str = "",
) -> str:
    """规划/材料生成阶段的写作包约束块。

    建书向导在生成大纲和创作材料时也必须看到完整规则；只给一个“番茄快节奏”
    标签，模型并不知道对话占比、段长、开篇类型这些可执行参数。
    """
    style_pack = get_pack(KIND_STYLES, style_pack_id) or find_style_by_label(style_label)
    platform_pack = (
        get_pack(KIND_PLATFORMS, platform_pack_id)
        or find_platform_by_label(platform_label)
    )
    blocks: list[str] = []
    if style_pack:
        blocks.append(style_block(str(style_pack["id"])))
    if platform_pack:
        blocks.append(platform_block(str(platform_pack["id"])))
    return "\n".join(block for block in blocks if block)


def merge_constraint(existing_json: str | None, incoming: dict[str, Any] | None) -> str | None:
    """把新包并进已有约束（保留作者样章提取出来的 style_profile）。"""
    if not incoming:
        return existing_json
    current = parse_constraint(existing_json)
    current.update(incoming)
    return dump_constraint(current)

def refresh_constraint(existing_json: str | None) -> str | None:
    """按当前文风/平台包重建已有约束，保留作者样章/手感等非包字段。

    返回 None 表示旧约束指向的文风/平台包已无法解析——不给上层「刷新成功」的
    假信号（否则会继续用旧 rules/params 并以为已升级）。坏 JSON 同样返回 None。
    """
    if not existing_json:
        return None
    parsed = parse_constraint(existing_json)
    if not parsed:
        # 区分「空对象」与「坏 JSON」：坏数据不能伪装成刷新成功
        try:
            raw = json.loads(existing_json)
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(raw, dict):
            return None
    incoming = build_constraint(
        tone=str(parsed.get("tone") or ""),
        style_pack_id=str(parsed.get("style_pack_id") or ""),
        platform_pack_id=str(parsed.get("platform_pack_id") or ""),
        platform_label=str(parsed.get("platform") or ""),
    ) or {}
    if parsed.get("style_pack_id") and not incoming.get("style_pack_id"):
        return None
    if parsed.get("platform_pack_id") and not incoming.get("platform_pack_id"):
        return None
    merged = dict(parsed)
    merged.update(incoming)
    if "style_profile" in parsed:
        merged["style_profile"] = parsed["style_profile"]
    if "tuning_rules" in parsed:
        merged["tuning_rules"] = parsed["tuning_rules"]
    return dump_constraint(merged)


def switch_style_pack(existing_json: str | None, style_pack_id: str) -> str | None:
    """一键采用另一文风声线：按新文风包重建 rules/params，保留平台与手感调校。

    采用内置声线时把旧的贴样章原文/提取配方移出当前文风（否则旧样章 few-shot 会压过
    新声线，出现「点了换声线但写出来还是旧味道」），但先归档备份，不静默丢失作者原文。
    返回 None 表示文风包不存在。
    """
    pack = get_pack("styles", style_pack_id)
    if not pack:
        return None
    parsed = parse_constraint(existing_json)
    incoming = build_constraint(
        tone=str(pack.get("name") or ""),
        style_pack_id=style_pack_id,
        platform_pack_id=str(parsed.get("platform_pack_id") or ""),
        platform_label=str(parsed.get("platform") or ""),
    ) or {}
    merged = dict(parsed)
    old_sample = str(merged.get("sample_excerpt") or "").strip()
    if old_sample:
        merged["sample_excerpt_archive"] = old_sample
    merged.pop("sample_excerpt", None)
    merged.pop("calibration", None)
    old_profile = parsed.get("style_profile")
    if isinstance(old_profile, dict):
        # 只要还留着作者样章配方（recipe/extracted/fingerprint），就会压过新声线；
        # 整体归档后清掉。注意：只删 extracted 会漏掉 recipe（_style_sources 直接读 recipe）
        # 与 fingerprint（style_baseline 会把它当本书文风基准注入），等于换声线失败。
        sample_fingerprint = (
            bool(old_profile.get("fingerprint"))
            and old_profile.get("source") != "auto_from_existing_chapters"
        )
        has_author_style = bool(
            old_profile.get("recipe") or old_profile.get("extracted") is not None or sample_fingerprint
        )
        if has_author_style:
            merged["style_profile_archive"] = dict(old_profile)
        drop_keys = {"extracted", "recipe", "source"}
        if has_author_style:
            drop_keys.add("fingerprint")
        trimmed = {k: v for k, v in old_profile.items() if k not in drop_keys}
        if trimmed:
            merged["style_profile"] = trimmed
        else:
            merged.pop("style_profile", None)
    else:
        merged.pop("style_profile", None)
    merged.update(incoming)
    return dump_constraint(merged)

def pov_value(label: str) -> str:
    """中文视角标签 → Story.perspective 枚举（first/third）。

    此前向导的视角只写进 prompt，Story.perspective 永远默认 third，
    章契约的 pov 检查因此永远按第三人称判 —— 选了第一人称等于没选。
    """
    text = (label or "").strip()
    if not text:
        return ""
    if text in ("first", "third") or text in ("第一人称", "第三人称", "多视角"):
        return {"第一人称": "first", "第三人称": "third"}.get(text, text if text in ("first", "third") else "")
    if "第一" in text:
        return "first"
    if "第三" in text:
        return "third"
    return ""

