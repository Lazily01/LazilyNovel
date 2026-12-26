"""写作守卫：章节号分配、修订次数硬顶、空章判定（代码级而非提示词级）。"""
from __future__ import annotations

from shared.models.chapter import Chapter

import time as _time
import re


def _author_request_text(message: str) -> str:
    """正文引用和代码示例不能授予本轮写入权限。"""
    return re.sub(r"""```[\s\S]*?```|“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"]*"|'[^']*'""", "", message or "")


def _requested_word_target(message: str) -> int | None:
    """Read an explicit approximate chapter target, never quoted prose counts."""
    from app.exceptions import BadRequest
    from app.services.story_service import BIBLE_WORD_COUNT_MIN, BIBLE_WORD_COUNT_MAX

    text = _author_request_text(message)
    range_values: list[tuple[int, int]] = []
    for clause in re.split(r"[，,。；;\n]", text):
        if re.search(r"(?:上章|前章|原文|样章|字数统计|已写).{0,12}\d", clause):
            continue
        range_values.extend(
            (int(lo), int(hi))
            for lo, hi in re.findall(
                r"(?<!\d)(\d{3,5})\s*(?:[-–—~～]|至|到)\s*(\d{3,5})\s*个?(?:中文)?字",
                clause,
            )
        )
    if range_values:
        if len(range_values) != 1:
            raise BadRequest("本章只能指定一个字数区间。")
        lo, hi = range_values[0]
        if (
            lo > hi
            or lo < BIBLE_WORD_COUNT_MIN
            or hi > BIBLE_WORD_COUNT_MAX
        ):
            raise BadRequest(
                f"请指定 {BIBLE_WORD_COUNT_MIN}～{BIBLE_WORD_COUNT_MAX} 字范围内的本章字数区间。"
            )
        if hi - lo != 400:
            raise BadRequest("当前硬字数门要求区间上下限相差 400 字，例如 1800～2200 字。")
        return lo + 200

    values = set()
    for clause in re.split(r"[，,。；;\n]", text):
        if re.search(r"(?:上章|前章|原文|样章|字数统计|已写).{0,12}\d", clause):
            continue
        values.update(int(a or b) for a, b in re.findall(
            r"(?:约|大约|目标(?:字数)?(?:为|是)?|字数(?:为|是)?|篇幅(?:为|是)?)\s*(\d{3,5})\s*字|(\d{3,5})\s*字左右", clause))
    if not values:
        return None
    if len(values) != 1 or not BIBLE_WORD_COUNT_MIN <= next(iter(values)) <= BIBLE_WORD_COUNT_MAX:
        raise BadRequest(f"请指定一个{BIBLE_WORD_COUNT_MIN}～{BIBLE_WORD_COUNT_MAX}字的本章目标。")
    return values.pop()


_APPEND_PARAGRAPH_RE = re.compile(
    r"(?:续写|补写|追加|继续写|接着写|往下写|再写)\s*(?:下一段|一段|后面一段|后续一段)"
)
_CHAPTER_SCOPE_IN_APPEND_RE = re.compile(
    r"第\s*[零一二三四五六七八九十百千\d]+\s*[章集]|下一[章集]|新[章集]"
    r"|[零一二三四五六七八九十百千\d]+\s*[章集]|写到|整章|重写|改写|修订|修改"
)


def _is_append_paragraph_request(message: str) -> bool:
    """明确要求在当前章节末尾续写/补写下一段（不含整章或开新章指令）。"""
    text = _author_request_text(message)
    if not _APPEND_PARAGRAPH_RE.search(text):
        return False
    return not _CHAPTER_SCOPE_IN_APPEND_RE.search(text)


