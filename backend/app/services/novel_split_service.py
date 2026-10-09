"""小说拆书核心算法 — 从原 routers/stories.py 抽出。

职责拆分原则：
- 这里只做"文本 → 章节 + 元信息"的纯函数，不依赖 DB / 不依赖 user
- routers/stories.py 负责 HTTP 入参/调用/响应/数据库写入
- 这样测试时可以脱开 FastAPI 直接 import 跑（见 backend/tests/test_split_novel.py）

模块导出（公开 API，无 _ 前缀）：
- normalize_novel_text(text)         规范化网文 txt 排版
- dedupe_repeated_paragraphs(text)   删除导入时产生的连续重复段落
- text_to_html(text)                  纯文本 → Tiptap HTML
- split_novel_chapters(text)          按章节标题拆分
- extract_chapters_and_meta(text)     拆章 + 提取元信息（书名/作者/简介）
- decode_text(raw_bytes)              自动检测编码并解码

内部辅助（_ 前缀，理论上 router 不需要直接调）：
- _is_chapter_title / _cn_to_int / _parse_chapter_number
- _resegment_long_paragraph / _looks_like_metadata / _extract_book_metadata
"""
from __future__ import annotations

import html as _html
import re as _re

from app.core.logging import get_logger

logger = get_logger("services.novel_split")

# ─── 章节边界识别 ────────────────────────────────────

_CHAPTER_PATTERNS = [
    # 第X章 / 第X节 / 第X回 / 第X卷 → 覆盖中文数字+阿拉伯数字
    r"^第[\s　]*[零一二三四五六七八九十百千万\d]+[\s　]*[章节回卷部集篇](?:[\s　].*)?$",
    # Chapter X / CHAPTER X（英文）
    r"^(?:Chapter|CHAPTER)\s+\d+",
    # 纯数字标题：1. / 1、/ 001 / 0001
    r"^(?:\d{1,4})[\.、\s\)）](?![\d%])",
    # 卷X / 部X / 篇X
    r"^[卷部篇][零一二三四五六七八九十百千万\d]+",
    # 序章/楔子/引子/终章/尾声/番外/后记 → 特殊章节
    r"^(?:序章|楔子|引子|前言|终章|尾声|大结局|番外[零一二三四五六七八九十百千万\d]*|后记|完结感言|上架感言)",
    # 第X章 无空格紧随标题 → 日轻/台轻常见
    # 无空格章名可带问号，但带句号的叙事句（如“第三章之后，他回家了。”）留在正文。
    r"^第[\s　]*[零一二三四五六七八九十百千万\d]+[\s　]*章(?=\S)(?!.*。)",
    # 零一二三...（纯中文数字开头的行，很可能是章节标题）
    r"^[零一二三四五六七八九十百千万]{2,}(?:[\s　].*)?$",
]

_MIN_CHAPTER_TITLE_LEN = 4
_SHORT_SPECIAL_TITLES = {
    "序章", "楔子", "引子", "前言", "终章", "尾声", "后记", "番外", "第一章", "大结局", "上",
}
# 小节/段落标记（不作为章节边界）
_SECTION_MARKERS = _re.compile(r"^【[^】]{1,6}】$")

# ─── 书籍元信息提取 ──────────────────────────────────

# 书名：《xxx》
_BOOK_TITLE_RE = _re.compile(r"《([^》]{1,60})》")
# 作者：作者：xxx / 作者:xxx / 著：xxx
_AUTHOR_RE = _re.compile(r"(?:作者|著者|作\s*者)\s*[:：]\s*([^\s,，。；;\n]{1,30})")
# 简介起始标记
_DESC_MARKERS = ("内容简介", "内容介绍", "简介", "作品简介", "故事简介", "内容梗概")


