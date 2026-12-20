"""声音家族的原文范例索引。"""
from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "writing_packs" / "style_examples.json"
_EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "data" / "writing_packs" / "examples"

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load() -> dict[str, Any]:
    return json.loads(_DATA_FILE.read_text(encoding="utf-8"))


def examples_for_family(family_id: str) -> list[dict[str, Any]]:
    return [dict(item) for item in (_load().get("examples") or {}).get(family_id, [])]


def _example_path(item: dict[str, Any]) -> Path:
    """解析范例文件路径：按本文件定位 examples/，不依赖仓库目录名与层级。"""
    raw = str(item.get("path") or "").strip()
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    by_name = _EXAMPLES_DIR / candidate.name
    if by_name.is_file():
        return by_name
    return _EXAMPLES_DIR / candidate


def _read_excerpt(item: dict[str, Any], limit: int) -> str:
    path = _example_path(item)
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.warning("文风范例读取失败 %s: %s", path, exc)
        return ""
    if not text:
        return ""
    return text[:limit].strip()


def _item_matches_genre(item: dict[str, Any], genre_text: str) -> bool:
    """题材匹配：按 token 精确命中（避免「都市悬疑」误注入都市打脸范例）。

    无 genres 限制的通用范例始终可用；带 genres 的范例在未填题材时不注入（宁可不给）。
    """
    genres = [str(g).strip() for g in (item.get("genres") or []) if str(g).strip()]
    if not genres:
        return True
    text = (genre_text or "").strip()
    if not text:
        return False
    tokens = {t for t in re.split(r"[\s/、,，|·;；]+", text) if t}
    tokens.add(text)
    return any(g in tokens for g in genres)


def render_example_block(
    family_id: str,
    *,
    scene_hint: str = "",
    genre: str = "",
    limit: int = 900,
) -> str:
    """按场景需求挑选声音家族的 1~2 条真人/精校范例渲染成 few-shot 段。

    宁可不给，也不给错位范例：
    - 范例带适用题材（genres）而作品题材不匹配时跳过（例如把餐桌打脸塞给悬疑档案）；
    - 有 scene_hint 时按标签匹配选最相关；标题/章纲没有标签词时回退到题材过滤后的范例，
      不能把整个范例库变成静默失效（历史回归：title+summary 几乎不含「开篇/对话」等标签）。
    """
    items = examples_for_family(family_id)
    if not items:
        return ""
    hint = (scene_hint or "").strip()
    genre_text = (genre or "").strip()
    items = [item for item in items if _item_matches_genre(item, genre_text)]
    if not items:
        return ""
    if hint and len(items) > 1:
        def _score(item: dict[str, Any]) -> int:
            tags = item.get("tags") or []
            return sum(1 for tag in tags if tag and (str(tag) in hint or hint in str(tag)))

        scored = [(item, _score(item)) for item in items]
        best = max(score for _, score in scored)
        if best > 0:
            items = [item for item, score in scored if score == best]

    blocks: list[str] = []
    remaining = limit
    for item in items[:2]:
        if remaining < 220:
            break
        per_cap = min(remaining, 520 if len(items) > 1 else remaining)
        excerpt = _read_excerpt(item, per_cap)
        if not excerpt:
            continue
        label = item.get("label") or item.get("scene") or "参考"
        blocks.append(f"【原文范例·{label}】\n{excerpt}")
        remaining -= len(excerpt)
    return "\n\n".join(blocks)
