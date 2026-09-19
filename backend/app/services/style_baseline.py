"""本书文风基准：从「该书已有章节」自动建基准，并给出可注入提示词的文本。

为什么单独成模块（2026-09-19）
------------------------------
`style_fingerprint.py` 已经能算指纹（11 维），`extract_style_profile` 能**从作者给的样章**
提取「配方 + 指纹」。缺的是：**没有样章的书怎么办**——恰恰是对大多数书（导入/连载中）
最重要的一步：书里已经躺着几十章作者自己写的正文，那就是最好的基准，只是没人用它。

于是本模块负责三件事（都不调 LLM）：
1. 判断基准是否存在（`style_constraint.style_profile.fingerprint`）；
2. 不存在就从已有章节（**优先人工来源**）自动建一个并持久化；
3. 把基准转成可注入的文本（写作/修订共用同一份标准）。

实测口径（自家书 69：30 章人工导入 → 基准；4 章 AI 生成 → 距离 0.10~0.23，
而人工章节自身对同一基准的距离范围是 0.08~0.24）——**章与章之间的自然波动就有这么大**，
所以基准距离**只能当软信号**（给作者看），不能当硬门槛；
能当硬门槛的是**同一章修订前后的配对距离**（实测 8 组真实修订：中位 0.051、最大 0.168）。
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.services.style_fingerprint import (
    baseline_text,
    build_baseline_from_chapters,
    fingerprint_distance,
)
from shared.models.chapter import Chapter
from shared.models.story import Story

logger = get_logger("services.style_baseline")

# 建基准最多取多少章：统计量在 ~12 章后趋于稳定，取多了白读库。
_MAX_SAMPLE_CHAPTERS = 12
# 少于这么多章（或总字数不足）就不硬建——样本太小会把噪声当基准。
_MIN_SAMPLE_CHAPTERS = 3
_MIN_TOTAL_CHARS = 3000
# 同一章修订前后的配对距离上限（超过即认为「把文风改跑偏了」）。
# 口径来自 8 组真实修订实测（中位 0.051 / 最大 0.168），故取略高于实测最大值。
REVISE_PAIR_DRIFT_LIMIT = 0.18


def load_fingerprint(story: Story) -> dict:
    """从 story.style_constraint 里取出已存的指纹（没有则空 dict）。"""
    if not story.style_constraint:
        return {}
    try:
        constraint = json.loads(story.style_constraint)
    except (ValueError, TypeError):
        return {}
    profile = constraint.get("style_profile") or {}
    fp = profile.get("fingerprint") or {}
    return fp if isinstance(fp, dict) else {}


def _save_fingerprint(db: Session, story: Story, fp: dict) -> None:
    """把指纹合并进 style_constraint（保留配方等既有字段）。"""
    try:
        constraint = json.loads(story.style_constraint) if story.style_constraint else {}
    except (ValueError, TypeError):
        constraint = {}
    profile = dict(constraint.get("style_profile") or {})
    profile["fingerprint"] = fp
    profile.setdefault("source", "auto_from_existing_chapters")
    constraint["style_profile"] = profile
    story.style_constraint = json.dumps(constraint, ensure_ascii=False)
    db.commit()


def get_or_build_baseline(db: Session, story: Story, *, persist: bool = True) -> dict:
    """返回本书文风基准指纹；缺失时从已有章节自动建（一次），可持久化。

    只统计 `content_source != 'chat'` 的章节 —— 那些是作者自己写/导入的，
    才是「这本书本来的声音」；AI 写的章节拿来当基准会把模型的腔调当标准。
    """
    existing = load_fingerprint(story)
    if existing and float(existing.get("char_count") or 0) >= _MIN_TOTAL_CHARS:
        return existing

    rows = (
        db.query(Chapter.novel_content)
        .filter(
            Chapter.story_id == story.id,
            Chapter.content_source != "chat",
            Chapter.novel_content.isnot(None),
        )
        .order_by(Chapter.chapter_number)
        .limit(_MAX_SAMPLE_CHAPTERS)
        .all()
    )
    from app.services.chapter_text import html_to_text

    texts = [html_to_text(r[0] or "") for r in rows]
    texts = [t for t in texts if len(t) > 300]
    if len(texts) < _MIN_SAMPLE_CHAPTERS or sum(len(t) for t in texts) < _MIN_TOTAL_CHARS:
        logger.debug("作品 %s 样本不足，暂不建文风基准", story.id)
        return {}

    fp = build_baseline_from_chapters(texts)
    logger.info(
        "作品 %s 文风基准已自动建立（%d 章 / %d 字）：句长 %.1f，对话占比 %.0f%%",
        story.id,
        len(texts),
        fp.get("char_count"),
        float(fp.get("avg_sentence_len") or 0),
        float(fp.get("dialogue_ratio") or 0) * 100,
    )
    if persist:
        try:
            _save_fingerprint(db, story, fp)
        except Exception as exc:  # 持久化失败不影响本次使用
            logger.warning("文风基准持久化失败（本次仍生效）: %s", exc)
            db.rollback()
    return fp


def baseline_for_prompt(db: Session, story: Story) -> str:
    """给写作/修订提示词用的基准文本（取不到基准时返回空串）。"""
    fp = get_or_build_baseline(db, story)
    return baseline_text(fp) if fp else ""


def paired_drift(before_text: str, after_text: str) -> float | None:
    """同一章「修订前 → 修订后」的文风配对距离（内容恒定，只反映改写）。

    这是唯一可以当硬门槛的口径：跨章比较会混入内容差异（对话多的章本来就不同），
    实测人工章节自身对同一基准的距离就有 0.08~0.24，无法区分「漂移」与「正常波动」。
    """
    from app.services.style_fingerprint import compute_fingerprint

    return fingerprint_distance(compute_fingerprint(before_text), compute_fingerprint(after_text))
