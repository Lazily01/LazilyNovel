"""word_count 缓存列的回填与自愈（唯一实现）。

为什么需要：word_count 是缓存列，读侧（书架聚合 SUM）直接信它、不重算正文。
而正文写入口历史上散在 12 处、其中 7 处没同步这一列 —— 实测《雨夜代驾》正文
8 万字、word_count 停在 45，书架显示 0.0 万字而详情显示 8.0 万字，同一本书两个数。

写入侧的根治在 shared.models.chapter 的 ORM 钩子（新增路径绕不过）；本模块负责
把钩子上线**之前**已经漂掉的存量数据算回来，并给运行期留一个兜底。

注意 `only_missing` 与全量扫描的区别：
- `only_missing=True`（启动自愈）：只补 word_count IS NULL 的行，代价与数据总量
  无关，正常情况一条也查不到 → 启动路径必须用这个。
- 全量（一次性脚本）：连「非空但数值对不上」的行一起修，这才是能修好《雨夜代驾》
  的那一种；因为要读正文，永远不要放到启动路径上。
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models.chapter_revision import ChapterRevision
from app.services.chapter_text import count_content_words
from shared.models.chapter import Chapter

_CHUNK = 500


@dataclass
class BackfillReport:
    chapters_scanned: int = 0
    chapters_fixed: int = 0
    revisions_scanned: int = 0
    revisions_fixed: int = 0

    @property
    def total_fixed(self) -> int:
        return self.chapters_fixed + self.revisions_fixed

    def __str__(self) -> str:
        return (
            f"章节 {self.chapters_fixed}/{self.chapters_scanned}、"
            f"历史版本 {self.revisions_fixed}/{self.revisions_scanned} 已重算"
        )


def backfill_word_count(db: Session, *, only_missing: bool = False) -> BackfillReport:
    """按统一口径重算 word_count。返回修了多少行。

    only_missing=True：只处理 NULL 行且不碰 chapter_revisions（该表 word_count
    非空，没有「缺失」态）。为 False 时全量比对，正文吻合的行不动。
    """
    report = BackfillReport()

    query = db.query(Chapter)
    if only_missing:
        query = query.filter(Chapter.word_count.is_(None))

    for ch in query.yield_per(_CHUNK):
        report.chapters_scanned += 1
        expected = count_content_words(ch.novel_content)
        if ch.word_count != expected:
            # 空正文的 NULL 也一并归一成 0：SUM 与详情都不受影响，但归零后
            # 「每行 word_count == 剥标签后长度」是一条可用单条 SQL 校验的不变量。
            ch.word_count = expected
            report.chapters_fixed += 1

    if not only_missing:
        for rev in db.query(ChapterRevision).yield_per(_CHUNK):
            report.revisions_scanned += 1
            expected = count_content_words(rev.novel_content)
            if rev.word_count != expected:
                rev.word_count = expected
                report.revisions_fixed += 1

    if report.total_fixed:
        db.commit()
    return report
