"""纯文本 / HTML / Markdown 辅助函数（无 DB 依赖）。"""
from __future__ import annotations

import re
def _fit_budget(parts: list[str], budget: int) -> str:
    """锚点预算总控：按优先级顺序拼接，超预算截断当前段并丢弃后续。

    调用方按「重要性从高到低」传入 parts；总上下文有上限，防止提示词
    随作品增长无限膨胀、稀释模型注意力。
    """
    out: list[str] = []
    used = 0
    for part in parts:
        remaining = budget - used
        if remaining <= 0:
            break
        if len(part) <= remaining:
            out.append(part)
            used += len(part)
        else:
            out.append(part[:remaining])
            used = budget
            break
    return "\n".join(out)


def _fit_budget_weighted(parts: list[tuple[str, float]], budget: int) -> str:
    """配额化锚点预算：每层按权重占固定比例，互不挤占（顺序截断会让后排层整体消失）。

    parts: [(text, ratio)]，ratio 和为 1。每层截断到 budget*ratio，
    保证蓝图/图谱/圣经/材料各层都至少保底在场——顺序稳定 = 模型注意力稳定。

    2026-09 动态预算增强：层内改「整行装填」——按行保留能放下的整行，
    只在装不下时截当前行收尾，不再拦腰截断句子（行顺序即重要性顺序，
    构建方按重要性追加，砍尾不砍头）。
    """
    out: list[str] = []
    spare = 0
    for text, ratio in parts:
        cap = int(budget * ratio) + spare
        if not text or cap <= 0:
            continue
        lines = text.split("\n")
        kept: list[str] = []
        used = 0
        for ln in lines:
            cost = len(ln) + 1
            if used + cost <= cap:
                kept.append(ln)
                used += cost
            else:
                remain = cap - used
                if remain > 40:
                    kept.append(ln[:remain])
                    used += remain
                break
        # 配额是**上限**不是预留：这一段没用完的额度回流给后面的段。
        # 2026-09-20 实测的必要性：把「未收伏笔+活跃冲突」拆成独立一段（0.15）后，
        # 它只用 306 字符而配额 561 —— 不回流就等于**白扔 255 字符**，
        # 主体段因此被砍到「角色·X 卡只剩 1 条」（改之前还有 87 条）。
        # 层的顺序仍是优先级顺序，回流给后面的（更低优先）段是正确方向。
        spare = max(0, cap - used)
        out.append("\n".join(kept))
    return "\n".join(out)


def dynamic_anchor_budget(chapter_number: int | None) -> int:
    """锚点总预算随章节进度温和扩容：3600 起，每章 +4，4800 封顶。

    千章作品的后期蓝图/图谱事实密度上升，固定预算会让后排层整体被截
    （评审 P2：静态上限千章信息不足）。+4/章 线性增长约 300 章触顶，
    成本增幅可控（≤1.2k 字符 ≈ 600 token/章）。
    """
    if not chapter_number or chapter_number <= 0:
        return ANCHOR_BUDGET
    return min(ANCHOR_BUDGET + 4 * chapter_number, ANCHOR_BUDGET_MAX)


# 写前锚点总预算（字符）：四层按优先级竞争，防上下文膨胀
def _split_chapter_node(text: str) -> tuple[str, str]:
    """「章名：概要」→ (章名, 概要)；无冒号时概要为空。"""
    for sep in ("：", ":"):
        if sep in text:
            name, summary = text.split(sep, 1)
            return name.strip(), summary.strip()
    return text.strip(), ""