def _author_write_intent(message: str) -> tuple[bool, bool, set[int] | None]:
    """直接写作命令和目标章；旧章局部只读不能吞掉明确的新章命令。"""
    from app.services.novel_split_service import _cn_to_int

    text = _author_request_text(message)
    chapter = r"第\s*([零一二三四五六七八九十百千\d]+)\s*[章集]"
    # 作者/前端明确点名写章工具时，按写作授权处理。否则「请调用 write_chapter
    # 写第2章并落库，不要把正文只写在回复里」会因为后半句的「不要写」被当成
    # 只读指令，工具集里连 write_chapter 都不给（实测整轮只查资料、0 字落库）。
    if re.search(r"(?:调用|使用|用)\s*write_chapter\b", text, re.IGNORECASE):
        targets = {
            n for raw in re.findall(chapter, text)
            if (n := _cn_to_int(raw)) is not None
        }
        return True, False, targets or None
    range_from = r"从\s*第\s*[零一二三四五六七八九十百千\d]+\s*[章集](?:\s*(?:开始|起|往后))?"
    commands = re.finditer(
        r"(?:^|[，,。；;：:\n])\s*"
        rf"(?:(?:写完(?:了)?|写好后|一键|让它(?:一下)?|给我|帮忙|请|帮我|先|再|仅|只|局部|正式|现在|直接|继续|连续|连着|从当前章节(?:结尾|末尾)?|按(?:照)?(?:(?:刚才|本轮|当前)(?:的)?)?(?:蓝图|大纲|章纲|细纲|(?:全书)?规划)|{range_from})\s*)*"
        r"(续写|补写|连写|多写|撰写|写作|写入|生成|创作|填充|追加|修订|修改|改稿|改写|重写|修正|润色|补足|写|改)"
        r"([^，,。；;\n]*)", text,
    )
    draft = edit = False
    targets: set[int] = set()
    for command in commands:
        verb, rest = command.groups()
        if rest.lstrip().startswith("建议"):
            continue
        is_edit = verb in {"修订", "修改", "改稿", "改写", "重写", "修正", "润色", "补足", "改"}
        edit |= is_edit
        draft |= not is_edit
        prefix_span = command.group(0)[:command.start(1) - command.start(0)]
        from_match = re.search(rf"从\s*{chapter}", prefix_span)
        start_num = _cn_to_int(from_match.group(1)) if from_match else None
        leading = re.match(rf"\s*(?:(?:新(?:的)?|已有(?:的)?|已保存(?:的)?|预留(?:的)?|空(?:白)?|现有(?:的)?)\s*)*({chapter}(?:\s*(?:和|与|及|、)\s*{chapter})*)", rest)
        if leading:
            targets.update(n for raw in re.findall(chapter, leading.group()) if (n := _cn_to_int(raw)) is not None)
        elif not is_edit:
            through = re.match(rf"(?:完|正文|章节)?(?:一直|一路|连续|直接)?(?:到|至){chapter}", rest.strip())
            if through and (end := _cn_to_int(through.group(1))) is not None and 1 <= end <= 1000:
                lo = start_num if (start_num is not None and 1 <= start_num <= end) else 1
                targets.update(range(lo, end + 1))
    if re.fullmatch(r"\s*(?:请|帮我)?\s*(?:继续|下一章|下一集|再写|接着写|往下写|写下去)\s*[。！!]?\s*", text):
        draft = True
    for clause in re.split(r"[，,。；;\n]|但(?:是)?", text):
        if not any(word in clause for word in (
            "只读", "只分析", "不改", "不要修改", "无需修改", "不需要修改", "不必修改",
            "不要写", "不写", "不要落库", "不落库",
        )):
            continue
        protected = {n for raw in re.findall(chapter, clause) if (n := _cn_to_int(raw)) is not None}
        for group in re.findall(r"第\s*([零一二三四五六七八九十百千\d]+(?:\s*、\s*[零一二三四五六七八九十百千\d]+)+)\s*[章集]", clause):
            protected.update(n for raw in group.split("、") if (n := _cn_to_int(raw.strip())) is not None)
        localized = bool(protected) or bool(re.search(r"(?:前|旧|已有|原有|原来|其他|其余)[^，。；\n]{0,12}(?:章|作品|设定)", clause))
        property_only = (not protected and bool(re.search(
            r"(?:不改|不要修改|无需修改|不需要修改|不必修改)[^，。；\n]{0,8}"
            r"(?:身份|人设|人物关系|设定|情节|剧情|故事背景)", clause)))
        if targets and property_only and not re.search(r"正文|文本|章节内容", clause):
            continue  # Preserving canon is a constraint on an authorized edit, not a global no-write order.
        if targets and localized and not (protected & targets):
            continue
        return False, False, set()
    return draft, edit, targets or None


def _author_write_refusal(deps, chapter_number: int) -> str | None:
    if chapter_number in getattr(deps, "turn_retained_drafts", {}):
        return f"⚠ 写入失败：第{chapter_number}章未达写作质量门，已保留草稿；本轮不再自动生成或换工具写入，请交作者决定。"
    message = str(getattr(deps, "user_message", "") or "")
    # 非对话内部调用没有作者消息；生产对话入口始终传本轮原始content。
    if not message.strip():
        return None
    draft, edit, targets = _author_write_intent(message)
    if not (draft or edit):
        return "⚠ 写入失败：本轮没有正文写入授权，请只分析或核查，不要写入章节。"
    if targets is not None and chapter_number not in targets:
        allowed = "、".join(str(number) for number in sorted(targets))
        return f"⚠ 写入失败：本轮正文写入仅限第{allowed}章，第{chapter_number}章未获授权，正文未修改。"
    return None


