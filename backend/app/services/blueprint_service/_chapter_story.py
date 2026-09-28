"""章故事：第 N 章「要讲什么故事」（LLM 2~4 句，缓存进蓝图）+ 批量补齐。"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.exceptions import Conflict, UpstreamError
from app.services.text_model import EmptyModelResponse, TextModelConfig, complete_chat

from ._generate import _collect_outline_text
from ._schema import _contract_chapters
from ._store import get_story_blueprint, save_story_blueprint

logger = get_logger("services.blueprint.chapter_story")


# ─── 章故事批量补齐：为每章生成「这章要讲什么故事」（防跑偏核心） ─────────
_BACKFILL_STORY_SYSTEM = """你是网文写作助手，为作者把规划拆解成「每一章要讲什么故事」。

任务：给定一卷的章节规划（每章：章名 + 概要 + 所在卷目标/对手/高潮），为其中每一章写 2~4 句「这一章要讲什么」。

要求：
- 逐一输出，每章一段，段首用「第X章：」开头（X 是章号），如：第1章：……（本章故事）
- 直接描述本章剧情：主角在做什么、发生什么、情绪走向、结尾钩子
- 口语化、可读；不要出现「节拍/伏笔/锚点/章节概览」等系统词
- 严格基于给定信息；该章信息太少时，根据卷目标合理补一句方向，不要编造
- 不要 markdown、不要代码块、不要任何解释"""


def _parse_story_block(raw: str, order: list[int] | None = None) -> dict[str, str]:
    """解析「第X章：……」分块文本 → {章号: 故事}。

    兼容三种输出：JSON；带「第X章：」前缀；纯段落顺序对应（LLM不稳定时兜底）。
    """
    import re as _re

    text = raw.strip()
    # 1) JSON
    if text.startswith("{") or text.startswith("```"):
        cleaned = text
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`").removeprefix("json").strip()
        try:
            data = json.loads(cleaned)
            if isinstance(data, dict):
                return {str(k): str(v).strip() for k, v in data.items() if str(v).strip()}
        except (json.JSONDecodeError, TypeError):
            pass
    # 2) 带「第X章：」前缀
    out: dict[str, str] = {}
    for m in _re.finditer(r"第\s*(\d+)\s*章[：:]\s*([\s\S]*?)(?=第\s*\d+\s*章[：:]|$)", text):
        num = m.group(1)
        body = m.group(2).strip()
        if body:
            out.setdefault(num, body)
    if out:
        return out
    # 3) 纯段落顺序对应（按空行/换行分组）
    if order:
        paras = [p.strip() for p in _re.split(r"\n\s*\n", text) if p.strip()]
        if len(paras) >= 1:
            return {str(order[i]): paras[i] for i in range(min(len(paras), len(order)))}
    return out


async def backfill_chapter_stories(
    db: Session,
    story_id: int,
    cfg: TextModelConfig,
) -> int:
    """为蓝图中所有缺 story 的章节批量生成故事（按卷分组一次 LLM 调用），返回补齐章数。

    建书/生成蓝图后调用：让「每章要讲什么」成为规划的固有部分；
    写章锚点会注入本章 story，作者在进度图点击也只是查看（零 LLM）。
    """
    import json as _json

    bp = get_story_blueprint(db, story_id)
    if not bp:
        return 0

    acts = bp.get("acts") or []
    if not acts:
        return 0

    # 收集缺 story 的章（契约形态：long 读 act.volumes[].chapters，其余读 act.chapters）
    length_type = bp.get("length_type") or "long"
    missing: list[dict] = []  # {act, vi, i, number, name, summary}（vi 仅 long 存在）
    for ai, act in enumerate(acts):
        if length_type == "long":
            for vi, vol in enumerate(act.get("volumes") or []):
                for ci, c in enumerate(vol.get("chapters") or []):
                    if not c.get("story") and c.get("number") is not None:
                        missing.append({"act": ai, "vi": vi, "i": ci, **c})
        else:
            for ci, c in enumerate(act.get("chapters") or []):
                if not c.get("story") and c.get("number") is not None:
                    missing.append({"act": ai, "i": ci, **c})
    if not missing:
        return 0

    # 按卷分组（每卷一次 LLM，控制输出规模）
    groups: dict[str, list[dict]] = {}
    for m in missing:
        act = acts[m["act"]]
        vol_name = str(act.get("name") or "")
        if "vi" in m:
            vol_name = str((act.get("volumes") or [])[m["vi"]].get("name") or "")
        key = f"{m['act']}|{vol_name}"
        groups.setdefault(key, []).append(m)

    done = 0
    for key, items in groups.items():
        ai, vol_name = key.split("|", 1)
        act = acts[int(ai)]
        payload = {
            "vol": vol_name,
            "act": {
                "name": act.get("name"),
                "theme": act.get("theme") or act.get("line"),
                "opponents": act.get("opponents"),
                "cost": act.get("cost"),
                "climax": act.get("climax"),
            },
            "chapters": [
                {"number": m.get("number"), "name": m.get("name"), "summary": m.get("summary") or ""}
                for m in sorted(items, key=lambda x: x.get("number") or 0)
            ],
        }
        try:
            raw = await complete_chat(
                [
                    {"role": "system", "content": _BACKFILL_STORY_SYSTEM},
                    {"role": "user", "content": _json.dumps(payload, ensure_ascii=False)[:12_000]},
                ],
                cfg,
                timeout=120,
                max_tokens=4_000,
            )
        except EmptyModelResponse:
            logger.warning("章故事回填：模型返回空正文，跳过本卷（不中断其余卷）")
            continue
        if not raw:
            continue
        order = [int(m.get("number") or 0) for m in sorted(items, key=lambda x: x.get("number") or 0)]
        data = _parse_story_block(raw, order)
        if not data:
            continue

        for m in items:
            story = str(data.get(str(m.get("number"))) or "").strip()
            if not story:
                continue
            if "vi" in m:
                ((acts[m["act"]].get("volumes") or [])[m["vi"]].get("chapters") or [])[m["i"]]["story"] = story[:600]
            else:
                (acts[m["act"]].get("chapters") or [])[m["i"]]["story"] = story[:600]
            done += 1

    if done:
        save_story_blueprint(db, story_id, bp, base_version=int(bp.get("version") or 0))
    return done


# ─── 章故事：第N章「要讲什么故事」（LLM 2~4句，缓存进蓝图） ─────────
_STORY_SYSTEM = """你是网文写作助手。基于作者提供的创作蓝图与大纲，用中文写「第N章要讲什么故事」。

