"""章节正文 HTML ↔ 纯文本 转换 + 字数口径 + 版本快照。

历史上有 3 处各自实现且行为不一致（conversation_tools 版会丢 HTML 实体、
`<br>` 不换行），统一到此，消除漂移与 bug。

字数口径（strip_html_tags / count_content_words）物理实现已移到
shared/text_stats.py：ORM 钩子要用它，而 shared 不得反向 import app。本模块
re-export，故对调用方仍是唯一入口。
"""
from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from app.models.chapter_revision import ChapterRevision
from app.utils.helpers import utc_now

# 字数口径的实现物理位于 shared/text_stats（ORM 钩子要用它，shared 不得反向 import
# app）；此处 re-export，调用方的 import 路径保持 app.services.chapter_text 不变。
from shared.text_stats import count_content_words, strip_html_tags  # noqa: F401

def prose_text_to_html(content: str) -> str:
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


def normalize_brick_paragraphs(
    text: str, *, max_para_chars: int = 200, target_para_chars: int = 120, min_chapter_chars: int = 800,
) -> tuple[str, int]:
    """零 LLM 确定性拆解超长砖头段（仅处理超过 max_para_chars 的段落，零字词删改）。

    保留正常短段与全部原字词不变；当成章正文（≥800 字）因模型漏输换行膨胀为数百字大坨（如第3章 831 字）时，
    按引号完整度与句末边界温和切分成适合网文阅读的自然段，避免污染正文与下游事件原句抽取。
    返回 (处理后文本, 被切分的砖头段数)。
    """
    import re as _re
    from app.services.novel_split_service import _resegment_long_paragraph

    if len(_re.sub(r"\s+", "", text or "")) < min_chapter_chars:
        return text or "", 0
    raw_paras = [p.strip() for p in _re.split(r"\n+", text or "") if p.strip()]
    if not raw_paras:
        return text or "", 0

    fixed_paras: list[str] = []
    split_bricks = 0
    for para in raw_paras:
        plain_len = len(_re.sub(r"\s+", "", para))
        if plain_len <= max_para_chars:
            fixed_paras.append(para)
            continue

        sentences = _resegment_long_paragraph(para)
        if len(sentences) <= 1:
            fixed_paras.append(para)
            continue

        split_bricks += 1
        bucket: list[str] = []
        bucket_len = 0
        for sent in sentences:
            s_len = len(_re.sub(r"\s+", "", sent))
            starts_dialogue = sent[:1] in ('“', '「', '『', '"')
            # 遇到独立对白开头，或当前段已接近 target_para_chars 时落段
            if bucket and (
                (starts_dialogue and bucket_len >= 40)
                or bucket_len + s_len > target_para_chars
            ):
                fixed_paras.append("".join(bucket))
                bucket = [sent]
                bucket_len = s_len
            else:
                bucket.append(sent)
                bucket_len += s_len
        if bucket:
            fixed_paras.append("".join(bucket))

    return "\n\n".join(fixed_paras), split_bricks


def normalize_mobile_paragraphs(
    text: str, *, max_chars: int = 30, max_sentences: int = 2, min_chapter_chars: int = 800,
) -> tuple[str, int]:
    """零 LLM 把长段拆成手机屏短段（只调段落，不改一个字）。

    真人网文的段落中位是 16-24 字、短段（≤20字）占一半以上；模型默认
    写 30-60 字中段，手机阅读像砖头。这里在句末标点处切分，每段最多
    max_sentences 句且不超过 max_chars；引号未闭合的跨句、以及紧跟对白的
    「他说/她问」归属句会粘回去，避免拆散对白。短文本（<800字）不动。
    返回 (处理后文本, 被切分的段数)。
    """
    import re as _re

    source = text or ""
    if min_chapter_chars > 0 and len(_re.sub(r"\s+", "", source)) < min_chapter_chars:
        return source, 0
    raw_paras = [p.strip() for p in _re.split(r"\n+", source) if p.strip()]
    if not raw_paras:
        return source, 0

    def _sentences(para: str) -> list[str]:
        parts = [p.strip() for p in _re.split(r"(?<=[。！？!?…])", para) if p.strip()]
        merged: list[str] = []
        depth = 0
        for sent in parts:
            prev = merged[-1].rstrip() if merged else ""
            if merged and (
                depth > 0
                or (
                    prev.endswith(("”", "」"))
                    and len(sent) <= 15
                    and _re.search(r"[说问道喊叫笑]", sent)
                )
            ):
                merged[-1] += sent
            else:
                merged.append(sent)
            depth += sent.count("“") - sent.count("”") + sent.count("「") - sent.count("」")
        return merged

    fixed: list[str] = []
    split_count = 0
    for para in raw_paras:
        sentences = _sentences(para)
        if len(para) <= max_chars and len(sentences) <= max_sentences:
            fixed.append(para)
            continue
        split_count += 1
        bucket: list[str] = []
        for sent in sentences:
            current = "".join(bucket)
            starts_dialogue = sent.startswith(("“", "「"))
            if bucket and (
                len(current) + len(sent) > max_chars
                or len(bucket) >= max_sentences
                or (starts_dialogue and not current.startswith(("“", "「")))
            ):
                fixed.append(current)
                bucket = []
            bucket.append(sent)
        if bucket:
            fixed.append("".join(bucket))

    if split_count == 0:
        return source, 0
    return "\n\n".join(fixed), split_count