def _hard_length_gate(deps, chapter_number: int, body: str, target: int | None) -> None:
    """自动生成稿的客观字数门；失败留稿，不能成为正式正文或换工具旁路。"""
    if not target:
        return
    from app.exceptions import BadRequest
    from app.services.chapter_contract import word_gate_bounds, word_range_bounds
    from app.services.chapter_text import count_draft_words

    exact_low, exact_high = word_range_bounds(target)
    low, high = word_gate_bounds(target)
    words = count_draft_words(body)
    if low <= words <= high:
        return
    deps.turn_retained_drafts[chapter_number] = body
    reason = (
        f"第{chapter_number}章生成稿字数={words}，要求{exact_low}~{exact_high}"
        f"（工程容差{low}~{high}），未写入正文。"
        "已保留可恢复草稿，本轮不再自动生成或换工具写入；请作者核对后决定如何修订。"
    )
    deps.turn_draft_reasons[chapter_number] = reason
    raise BadRequest(reason)


def _next_chapter_number(db, story_id: int) -> int:

    row = (
        db.query(Chapter.chapter_number)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number.desc())
        .first()
    )
    return (row[0] + 1) if row else 1


# ─── 修订次数硬顶（防「修→检→再修」死循环，代码级而非提示词级） ───


_REVISE_WINDOW_SEC = 600          # 滑动窗口：10 分钟
_REVISE_LIMIT_PER_CHAPTER = 2     # 同一章在窗口内最多自动修订 2 次
_REVISE_COUNTER: dict[tuple[int, int], list[float]] = {}


def _revise_allowed(story_id: int, chapter_number: int) -> bool:
    """同一章在滑动窗口内的修订次数限制。达到上限返回 False（停止打磨交作者决定）。"""
    key = (story_id, chapter_number)
    now = _time.monotonic()
    stamps = [t for t in _REVISE_COUNTER.get(key, []) if now - t < _REVISE_WINDOW_SEC]
    if len(stamps) >= _REVISE_LIMIT_PER_CHAPTER:
        return False
    stamps.append(now)
    _REVISE_COUNTER[key] = stamps
    return True


# ─── 单轮自主打磨预算（2026-09-21：治「写一章要七八轮检查重写」的金手指循环）───
#
# 提示词承诺「最多 2 轮」但代码管不到（诊断结论：真停止条件是 request_limit=16）。
# 计数器挂在 _ConvDeps 上（每轮用户消息新建）→ 天然按轮计、跨轮不累积：
# - 检查 ≤1 次/轮（check_chapter / check_appeal 合计）—— 2026-09-22 收紧：
#   提示词要求「非关键章不自检」被模型无视（实测仍跑 2 次），改由代码闸保证
# - 自主修订 ≤1 次/轮（revise_chapter；跨轮由作者决定）
# - 整章重写 ≤1 次/轮（rewrite_chapter）—— 重型操作单独收紧；沙盒实测发现
#   agent 会在 revise 被拒后用 rewrite 绕开（「修不动就整章重写」正是诊断里
#   预言的无闸门之路）
# 用户显式指令不受限 —— 限的是 agent 在**一轮里**自作主张的打磨次数：
# 下一轮再说「再改一次/重写」，预算是新的（作者主权 = 跨轮）。
MAX_CHECKS_PER_TURN = 1
MAX_REVISES_PER_TURN = 1
MAX_REWRITES_PER_TURN = 1
# 读前文（search_chapter_content）≤1 次/轮：2026-09-22 实测第 11 章一轮里
# agent 逐章读了 5 次前文（每次一个完整往返 ≈20s），而写章工具的上下文里
# 已经有上一章结尾与锚点 —— 这是纯重复劳动，砍掉即省 ~100s/章。
MAX_READS_PER_TURN = 1
# 作者明确要求跨章修稿：目标章 + 最多 3 章前文，仍比纯只读审计更紧。
MAX_CROSS_CHAPTER_EDIT_READS_PER_TURN = 4
# 作者明确要求跨章核对时，1 次检索不足以取得两章原文；仍设硬顶防无限逐章读取。
MAX_AUDIT_READS_PER_TURN = 8
# 连写上限：一轮最多写几章（「连写 3 章」这类请求的护栏）
MAX_WRITES_PER_TURN = 5