def _extract_book_metadata(preamble: str) -> dict:
    """从书籍开头的元信息段落提取结构化字段。

    输入示例：
        《我的美女老师》（校对版全本）
        作者：黑夜
        内容简介：讲述了秦朝一个普通青年……
        本书由XX论坛整理，仅供试读

    返回：{"title": "我的美女老师", "author": "黑夜", "description": "讲述了..."}
    缺失的字段不会出现在返回值中。
    """
    result: dict = {}
    if not preamble:
        return result

    # 书名
    title_match = _BOOK_TITLE_RE.search(preamble)
    if title_match:
        result["title"] = title_match.group(1).strip()

    # 作者
    author_match = _AUTHOR_RE.search(preamble)
    if author_match:
        result["author"] = author_match.group(1).strip()

    # 简介：从「内容简介」标记后提取，到下一个明显的元信息行/空行为止
    for marker in _DESC_MARKERS:
        idx = preamble.find(marker)
        if idx == -1:
            continue
        after = preamble[idx + len(marker):].lstrip("：: \n")
        # 取到第一个含元信息关键词的行之前
        desc_lines: list[str] = []
        for line in after.split("\n"):
            line = line.strip()
            if not line:
                if desc_lines:
                    break
                continue
            # 遇到来源/版权类行就停止
            if any(kw in line for kw in ("下载", "整理", "论坛", "免责", "版权", "转载", "首发")):
                break
            desc_lines.append(line)
            if sum(len(x) for x in desc_lines) > 500:
                break
        desc = "".join(desc_lines).strip()
        if desc:
            result["description"] = desc[:2000]
        break

    return result


def _looks_like_metadata(preamble: str) -> bool:
    """判断开头段落是否为书籍元信息（而非真正的序章正文）。

    元信息特征：篇幅短，以独立书名或明确元信息标签开头。
    """
    if not preamble:
        return False
    # 含「序章/楔子」等明确章节词 → 是真序章，不是元信息
    if any(kw in preamble[:50] for kw in ("序章", "楔子", "引子", "前言")):
        return False
    # 必须以独立书名或明确元信息标签开头；叙事里提到《书名》、
    # “作者”“本书”不是删除整段正文的依据。不确定时按序章保留。
    if len(preamble) < 600:
        first = next((line.strip() for line in preamble.splitlines() if line.strip()), "")
        if _AUTHOR_RE.match(first) or _re.match(r"^书名\s*[:：]", first):
            return True
        if any(first == marker or first.startswith((marker + "：", marker + ":")) for marker in _DESC_MARKERS):
            return True
        title = _BOOK_TITLE_RE.match(first)
        if title:
            suffix = first[title.end():].strip()
            return not suffix or _re.fullmatch(r"[（(][^）)]*[）)]", suffix) is not None
    return False


def _is_chapter_title(line: str) -> bool:
    """判断一行文本是否为真正的章节标题，过滤正文误判。

    过滤规则：
    - 特殊短标题（序章/楔子等）直接放行
    - 明确章号标记先放行，其余太短的行（<4字符）不作为章节
    - 小节标记（如「【第一卷】」）不作为章节
    - 以引号或省略号开头的不作为章节（可能是截断的对话）
    """
    if line in _SHORT_SPECIAL_TITLES:
        return True
    # 明确的章号标记（第1章/第二回等）常只有三个字，不是短正文。
    if _re.fullmatch(_CHAPTER_PATTERNS[0], line):
        return True
    if len(line) < _MIN_CHAPTER_TITLE_LEN:
        return False
    if _SECTION_MARKERS.match(line):
        return False
    # 对话开头
    if line[0] in {'"', '“', '\'', '‘', '…', '—', '...'}:
        return False
    return True


_CN_NUM = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    "百": 100, "千": 1000, "万": 10000,
}


def _cn_to_int(s: str) -> int | None:
    """中文数字转阿拉伯数字（支持到万级，如「一千四百零二」→1402）。"""
    if not s:
        return None
    if s.isdigit():
        return int(s)

    total = 0       # 已累计（万以下部分）
    current = 0     # 当前数字
    for ch in s:
        if ch not in _CN_NUM:
            return None
        val = _CN_NUM[ch]
        if val == 0:
            continue  # 「零」只起占位作用，跳过
        if val < 10:
            current = val
        else:
            # 十/百/千：与当前数字相乘后累加
            total += (current if current else 1) * val
            current = 0
    return total + current


