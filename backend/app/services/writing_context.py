"""开写状态卡服务：作者打开章节时，聚合「写之前 30 秒该知道的全部」。

一次接口调用返回四个维度的数据，供右侧栏「开写状态卡」展示：
1. recent_chapters  — 最近章节元信息（标题/字数），摘要按需生成后从库中读取
2. current_characters — 最新章节中出现的角色（图谱检索 + 本章正文命中）
3. pending_foreshadowing — 待回收伏笔，标注已隔章节数（"隔了41章"）

摘要策略：**不做规则截取**（开头+结尾拼贴不是摘要，对作者无价值）。
改为用户点「生成摘要」后由 LLM 生成并存入 AnalysisResult 表（analysis_type=chapter_summary），
接口只读取已生成的摘要，未生成则返回空，由前端引导用户按需触发。
"""
from __future__ import annotations

import re
from typing import Any

from app.core.logging import get_logger

logger = get_logger("services.writing_context")

# 章节正文转纯文本时保留的块级边界
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MAX_CHAPTERS = 3


def html_to_plain(html: str | None) -> str:
    """HTML 转纯文本：块级标签换行，剥掉其余标签。"""
    if not html:
        return ""
    text = re.sub(r"</(?:p|div|h[1-6]|li|blockquote)>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = _HTML_TAG_RE.sub("", text)
    text = text.replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def collect_recent_chapters(
    current_chapter_number: int,
    chapters: list[Any],
) -> list[dict]:
    """取当前章节之前的最近 N 章元信息。chapters 按 chapter_number 升序。

    只返回标题与字数；摘要由 LLM 按需生成后从 AnalysisResult 表读取。
    """
    prev = [c for c in chapters if (c.chapter_number or 0) < current_chapter_number]
    recent = prev[-_MAX_CHAPTERS:]
    return [
        {
            "chapter_number": c.chapter_number,
            "title": c.title or f"第{c.chapter_number}章",
            "word_count": len(html_to_plain(c.novel_content)),
        }
        for c in recent
    ]


def pick_current_characters(
    chapter_html: str | None,
    all_characters: list[dict],
    limit: int = 8,
) -> list[dict]:
    """当前章节在正文中实际出现的角色：图谱角色名与本章正文做匹配。

    纯文本匹配（角色名出现在本章即算在场），不消耗 LLM。
    """
    plain = html_to_plain(chapter_html)
    if not plain:
        return []
    present: list[dict] = []
    for node in all_characters:
        name = node.get("name", "")
        if not name or len(name) < 2:
            continue
        # 角色名出现在本章正文 → 在场（忽略 2 字以内的常见词误判风险由长度兜底）
        if name in plain:
            present.append(node)
        if len(present) >= limit:
            break
    return present


def annotate_foreshadowing_age(
    foreshadowing: list[dict],
    current_chapter_number: int,
) -> list[dict]:
    """给待回收伏笔标注「已隔章节数」：伏笔出现章节与当前章节的差值。"""
    result: list[dict] = []
    for item in foreshadowing:
        attrs = item.get("attributes", {}) or {}
        status = str(attrs.get("status", "pending"))
        if status not in ("pending", "待回收", ""):
            continue
        # 伏笔首次出现章节：从 summary/name 里的「第X章」线索提取，缺失则 age 为 None（排最末）
        appeared = _extract_chapter_from_foreshadow(item)
        # 比当前章还晚才埋的伏笔（整本已完结的书导入后常见）：从当前写作视角
        # 尚未发生，不进「待回收」，否则会出现「第29章埋下 · 本章」这种误导标签
        if appeared is not None and appeared > current_chapter_number:
            continue
        result.append(
            {
                "name": item.get("name", "未命名伏笔"),
                "summary": (item.get("summary") or "")[:200],
                "uuid": item.get("uuid", ""),
                "appeared_chapter": appeared,
                "age_chapters": max(0, current_chapter_number - appeared) if appeared else None,
            }
        )
    # 隔得越久越靠前（最需要提醒的排最前）
    result.sort(key=lambda f: (f["age_chapters"] is None, -(f["age_chapters"] or 0)))
    return result


def _extract_chapter_from_foreshadow(item: dict) -> int | None:
    """从伏笔的 summary / name 中提取出现章节号，提取不到返回 None。"""
    texts = [str(item.get("summary", "")), str(item.get("name", ""))]
    for text in texts:
        m = re.search(r"第\s*(\d+)\s*章", text)
        if m:
            return int(m.group(1))
    return None