_TURN_BUDGET_FIELD = {
    "check": ("turn_checks_used", MAX_CHECKS_PER_TURN, "检查"),
    "revise": ("turn_revises_used", MAX_REVISES_PER_TURN, "自主修订"),
    "rewrite": ("turn_rewrites_used", MAX_REWRITES_PER_TURN, "整章重写"),
    "read": ("turn_reads_used", MAX_READS_PER_TURN, "读前文"),
}

_CROSS_CHAPTER_SCOPE = re.compile(
    r"前[两二三四五六七八九十\d]+章|前几章|多章|跨章|全书|"
    r"第[一二三四五六七八九十\d]+章.{0,30}第[一二三四五六七八九十\d]+章"
)
_READ_INTENT = ("读取", "读", "核对", "核查", "对照", "比对", "检索", "查阅", "回看", "参考", "参照")
_EDIT_INTENT = ("修订", "修改", "修第", "改第", "重写", "改写", "润色", "纠正", "续写", "写第", "生成第")


def _cross_chapter_edit_request(message: str) -> bool:
    return bool(
        _CROSS_CHAPTER_SCOPE.search(message)
        and any(word in message for word in _READ_INTENT)
        and any(word in message for word in _EDIT_INTENT)
    )


def _same_chapter_write_refusal(deps, chapter_number: int) -> str | None:
    """同一章一轮内只允许 write_chapter 一次（None=放行，str=拒绝理由）。

    2026-09-22 实测：agent 写完发现字数超目标，直接**再写一遍同一章**（一轮两次
    写 = 多花一整次生成 + 一整次往返）。改写请走 revise_chapter / rewrite_chapter
    —— 它们各有一轮预算，且 revise 带漂移检查，比「重写一遍」安全。
    """
    refusal = _author_write_refusal(deps, chapter_number)
    if refusal:
        return refusal
    if chapter_number > 1:
        from app.core.database import SessionLocal
        from app.services.chapter_status import chapter_statuses, draft_notice

        with SessionLocal() as db:
            prev = db.query(Chapter).filter_by(story_id=deps.story_id, chapter_number=chapter_number-1).first()
            if prev is not None and chapter_statuses(db, [prev])[prev.chapter_number] == "draft":
                return "⚠ 写入失败：" + draft_notice(prev.chapter_number)
    if _chapter_has_text(deps.story_id, chapter_number):
        return (
            f"⚠ 写入失败：第{chapter_number}章已有正文。write_chapter 只用于空章或新章；"
            "局部修改请用 revise_chapter，作者明确要求整章重写时用 rewrite_chapter。"
        )
    used = getattr(deps, "turn_written_chapters", None)
    if used is None:
        deps.turn_written_chapters = []
        used = deps.turn_written_chapters
    limit = min(max(int(getattr(deps, "turn_write_limit", MAX_WRITES_PER_TURN)), 1), 10)
    if len(used) >= limit:
        return (
            f"本轮已连写 {len(used)} 章（上限 {limit} 章，防一次跑太久无反馈）。"
            "请先把这几章交给作者看，作者说继续再写下一批。"
        )
    if chapter_number in used:
        return (
            f"第{chapter_number}章本轮已经写过了。要改稿请用 revise_chapter（带漂移检查）"
            "或 rewrite_chapter（每轮 1 次）；不要重复调用 write_chapter。"
        )
    used.append(chapter_number)
    return None


def _release_chapter_slot(deps, chapter_number: int) -> None:
    """放回「本章本轮已写过」的占位（写失败且**未落库**时调用）。

    占位在调用前登记（防同一章一轮写两遍），但失败（上游断流等）并不产出正文 ——
    不放回的话，模型在同一轮里的重试会被自己的护栏拒绝，这一章整轮就废了。
    2026-09-22 实测：第 7 章首次调用遇到 `incomplete chunked read`（已流 2535 字
    但未落库），第二次调用被拒「第7章本轮已经写过了」→ 作者看到
    「第7章未能写入，请你回复重试第7章」。
    """
    used = getattr(deps, "turn_written_chapters", None)
    if used and chapter_number in used:
        used.remove(chapter_number)