def _parse_chapter_number(title: str) -> int | None:
    """从章节标题解析出章节序号。

    「第一章 都是盒饭」 → 1
    「第1402章 殷延鹏」 → 1402
    「序章」/「楔子」/「引子」/「前言」 → 0
    解析失败返回 None。
    """
    t = title.strip()
    if any(t.startswith(kw) for kw in ("序章", "楔子", "引子", "前言")):
        return 0
    m = _re.match(r"^第[\s　]*([零一二三四五六七八九十百千万\d]+)[\s　]*[章节回]", t)
    if m:
        return _cn_to_int(m.group(1))
    m = _re.match(r"^(?:Chapter|CHAPTER)\s+(\d+)", t)
    if m:
        return int(m.group(1))
    return None


def _resegment_long_paragraph(para: str) -> list[str]:
    """把一个段落按句子拆分成多个自然段。

    规则：
    - 以句末标点（。！？…）为分段边界，一句一段
    - 引号内的句号不分段（保持一句完整对话不被拆碎）
    - 逗号、顿号不分段
    - 对话（「……」）+ 紧跟的说话动作（他说道）算作一段
    - 半角双引号 " 按交替规则视为开/关引号（与中文弯引号同权）
    """
    if not para:
        return []

    segments: list[str] = []
    buf: list[str] = []
    in_quote = False  # 是否在引号内
    quote_chars_open = {"“", "「", "『", "‘"}
    quote_chars_close = {"”", "」", "』", "’"}
    sentence_ends = {"。", "!", "?", "…", "！", "？"}

    chars = list(para)
    i = 0
    n = len(chars)
    while i < n:
        ch = chars[i]
        buf.append(ch)

        if ch in quote_chars_open:
            in_quote = True
        elif ch in quote_chars_close:
            # 中文右引号必为闭合
            in_quote = False
            # 引号闭合后，如果后面紧跟另一个开引号 → 当前句结束
            nxt = chars[i + 1] if i + 1 < n else ""
            if nxt in quote_chars_open:
                segments.append("".join(buf).strip())
                buf = []
        elif ch == '"':
            # 半角双引号：开/关交替（中文语境下 " 总是成对出现）
            in_quote = not in_quote
            if not in_quote:
                # 闭合后紧跟另一个 " → 当前句结束（与中文闭合同规则）
                nxt = chars[i + 1] if i + 1 < n else ""
                if nxt == '"':
                    segments.append("".join(buf).strip())
                    buf = []
        elif ch in sentence_ends and not in_quote:
            # 句末标点（不在引号内）→ 结束当前句
            # 但要处理「……」这种连续省略号，合并为一个边界
            while i + 1 < n and chars[i + 1] in sentence_ends:
                i += 1
                buf.append(chars[i])
            segments.append("".join(buf).strip())
            buf = []

        i += 1

    if buf:
        segments.append("".join(buf).strip())

    segments = [s for s in segments if s]

    # 合并：纯粹的「说话动作」碎片（如「他说道。」）若太短，并入前一句对话
    merged: list[str] = []
    for seg in segments:
        # 如果当前段不以引号开头、很短、且上一段以引号结尾 → 是说话动作，合并
        if (
            merged
            and len(seg) < 20
            and seg[0] not in quote_chars_open
            and merged[-1] and merged[-1][-1] in quote_chars_close
        ):
            merged[-1] += seg
        else:
            merged.append(seg)

    return merged if merged else [para]


# ─── 公开 API ────────────────────────────────────────