def shape_paragraphs_for_style(
    text: str,
    *,
    paragraph_median_max: float,
    short_para_min: float,
    min_chapter_chars: int = 800,
) -> tuple[str, int]:
    """仅对短段型声线（热爽/甜宠等）在句末边界拆长段，不改字词。

    长段/低对话型声线（冷峻/文学/古典）保留原段落形态；段落中位目标上界放宽
    到 >28 或短段目标 <40% 时完全不处理，避免再犯「全局强制手机切段」的老错。
    """
    if paragraph_median_max > 28 or short_para_min < 0.4:
        return text or "", 0
    max_chars = max(20, min(24, int(round(paragraph_median_max))))
    return normalize_mobile_paragraphs(
        text, max_chars=max_chars, max_sentences=2, min_chapter_chars=min_chapter_chars,
    )


def merge_environment_opening(
    text: str,
    *,
    hero: str = "",
    max_first_chars: int = 45,
) -> tuple[str, int]:
    """强钩子文风下，把环境开场挪到人物/动作之后（不改字词）。

    模型即使被要求「第一句人物/冲突入画」，仍常写「白炽灯管嗡鸣」这类环境开场：
    1) 同段首句是环境、后一句出现人物/动作 → 把环境句后移，首句立刻落到人物；
    2) 整段都是短环境 → 并入下一段，不直接删句丢信息。
    """
    import re as _re

    paras = [p.strip() for p in _re.split(r"\n+", text or "") if p.strip()]
    if not paras:
        return text or "", 0
    markers = (
        "光", "灯", "风", "雨", "雪", "夜", "暮", "晨", "空气", "窗", "门",
        "天", "云", "街", "走廊", "诊室", "屋", "房间", "声", "响", "气", "味",
    )
    action_re = _re.compile(
        r"说|问|喊|道|看|望|盯|笑|叹|站|坐|躺|走|跑|冲|推|拉|进|出|抬|低|伸|"
        r"握|攥|放|拿|搓|合|掀|按|摸|转|开|关|递|接|停|倒|拍|敲"
    )

    def _is_env_sentence(sentence: str) -> bool:
        compact = _re.sub(r"\s+", "", sentence)
        if not compact or len(compact) > max_first_chars:
            return False
        if any(q in sentence for q in ('“', '「', '『', '"')):
            return False
        if hero and hero in sentence:
            return False
        if _re.search(r"[他她我你]", sentence):
            return False
        if action_re.search(sentence):
            return False
        return any(m in sentence for m in markers)

    def _split_lead_sentences(paragraph: str) -> list[str]:
        parts: list[str] = []
        start = 0
        for match in _re.finditer(r"[。！？!?…]+[”」』\"]?", paragraph):
            parts.append(paragraph[start:match.end()])
            start = match.end()
        if start < len(paragraph):
            parts.append(paragraph[start:])
        return [p for p in parts if p.strip()]

    first = paras[0]
    sentences = _split_lead_sentences(first)
    idx = 0
    while idx < len(sentences) and _is_env_sentence(sentences[idx]):
        idx += 1
    if 0 < idx < len(sentences):
        following = sentences[idx]
        has_person = (
            (hero and hero in following)
            or any(q in following for q in ('“', '「', '『', '"'))
            or bool(_re.search(r"[他她我你]", following))
            or bool(action_re.search(following))
        )
        if has_person:
            lead = "".join(sentences[:idx])
            reordered = "".join([sentences[idx], lead, *sentences[idx + 1:]])
            return "\n\n".join([reordered, *paras[1:]]), 1

    if len(paras) < 2:
        return text or "", 0
    if len(_re.sub(r"\s+", "", first)) > max_first_chars:
        return text or "", 0
    if any(q in first for q in ('“', '「', '『', '"')):
        return text or "", 0
    if hero and hero in first:
        return text or "", 0
    if not any(m in first for m in markers):
        return text or "", 0
    merged = first.rstrip() + paras[1].lstrip()
    return "\n\n".join([merged, *paras[2:]]), 1


