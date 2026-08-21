"""章节正文 HTML ↔ 纯文本 转换（全项目唯一实现）。

历史上有 3 处各自实现且行为不一致（conversation_tools 版会丢 HTML 实体、
`<br>` 不换行），统一到此，消除漂移与 bug。
"""
from __future__ import annotations

import re

_ENTITY_MAP = {
    "&nbsp;": " ",
    "&lt;": "<",
    "&gt;": ">",
    "&amp;": "&",
    "&quot;": '"',
}


def html_to_text(html: str) -> str:
    """HTML → 纯文本：块级标签/`<br>` 换行，剥标签，还原常见实体。"""
    if not html:
        return ""
    text = re.sub(r"</(?:p|div|h[1-6]|li|blockquote|tr)>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    for entity, char in _ENTITY_MAP.items():
        text = text.replace(entity, char)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