def normalize_novel_text(text: str) -> str:
    """规范化网文 txt 为正常段落排版。

    处理两种格式：
    - A. 一行一句：连续非空行合并为段落
    - B. 整章挤成一坨：长段落按对话/语义边界重新分段

    规则：
    - 连续非空行合并为一个段落
    - 连续多个空行压缩为单个空行（段落分隔）
    - 去除每行首尾多余空白
    - 超长段落智能拆分（对话/句末边界）
    - 清理连续3个以上的标点（如「。。。」→「……」）
    """
    # 网文 txt 常混入 NUL 字节（\x00，编码残留/防盗水印）——Postgres 拒绝
    # NUL 字符串字面量，入库会直接报错。此处统一清洗（所有导入路径共用）。
    text = _strip_nuls(text)
    # 半角引号/逗号规范化为中文全角（复制自英文排版工具的原稿常见）
    text = _quote_comma_normalize(text)

    paragraphs: list[str] = []
    current: list[str] = []
    blank_count = 0

    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            blank_count += 1
            if blank_count == 1 and current:
                paragraphs.append("".join(current))
                current.clear()
            continue
        else:
            blank_count = 0
            current.append(stripped)

    if current:
        paragraphs.append("".join(current))

    # 对每个段落做「超长拆分」，处理格式B
    resegmented: list[str] = []
    for para in paragraphs:
        resegmented.extend(_resegment_long_paragraph(para))

    # 连接段落
    result = "\n\n".join(resegmented)

    # 清理多余标点
    result = result.replace("。。。", "……").replace(",,,", ",")
    result = result.replace("、、、", "、").replace("!!!", "!")
    result = result.replace("???", "?")

    return result


def dedupe_repeated_paragraphs(text: str) -> str:
    """删除连续完全相同的段落，修复旧版 HTML 导入的嵌套节点重复。

    处理相邻且完全相同的段落，以及整段内容被连续复制一遍的情况；不会删除
    正文中有意重复、但中间有其他内容的句子。
    """
    if not text or not text.strip():
        return ""
    paragraphs = [part.strip() for part in _re.split(r"\n\s*\n", text.strip()) if part.strip()]
    # 旧版 EPUB 解析常把整个块级容器和其子段落各提取一次，结果是完整的
    # [A, B, C, A, B, C]。先处理这种最明确的“整段重复”形态。
    if len(paragraphs) >= 2 and len(paragraphs) % 2 == 0:
        half = len(paragraphs) // 2
        if paragraphs[:half] == paragraphs[half:]:
            paragraphs = paragraphs[:half]
    unique: list[str] = []
    for paragraph in paragraphs:
        if not unique or paragraph != unique[-1]:
            unique.append(paragraph)
    return "\n\n".join(unique)


def text_to_html(text: str) -> str:
    """把规范化后的纯文本（段落以 \\n\\n 分隔）转成 TipTap 可识别的 HTML。

    每个段落包成 <p>，前端编辑器才能正确分段渲染。
    """
    # 最终保险：入库前清洗 NUL（EPUB 等未走 normalize 的路径也可能带）
    text = _strip_nuls(text)
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        return "<p></p>"
    return "".join(f"<p>{_html.escape(p)}</p>" for p in paragraphs)


def split_novel_chapters(text: str) -> tuple[list[dict], dict]:
    """把一整本小说文本按章节标题拆分。

    返回 (chapters, metadata)：
    - chapters: [{"title": "...", "content": "..."}]
    - metadata: 从书首元信息段落提取的字段（title / author / description）
    """
    lines = text.split("\n")
    splits: list[tuple[int, str]] = []  # (line_index, chapter_title)
    metadata: dict = {}

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        # 过滤明显不是章节标题的行
        if not _is_chapter_title(stripped):
            continue
        for pattern in _CHAPTER_PATTERNS:
            if _re.match(pattern, stripped):
                splits.append((i, stripped))
                break

    # 开头已明确给出单章标题时，保留该章边界；不能把标题塞进正文，
    # 更不能因正文超过 8000 字就凭空拆成多章。正文中仅一次提到章节
    # 的模糊匹配仍走原来的保字降级，不裁掉前文。
    single_opening_chapter = (
        len(splits) == 1 and all(not line.strip() for line in lines[:splits[0][0]])
        and (
            any(_re.match(pattern, splits[0][1]) for pattern in _CHAPTER_PATTERNS[:2])
            or splits[0][1] in _SHORT_SPECIAL_TITLES
        )
    )
    if len(splits) < 2 and not single_opening_chapter:
        # 拆不出章节 → 整本作为1章，每约8000字切一段
        chunks: list[dict] = []
        chunk_size = 8000
        for start in range(0, len(text), chunk_size):
            chunk_text = text[start:start + chunk_size].strip()
            if chunk_text:
                idx = start // chunk_size + 1
                normalized = normalize_novel_text(chunk_text)
                chunks.append({"title": f"第{idx}段", "content": normalized})
        return chunks, metadata

    chapters: list[dict] = []
    for idx, (line_idx, title) in enumerate(splits):
        next_idx = splits[idx + 1][0] if idx + 1 < len(splits) else len(lines)
        content = "\n".join(lines[line_idx + 1:next_idx]).strip()
        if content:
            chapters.append({"title": _strip_nuls(title)[:80], "content": content})

    # 规范化每章内容：合并「一行一句」为正常段落
    normalized: list[dict] = []
    for ch in chapters:
        content = normalize_novel_text(ch["content"])
        if content:
            normalized.append({"title": ch["title"], "content": content})

    # 章节前的文字：区分「书籍元信息」和「真序章」
    if splits and splits[0][0] > 0:
        preamble = "\n".join(lines[:splits[0][0]]).strip()
        if preamble:
            if _looks_like_metadata(preamble):
                # 书名/作者/简介等元信息 → 不作为序章，丢弃正文，只提取字段
                metadata = _extract_book_metadata(preamble)
            else:
                # 真正的序章正文 → 作为序章保留
                normalized_preamble = normalize_novel_text(preamble)
                if normalized_preamble:
                    normalized.insert(0, {"title": "序章", "content": normalized_preamble})

    return (normalized if normalized else chapters), metadata


