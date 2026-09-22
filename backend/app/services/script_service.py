"""短剧相关的小工具（原「小说改编为剧本」链已随实验室下线，只留共用工具）。

`html_to_plain` 仍被剧本写作端点（routers/script_writing.py）用着：它读某章的
HTML 正文时要去标签。**不要连它一起删。**
"""
from __future__ import annotations

import re


def html_to_plain(html: str) -> str:
    """去除 HTML 标签，返回纯文本。"""
    text = re.sub(r"<[^>]+>", "\n", html)
    text = re.sub(r"&[a-z]+;", lambda m: {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"'}.get(m.group(0), ""), text)
    # 合并多余空行
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