def _post_write_revise_refusal(deps, chapter_number: int) -> str | None:
    """本轮刚写完的章，不允许 agent 再自动 revise/rewrite（None=放行）。

    write_chapter 内部已经跑过机械检查 + best-of-N 修订 + 风险触发的语义检查；
    agent 拿到「已写完」回执后再修，是 2026-10-28 实测里「一章修四五遍」的主因。
    作者在同一轮明确要求修订（消息里带修订/修改/重写等）时才放行。
    """
    written = getattr(deps, "turn_written_chapters", None) or []
    if chapter_number not in written:
        return None
    _draft, edit, _targets = _author_write_intent(str(getattr(deps, "user_message", "") or ""))
    if edit:
        return None
    return (
        f"第{chapter_number}章刚由本轮 write_chapter 写完，内置流水线已完成机械修订与验收。"
        "本轮不要自动再修订或重写；请直接报告结果，作者要求再改时再改。"
    )


def _chapter_has_text(story_id: int, chapter_number: int) -> bool:
    """该章是否已有正文（分辨失败是「没写出来」还是「写了但收尾报错」）。"""
    try:
        from app.core.database import SessionLocal
        from shared.models.chapter import Chapter

        with SessionLocal() as db:
            row = (
                db.query(Chapter)
                .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number)
                .first()
            )
            from app.services.chapter_status import content_status

            return bool(row) and content_status(row.novel_content) != "empty"
    except Exception:  # noqa: BLE001 查不到时按「有内容」处理：宁可少放行一次，也不放行重复写
        return True


def _turn_budget_refusal(deps, kind: str) -> str | None:
    """每轮预算记账：None=放行；str=拒绝理由（工具直接返回给 agent）。

    kind: "check"（检查类工具）| "revise"（自主修订）| "rewrite"（整章重写）| "read"（前文读取）。
    其他值一律 ValueError —— 调用点打错字必须炸出来，不能静默滑进默认分支。
    """
    if kind not in _TURN_BUDGET_FIELD:
        raise ValueError(f"未知预算类型: {kind!r}")
    field, limit, label = _TURN_BUDGET_FIELD[kind]
    if kind == "read":
        message = str(getattr(deps, "user_message", "") or "")
        if _cross_chapter_edit_request(message):
            limit = MAX_CROSS_CHAPTER_EDIT_READS_PER_TURN
        # 纯只读跨章审计可读更多；普通写章/单章修订仍只读 1 次。
        elif (
            ("章" in message or "全书" in message)
            and any(word in message for word in ("只读", "核对", "核查", "对照", "比对", "逐章", "检索", "读取"))
            and not any(word in message for word in ("写第", "续写", "生成第", "重写", "改写", "修订", "润色"))
        ):
            limit = MAX_AUDIT_READS_PER_TURN
    used = getattr(deps, field, 0)
    if used >= limit:
        if kind == "read":
            return (
                f"本轮的{label}预算已用完（每轮上限 {limit} 次）。"
                "请用已读章节完成核对；若还需更多前文，请说明未读范围并请作者分轮继续。"
            )
        return (
            f"本轮的{label}预算已用完（每轮上限 {limit} 次，防「修→检→再修」死循环）。"
            "请把已发现的问题如实汇总给作者，由作者决定下一步；不要自行继续打磨。"
        )
    setattr(deps, field, used + 1)
    return None


def _is_blank_chapter(content: str | None) -> bool:
    """空章判定：实现已收到 services.chapter_text（与字数口径同一处）。"""
    from app.services.chapter_text import is_blank_chapter

    return is_blank_chapter(content)



# ─── 作者意图闸（2026-09-22 架构收口）────────────────────────────────
#
# 自检/验收/规划这三件事已经内置进写章流水线（节拍规划、机械检查、关键章一致性
# 检查自动跑）。agent 仍会习惯性重复调用它们 —— 提示词改了也不听（实测第 14/17 章）。
# 这里按**作者本轮消息的意图**授权：说了「检查/自检/验收/规划/看看」才放行，
# 否则返回说明。这样「一章要跑几个 LLM 调用」由作者的意图决定，不由 agent 的
# 心情决定。
_USER_INTENT_HINTS = (
    "检查", "自检", "验收", "规划", "节拍", "看看", "看一下", "查一下", "核查", "复核", "审",
)


def _author_asked(deps, *hints: str) -> bool:
    msg = str(getattr(deps, "user_message", "") or "")
    words = hints or _USER_INTENT_HINTS
    return any(w in msg for w in words)


def _intent_refusal(deps, tool_label: str) -> str | None:
    """作者没点名要这件事时，返回说明（None=放行）。"""
    if _author_asked(deps):
        return None
    return (
        f"{tool_label}已内置在写章流程里（写章时自动跑：节拍规划 / 机械检查 / "
        "关键章一致性检查），结果已随写章结果返回，无需你重复调用。"
        "若你确实认为需要单独再跑一次，请先向作者说明理由并请他确认。"
    )