def extract_chapters_and_meta(text: str) -> tuple[list[dict], dict]:
    """对外接口：拆章 + 提取元信息。等价于 split_novel_chapters。"""
    return split_novel_chapters(text)


def decode_text(raw: bytes) -> str:
    """自动检测编码并解码文本。

    顺序：UTF-8 → GB18030/GBK/GB2312/Big5 → chardet 探测 → 兜底 utf-8 errors='replace'。
    """
    # 1. 尝试 UTF-8
    try:
        text = raw.decode('utf-8')
        # 检查是否有大量替换字符
        if text.count('�') / max(len(text), 1) < 0.01:
            return _strip_nuls(text)
    except UnicodeDecodeError:
        logger.debug("文本编码检测失败，使用原始内容")

    # 2. 尝试 GB18030（兼容 GBK/GB2312）
    for encoding in ('gb18030', 'gbk', 'gb2312', 'big5'):
        try:
            text = raw.decode(encoding)
            if text.count('�') / max(len(text), 1) < 0.01:
                return _strip_nuls(text)
        except (UnicodeDecodeError, LookupError):
            continue

    # 3. 最后兜底：用 chardet 检测
    try:
        import chardet
        result = chardet.detect(raw)
        if result and result.get('encoding'):
            return _strip_nuls(raw.decode(result['encoding'], errors='replace'))
    except ImportError:
        logger.debug("chardet 未安装，跳过编码检测")

    # 4. 最终兜底
    text = raw.decode('utf-8', errors='replace')
    return text.replace("\x00", "")


def _strip_nuls(text: str) -> str:
    """统一清洗 NUL/控制字节（解码后立即调用，防入库报错与标题杂质）。

    网文 txt 常混入 NUL（\\x00，Postgres 拒绝）、DEL（\\x7f）等控制字符。
    保留 \\t 与 \\n（排版需要），其余 C0 控制字符全部移除。
    """
    if "\x00" not in text and "\x7f" not in text:
        return text
    return text.translate({c: None for c in range(0, 32) if c not in (9, 10, 13)}
                          | {127: None})


def _quote_comma_normalize(text: str) -> str:
    """半角引号/逗号规范化为中文全角（原稿常来自英文排版工具）。

    - 半角双引号 " 按交替规则转 "（开）“”（关）——与分段算法的状态机一致
    - 半角逗号 , 转 ，
    - 不碰数字/英文（避免 URL、代码等被误改）
    """
    if '"' not in text and "," not in text:
        return text
    out: list[str] = []
    open_quote = True
    for ch in text:
        if ch == '"':
            out.append("“" if open_quote else "”")
            open_quote = not open_quote
        elif ch == ",":
            out.append("，")
        else:
            out.append(ch)
    return "".join(out)