def _snippet_around(text: str, keyword: str, max_chars: int) -> str:
    """返回关键词命中处前后文（关键词居中，前后各取一半）。"""
    pos = text.find(keyword)
    if pos < 0:
        return text[:max_chars]
    half = max_chars // 2
    start = max(0, pos - half)
    end = min(len(text), pos + len(keyword) + half)
    snippet = text[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{snippet}{suffix}"
def _leaf_texts(nodes: list[dict]) -> list[str]:
    """大纲树的叶子节点文本（按顺序）。叶子=章节节点（apply_outline 保证两级结构）。"""
    children = _sorted_children(nodes)
    out: list[str] = []

    def walk(pid: str | None) -> None:
        for n in children.get(pid, []):
            if children.get(n.get("id")):
                walk(n.get("id"))
            else:
                text = str(n.get("text") or "").strip()
                if text:
                    out.append(text)

    walk(None)
    return out
def _extract_volume_beats(beats: str, chapter_number: int) -> str:
    """从节拍表提取本章所属卷的卷级节拍（「## 第N卷/第一卷」section）。

    卷归属判定：本章 heading 之前最近的卷 heading。没有卷级结构时返回空串。
    """
    try:
        chapter_m = re.search(rf"^##\s*第\s*{chapter_number}\s*章", beats, re.MULTILINE)
        if not chapter_m:
            return ""
        vol_heads = list(_VOL_HEAD_RE.finditer(beats))
        vol = None
        for vm in vol_heads:
            if vm.start() < chapter_m.start():
                vol = vm
            else:
                break
        if vol is None:
            return ""
        end = None
        for vm in vol_heads:
            if vm.start() > vol.start():
                end = vm.start()
                break
        return beats[vol.start():end or len(beats)].strip()
    except Exception:
        return ""
def _content_to_html(content: str) -> str:
    """把 AI 生成的纯文本正文转成编辑器可识别的 HTML。

    全系统 novel_content 约定为 HTML（ProseMirror 渲染），编辑器段落样式为
    「首行缩进 2em」。正文按自然段组织（段间空行），一个自然段一个 <p>；
    兼容旧格式（一行一句、无空行）：按句号每 3 句聚合成段。
    """
    import html as _html_lib
    import re as _re

    raw = content or ""
    if not raw.strip():
        return "<p></p>"

    # 旧格式兜底：无空行且每行很短（一行一句）→ 按句号每 3 句聚合
    lines = [ln.strip() for ln in raw.split("\n") if ln.strip()]
    if lines and not _re.search(r"\n\s*\n", raw) and all(len(ln) <= 40 for ln in lines):
        all_sent = []
        for ln in lines:
            parts = _re.split(r"(?<=[。！？…；])", ln)
            all_sent.extend(p for p in parts if p.strip())
        if len(all_sent) > 3:
            blocks = ["".join(all_sent[i:i + 3]) for i in range(0, len(all_sent), 3)]
            return "".join(f"<p>{_html_lib.escape(b)}</p>" for b in blocks)

    # 正常：按空行分段，段内多句合并
    blocks: list[str] = []
    current: list[str] = []
    for ln in raw.split("\n"):
        stripped = ln.strip()
        if not stripped:
            if current:
                blocks.append("".join(current))
                current = []
            continue
        current.append(stripped)
    if current:
        blocks.append("".join(current))
    return "".join(f"<p>{_html_lib.escape(b)}</p>" for b in blocks)
def _html_to_text(html: str) -> str:
    """去掉 HTML 标签，转成纯文本（统一实现，见 chapter_text.html_to_text）。"""
    from app.services.chapter_text import html_to_text

    return html_to_text(html)


# ─── 大纲 ────────────────────────────────────────────
def _extract_md_section(md: str, heading: str) -> str:
    """提取 Markdown 中某个「## 标题」段落（到下一个 ## 为止）。"""
    pattern = re.compile(rf"^##\s*{re.escape(heading)}.*$", re.MULTILINE)
    m = pattern.search(md)
    if not m:
        return ""
    start = m.start()
    next_m = re.compile(r"^##\s", re.MULTILINE).search(md, m.end())
    end = next_m.start() if next_m else len(md)
    return md[start:end].strip()


# 卷/章标题里的数字（阿拉伯 + 中文），生成材料时模型两种都会用
ANCHOR_BUDGET = 3600
# 长篇后期扩容硬顶（dynamic_anchor_budget 用）：预算随章节进度增长到 4800 封顶
ANCHOR_BUDGET_MAX = 4800
def _sorted_children(nodes: list[dict]) -> dict[str | None, list[dict]]:
    """大纲节点按 parentId 分组并排序。"""
    children: dict[str | None, list[dict]] = {}
    for n in nodes:
        children.setdefault(n.get("parentId"), []).append(n)
    for group in children.values():
        group.sort(key=lambda n: (n.get("order") or 0, str(n.get("id"))))
    return children
_VOL_HEAD_RE = re.compile(r"^##\s*第\s*[0-9一二三四五六七八九十百]+\s*卷", re.MULTILINE)
