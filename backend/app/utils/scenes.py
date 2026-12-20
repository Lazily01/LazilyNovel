"""分镜文本序列化/反序列化（保持向后兼容）。"""
from __future__ import annotations

import re


_SCENE_HEADER_RE = re.compile(r"=== 第\d+格 ===\n")


def serialize_scenes(scenes: list[str]) -> str:
    """把场景 list 序列化为带分隔符的纯文本。"""
    return (
        "\n\n".join(f"=== 第{idx}格 ===\n{s}" for idx, s in enumerate(scenes, 1)).strip() + "\n"
    )


def parse_scenes_text(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return []
    parts = _SCENE_HEADER_RE.split(raw)
    return [p.strip() for p in parts if p.strip()]
