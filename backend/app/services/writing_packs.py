"""写作包（文风 / 平台 / 工作流）—— 竞品实盘模板的结构化数据层。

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

数据来源：docs/竞品研究 与 /竞品研究 下白梦官方 34 模板、蛙蛙 239 工作流的实盘口径，
每个包 JSON 内 source 字段标注出处，不写无来源的自创规则。
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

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

        family = family_for_pack(pack_id) or get_family(str(pack.get("voice_family") or ""))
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
        packs = list(_cached(k))
        if form:
            packs = [p for p in packs if not p.get("forms") or form in p["forms"]]
        out[k] = packs
    return out


def get_pack(kind: str, pack_id: str) -> dict[str, Any] | None:
    if not pack_id:
        return None
    for pack in _cached(kind):
        if pack.get("id") == pack_id:
            return pack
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
    """风格包 → 注入写章 prompt 的文本段。"""
    pack = get_pack(KIND_STYLES, pack_id)
    if not pack:
        return ""
    lines = [f"【文风：{pack.get('name', '')}】"]
    lines += [f"- {item}" for item in (pack.get("instructions") or [])]
    params = pack.get("params") or {}
    if params:
        readable = ", ".join(f"{k}={_format_param(v)}" for k, v in params.items())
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
    if platform_pack:
        constraint["platform_pack_id"] = platform_pack["id"]
        constraint["platform"] = platform_pack.get("name", "")
        constraint["platform_params"] = dict(platform_pack.get("params") or {})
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
    current: dict[str, Any] = {}
    if existing_json:
        try:
            parsed = json.loads(existing_json)
            if isinstance(parsed, dict):
                current = parsed
        except Exception:  # noqa: BLE001 坏数据不阻塞建书
            current = {}
    current.update(incoming)
    return json.dumps(current, ensure_ascii=False)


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

