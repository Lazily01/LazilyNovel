"""章节字数的唯一口径（全项目唯一实现）。

为什么在 shared/ 而不是 app/services/：ORM 层也要用它 —— `shared.models.chapter`
挂了「正文变则同步 word_count 缓存列」的钩子，而 shared 不得反向 import app
（见 docs/adr/ADR-0001-decouple-analysis-engine.md）。app/services/chapter_text
继续 re-export 这两个名字，历史导入面不受影响。

口径：剥掉 HTML 标签后的字符长度（含空格与换行，不做实体还原）。历史上项目里
散着 4 套各写各的实现（各自的 re.sub、还有一套「汉字数+英文单词数」），结果
书架按 SUM 缓存列、详情按实时重算，同一本书能差出 7.9 万字。任何新路径一律用
这里。
"""
from __future__ import annotations

import re

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html_tags(html: str | None) -> str:
    """只剥标签，不做空白/实体归一（与历史字数口径完全一致）。"""
    return _TAG_RE.sub("", html or "")


def count_content_words(html: str | None) -> int:
    """章节字数唯一口径：剥 HTML 后的字符长度。

    使用方：`shared.models.chapter` 的 word_count 自动同步钩子（所有正文写入都
    经它）、书架/详情回退计算、最近章节卡片、版本快照、迁移回填。
    """
    return len(strip_html_tags(html))
