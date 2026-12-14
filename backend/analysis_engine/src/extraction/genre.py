"""Canonical novel genre taxonomy, normalization, and genre-adaptive helpers."""

from __future__ import annotations

CANONICAL_GENRES: frozenset[str] = frozenset({
    "fantasy",
    "wuxia",
    "historical",
    "realistic",
    "urban",
    "mystery",
    "scifi",
    "western_fantasy",
})

# Genres where classical xuanhuan suffixes (洞->洞府, 门->门派, 观->道观) should not fire.
NON_CLASSICAL_GENRES: frozenset[str] = frozenset({
    "realistic",
    "urban",
    "mystery",
    "scifi",
})

_GENRE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("scifi", ("科幻", "星际", "末世", "废土", "赛博", "机甲", "太空", "未来", "scifi", "sci-fi")),
    ("mystery", ("悬疑", "推理", "刑侦", "惊悚", "探案", "克苏鲁", "怪谈", "灵异", "mystery", "detective", "thriller")),
    ("western_fantasy", ("西幻", "西方奇幻", "魔法", "魔幻", "奇幻", "欧风", "异世界", "轻小说", "western_fantasy")),
    ("wuxia", ("武侠", "江湖", "wuxia")),
    ("fantasy", ("修仙", "仙侠", "修真", "玄幻", "洪荒", "神魔", "仙魔", "fantasy", "xianxia")),
    ("historical", ("历史", "古典", "朝堂", "宫廷", "宫斗", "军旅", "民国", "古代", "古风", "historical")),
    ("realistic", ("现实", "乡土", "年代", "世情", "家庭", "文学", "realistic")),
    ("urban", ("都市", "职场", "商战", "现代", "言情", "校园", "日常", "urban")),
)


def normalize_genre_hint(raw: str | None) -> str:
    """Normalize raw genre labels (e.g. '都市悬疑', '西幻魔法') to canonical genre key.

    Returns '' when empty or unrecognized.
    """
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    lowered = cleaned.lower()
    if lowered in CANONICAL_GENRES:
        return lowered
    for canonical, keywords in _GENRE_RULES:
        if any(kw in lowered for kw in keywords):
            return canonical
    return ""