def detect_dominant_quote_corner(text: str | None) -> bool | None:
    """识别样本正文的引号风格偏好：True=直角引号「」，False=弯引号“”，None=样本不足/均衡。"""
    source = text or ""
    corner = source.count("「") + source.count("」")
    curly = source.count("“") + source.count("”")
    if corner == 0 and curly == 0:
        return None
    if corner >= 4 and corner >= curly * 2:
        return True
    if curly >= 4 and curly >= corner * 2:
        return False
    return None


def unify_dialogue_quotes(
    text: str,
    *,
    prefer_corner: bool | None = None,
    min_chapter_chars: int = 800,
) -> tuple[str, int]:
    """零 LLM 确定性统一章节对话引号风格（「」 vs “”），不改字词、不破坏书名号或英文撇号。

    prefer_corner=None 时：若同章混用两套引号，自动归一到本章占多数的那套（平手归弯引号“”）；
    若章节本身已统一且 >=800 字外/无混用，保持原样。
    prefer_corner=True/False 时（跨章连写沿用首章/前文标准），统一替换为指定引号风格。
    """
    import re

    source = text or ""
    if not source.strip():
        return source, 0
    if min_chapter_chars > 0 and len(re.sub(r"\s+", "", source)) < min_chapter_chars:
        return source, 0

    corner_count = source.count("「") + source.count("」")
    curly_count = source.count("“") + source.count("”")
    if corner_count == 0 and curly_count == 0:
        return source, 0

    if prefer_corner is None:
        # 只在同章混用两套对白引号时归一；单一风格不动
        if corner_count == 0 or curly_count == 0:
            return source, 0
        target_corner = corner_count > curly_count
    else:
        target_corner = prefer_corner

    changes = 0
    if target_corner:
        if curly_count == 0:
            return source, 0
        out, n1 = re.subn(r"“([^”\n]*)”", r"「\1」", source)
        out, n2 = re.subn(r"‘([^’\n]*)’", r"『\1』", out)
        changes = n1 + n2
    else:
        if corner_count == 0:
            return source, 0
        out, n1 = re.subn(r"「([^」\n]*)」", r"“\1”", source)
        out, n2 = re.subn(r"『([^』\n]*)』", r"‘\1’", out)
        changes = n1 + n2
    return (out if changes > 0 else source), changes


def cap_narrative_dashes(
    text: str, *, limit: int = 3, min_chapter_chars: int = 800,
) -> tuple[str, int]:
    """零 LLM 折叠叙述层过密的破折号（对白内的停顿/抢话不动）。

    模型会把「——」当逗号用，成章动辄 8~10 处。检测器按全章 ≤5 判罚，
    但直接全替换会毁掉对白里的截断（「你他妈——」）。这里只处理**引号外**
    且后面还有正文的叙述破折号：保留前 limit 处，其余换成逗号。
    返回 (处理后文本, 折叠处数)。
    """
    import re

    source = text or ""
    if limit < 0 or min_chapter_chars > 0 and len(re.sub(r"\s+", "", source)) < min_chapter_chars:
        return source, 0

    kept = 0
    replaced = 0
    lines: list[str] = []
    for line in source.split("\n"):
        buf: list[str] = []
        in_quote = False
        i = 0
        while i < len(line):
            ch = line[i]
            if ch in "“「『":
                in_quote = True
            elif ch in "”」』":
                in_quote = False
            if not in_quote and line.startswith("——", i):
                after = line[i + 2:i + 3]
                before = line[i - 1:i]
                # 只折「句中解释/停顿」，句尾截断（下一字符是标点或段尾）保留
                breakable = bool(after) and after not in "，。！？；：、”」』…—" and before not in "，。！？；：、“「『"
                if breakable:
                    if kept < limit:
                        kept += 1
                    else:
                        buf.append("，")
                        replaced += 1
                        i += 2
                        continue
            buf.append(ch)
            i += 1
        lines.append("".join(buf))
    if replaced == 0:
        return source, 0
    return "\n".join(lines), replaced