要求：
- 2~4句，直接描述本章剧情：主角在做什么、发生什么、情绪走向、结尾钩子
- 口语化、可读，不是大纲术语；不要出现「节拍/伏笔/锚点」等系统词
- 严格基于提供的信息，缺失就点明「本章尚未在规划中详细展开」并给合理方向
- 只输出故事本身，不要标题、不要序号、不要 markdown"""


async def generate_chapter_story(
    db: Session,
    story_id: int,
    chapter: int,
    cfg: TextModelConfig,
    length_type: str = "long",
    force: bool = False,
) -> str:
    """生成并缓存第N章的故事概要（契约形态：long 写入 acts[].volumes[].chapters[].story）。

    force=True 跳过缓存直接重新生成（「重新生成」按钮用）。
    """
    import json

    # 已缓存直接返回
    bp = get_story_blueprint(db, story_id) or {}
    length_type = bp.get("length_type") or length_type
    if not force:
        for act in bp.get("acts") or []:
            for c in _contract_chapters(act, length_type):
                if c.get("number") == chapter and c.get("story"):
                    return str(c["story"])

    outline_text = _collect_outline_text(story_id, db)
    # 该章所在卷的上下文：卷名/目标/高潮 + 相邻章名 让故事更连贯
    ctx: dict = {"chapter": chapter, "outline": outline_text}
    for act in bp.get("acts") or []:
        rng = act.get("range") or [0, 0]
        if rng[0] <= chapter <= rng[1]:
            ctx["act"] = {
                "name": act.get("name"),
                "theme": act.get("theme") or act.get("line"),
                "opponents": act.get("opponents"),
                "cost": act.get("cost"),
                "climax": act.get("climax"),
            }
            chs = _contract_chapters(act, length_type)
            same = [c for c in chs if abs((c.get("number") or 0) - chapter) <= 1]
            ctx["nearby"] = [{"number": c.get("number"), "name": c.get("name"), "summary": c.get("summary")} for c in same]
            break
    ctx["beats"] = [
        {"volume": b.get("volume"), "segments": b.get("segments")}
        for b in (bp.get("beats") or [])
        if b.get("volume") and any(
            _range_contains(s.get("range"), chapter) for s in (b.get("segments") or [])
        )
    ]

    raw = await complete_chat(
        [
            {"role": "system", "content": _STORY_SYSTEM},
            {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)[:8_000]},
        ],
        cfg,
        timeout=90,
        max_tokens=800,
    )
    story_text = (raw or "").strip()
    if not story_text:
        raise UpstreamError("章故事生成返回空内容，请稍后重试")

    # 缓存进蓝图（原地更新，不堆版本）
    for act in bp.get("acts") or []:
        for c in _contract_chapters(act, length_type):
            if c.get("number") == chapter:
                c["story"] = story_text[:600]
                save_story_blueprint(db, story_id, bp, base_version=int(bp.get("version") or 0))
                break
    return story_text


def save_chapter_story(
    db: Session, story_id: int, chapter: int, story: str, *, base_version: int | None = None,
) -> int | None:
    """按作者看到的版本保存单章故事；冲突时保留新蓝图，不整行覆盖。"""
    bp = get_story_blueprint(db, story_id)
    if not bp:
        return None
    current_version = int(bp.get("version") or 0)
    if base_version is not None and base_version != current_version:
        raise Conflict(
            "蓝图已在别处被更新，本地这一版没有保存",
            detail={"current_version": current_version},
        )
    length_type = bp.get("length_type") or "long"
    for act in bp.get("acts") or []:
        for c in _contract_chapters(act, length_type):
            if c.get("number") == chapter:
                c["story"] = story[:600]
                return save_story_blueprint(db, story_id, bp, base_version=current_version)
    return None


def _range_contains(rng: str | list | tuple | None, chapter: int) -> bool:
    """节拍 range 如 '1-5' 或 [1, 5]。"""
    if rng is None:
        return False
    if isinstance(rng, (list, tuple)) and len(rng) >= 2:
        return rng[0] <= chapter <= rng[1]
    s = str(rng)
    if "-" in s:
        a, b = s.split("-", 1)
        try:
            return int(a) <= chapter <= int(b)
        except ValueError:
            return False
    return False