def _canon_replay_key(paragraph: str) -> str:
    import re

    return re.sub(r"[\s，。！？、；：,.!?;\"'“”‘’「」『』—…·《》（）()]+", "", paragraph or "")


def _looks_synthetic_loop(canon: str) -> bool:
    import re

    if len(set(canon)) < 6:
        return True
    return bool(re.fullmatch(r"(.{2,30}?)\1{2,}", canon))


def dedup_repeated_paragraphs(
    text: str,
    *,
    min_chapter_chars: int = 800,
    window: int = 6,
) -> tuple[str, int]:
    """零 LLM 去除流式分块边界或紧邻段落间的重复复读段（如三段对白原地重演）。

    安全边界：跳过短文本（<800 字）及测试用的单字符/机械循环串（如「甲」*20），
    只剔除最近 window 段内高度相似（>=0.86）或近 10 段内完整重复的真实叙事/对话段。
    """
    import re
    from difflib import SequenceMatcher

    source = text or ""
    if not source.strip():
        return source, 0
    if min_chapter_chars > 0 and len(re.sub(r"\s+", "", source)) < min_chapter_chars:
        return source, 0

    paragraphs = [p.strip() for p in re.split(r"\n+", source) if p.strip()]
    if not paragraphs:
        return source, 0

    def _dedup_sentence_blocks(paragraph: str) -> tuple[str, int]:
        """段内连续重复句块折叠：A / A·B·A·B 这类模型复读不跨段也能清掉。

        跳过单字符/整段高度重复的合成循环（≥6 次整体重复），避免把测试夹具
        或刻意排比当成模型复读；真实稿里的 2~3 次复读仍会折叠。
        """
        canon = _canon_replay_key(paragraph)
        if len(set(canon)) < 6 or re.fullmatch(r"(.{2,30}?)\1{5,}", canon):
            return paragraph, 0
        tokens = re.findall(r"[^。！？!?…]+[。！？!?…]+[”」』\"]?|[^。！？!?…]+$", paragraph)
        tokens = [t for t in tokens if t.strip()]
        if len(tokens) < 2:
            return paragraph, 0
        keys = [re.sub(r"\s+", "", t) for t in tokens]
        removed_here = 0
        changed = True
        while changed:
            changed = False
            for start in range(len(tokens)):
                for period in (1, 2, 3, 4):
                    if start + 2 * period > len(tokens):
                        continue
                    block = keys[start:start + period]
                    if sum(len(k) for k in block) < 12:
                        continue
                    if keys[start + period:start + 2 * period] != block:
                        continue
                    reps = 2
                    while (
                        start + (reps + 1) * period <= len(tokens)
                        and keys[start + reps * period:start + (reps + 1) * period] == block
                    ):
                        reps += 1
                    del tokens[start + period:start + reps * period]
                    del keys[start + period:start + reps * period]
                    removed_here += (reps - 1) * period
                    changed = True
                    break
                if changed:
                    break
        return "".join(tokens), removed_here

    kept: list[str] = []
    kept_keys: list[str] = []
    removed = 0
    for para in paragraphs:
        para, sentence_removed = _dedup_sentence_blocks(para)
        removed += sentence_removed
        if not para.strip():
            continue
        canon = _canon_replay_key(para)
        is_dup = False
        if 12 <= len(canon) <= 220 and not _looks_synthetic_loop(canon):
            nums = re.findall(r"\d+|[一二两三四五六七八九十]+", canon)
            for prev_key in kept_keys[-window:]:
                if canon == prev_key:
                    is_dup = True
                    break
                if (
                    len(canon) >= 22
                    and nums == re.findall(r"\d+|[一二两三四五六七八九十]+", prev_key)
                    and abs(len(canon) - len(prev_key)) <= max(4, len(prev_key) // 10)
                    and SequenceMatcher(None, prev_key, canon).ratio() >= 0.93
                ):
                    is_dup = True
                    break
            if not is_dup and (len(canon) >= 18 or "「" in para or "“" in para):
                if canon in kept_keys[-12:]:
                    is_dup = True
        if is_dup:
            removed += 1
            continue
        kept.append(para)
        kept_keys.append(canon)

    if removed == 0:
        return source, 0
    return "\n\n".join(kept), removed


def count_draft_words(text: str | None) -> int:
    """Count the HTML that a prose draft will actually persist as."""
    import re

    source = text or ""
    if re.search(r"</?[a-zA-Z][^>]*>", source):
        return count_content_words(source)
    return count_content_words(prose_text_to_html(source))

def html_to_text(html: str) -> str:
    """Use the same source text as analyzer, search and writing references."""
    from shared.plain_text import html_to_plain
    return html_to_plain(html)


def is_blank_chapter(html: str | None) -> bool:
    """空章判定：剥标签后为空或仅占位（「（空）」/「-」/「无」）。

    使用方：写作守卫（不许重复写空章）、写后事实同步（不给空章抽事实，否则 LLM
    会把提示词里的 few-shot 示例当正文抽出来污染事实库）。
    放在这里是因为它和字数口径一样属于「章节正文的公共判定」，两处各自实现会漂移。
    """
    text = strip_html_tags(html).strip()
    return text in ("", "（空）", "-", "无") or len(text) <= 1


# ─── 章节版本快照（规范实现） ────────────────────────────
# 策略：同一章相邻快照内容相同则跳过；同一章两次快照间隔小于该秒数则跳过；
# 每章最多保留 REVISION_KEEP_PER_CHAPTER 条，超出裁剪最旧的。
REVISION_MIN_INTERVAL_SECONDS = 30
REVISION_KEEP_PER_CHAPTER = 100


def _as_naive_utc(dt: datetime.datetime | None) -> datetime.datetime | None:
    """统一成 naive UTC：DateTime 列（无时区）读回的是 naive 时间，utc_now() 是 aware，
    直接相减会 TypeError；PostgreSQL/SQLite 两边的列类型也不一致，统一转换最稳。"""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def _revision_word_count(source: str | None) -> int:
    """快照字数：与正文同一口径。

    历史上这里是「非空白字符数」，于是版本历史里某个版本显示 7,950 字、切回正文
    却是 8,040 字，同一个「字」在界面上两个数。已随全项目统一（旧快照由
    backfill_word_count 一并重算），面板上不再出现两套数。
    """
    return count_content_words(source)


def snapshot_chapter_revision(
    db: Session,
    chapter,
    source: str | None,
    throttle: bool = True,
) -> bool:
    """为章节创建内容历史快照（保存旧内容用）。返回是否真正写入了快照。

    规范入口：去重（与最新快照内容相同则跳过）→ 限频（throttle=True 时，
    距上一条快照不足 REVISION_MIN_INTERVAL_SECONDS 则跳过，避免自动保存噪音）
    → 写入 → 裁剪到每章 REVISION_KEEP_PER_CHAPTER 条上限。

    - source：要快照的正文原文（含 HTML），通常是保存前的旧内容。
    - throttle=False：跳过限频，用于恢复版本、显式「另存版本」等重要写入；
      内容去重仍然生效。
    - 只 flush 不 commit：由调用方决定事务边界。
    """
    latest = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.id.desc())
        .first()
    )
    # 去重：与最新一条快照内容完全相同 → 不重复记录
    if latest is not None and latest.novel_content == source:
        return False
    # 限频：距上一条快照不足 REVISION_MIN_INTERVAL_SECONDS → 跳过
    if throttle and latest is not None and latest.created_at is not None:
        elapsed = (_as_naive_utc(utc_now()) - _as_naive_utc(latest.created_at)).total_seconds()
        if 0 <= elapsed < REVISION_MIN_INTERVAL_SECONDS:
            return False

    db.add(ChapterRevision(
        chapter_id=chapter.id,
        novel_content=source,
        word_count=_revision_word_count(source),
    ))
    db.flush()

    # 保留上限：超出部分删除最旧的
    stale_ids = [
        row[0]
        for row in db.query(ChapterRevision.id)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.id.desc())
        .offset(REVISION_KEEP_PER_CHAPTER)
        .all()
    ]
    if stale_ids:
        db.query(ChapterRevision).filter(ChapterRevision.id.in_(stale_ids)).delete(
            synchronize_session=False
        )
    return True
