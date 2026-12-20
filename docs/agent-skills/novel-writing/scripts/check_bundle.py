#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""novel-writing 交付契约校验器。

它检查可机械验证的契约：字段、场景转折、锚点、字数、引文、结论、记忆增量。
它不评价文采，也不能判断人物动机是否可信。

用法：
    python3 check_bundle.py work/ch-012.bundle.json --manuscript chapters/ch-012.md
    python3 check_bundle.py ... --json
    python3 check_bundle.py --selftest

退出码：0 无错误；1 有错误；2 输入/解析失败。
"""

import argparse
import copy
import json
import re
import sys

CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
MD_HEADING_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s")
MD_FENCE_RE = re.compile(r"(?m)^\s*```")
MD_LIST_RE = re.compile(r"(?m)^\s*(?:[-*+]\s|\d+[.)]\s)")
MD_RULE_RE = re.compile(r"(?m)^\s*(?:---+|\*\*\*+)\s*$")
MD_BOLD_RE = re.compile(r"\*\*[^*]+\*\*")
TRAILER_RE = re.compile(r"(?:本章完|未完待续|全文完)")
TITLE_RE = re.compile(r"^\s*第[0-9一二三四五六七八九十百零两]+章")
SENTENCE_RE = re.compile(r"[。！？!?…]+")

ISSUE_TYPES = {"continuity", "contract", "causality", "craft", "voice", "reader"}
SEVERITIES = {"must_fix", "should_fix", "suggestion"}
VERDICTS = {"pass", "needs_revision", "re_plan"}
MODES = {"patch", "scene_rewrite", "re_plan"}
COUNT_MODES = {"cjk", "chars"}
STATUSES = {"drafted", "reviewed", "patched", "delivered", "blocked"}


def norm(text):
    """引文比对：去掉所有空白，保留标点与汉字。"""
    return re.sub(r"\s+", "", text or "")


def count_cjk(text):
    return len(CJK_RE.findall(text or ""))


def count_chars(text):
    return len(re.sub(r"\s+", "", text or ""))


def is_nonempty_str(value):
    return isinstance(value, str) and value.strip() != ""


def is_str_list(value):
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


class Report(object):
    def __init__(self):
        self.errors = []
        self.warnings = []
        self.stats = {}

    def error(self, code, path, message):
        self.errors.append({"code": code, "path": path, "message": message})

    def warn(self, code, path, message):
        self.warnings.append({"code": code, "path": path, "message": message})

    @property
    def ok(self):
        return not self.errors


def _require(report, obj, key, kind, path):
    if key not in obj:
        report.error("E_FIELD_MISSING", path + "." + key, "缺少必填字段")
        return None
    value = obj[key]
    if kind == "str" and not is_nonempty_str(value):
        report.error("E_FIELD_TYPE", path + "." + key, "必须是非空字符串")
        return None
    if kind == "int" and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
        report.error("E_FIELD_TYPE", path + "." + key, "必须是正整数")
        return None
    if kind == "list" and not isinstance(value, list):
        report.error("E_FIELD_TYPE", path + "." + key, "必须是数组")
        return None
    if kind == "dict" and not isinstance(value, dict):
        report.error("E_FIELD_TYPE", path + "." + key, "必须是对象")
        return None
    return value


def _check_str_list(report, value, path, allow_empty=True):
    if not isinstance(value, list):
        report.error("E_FIELD_TYPE", path, "必须是数组")
        return False
    if not allow_empty and not value:
        report.error("E_EMPTY_LIST", path, "不能为空")
        return False
    for i, item in enumerate(value):
        if not is_nonempty_str(item):
            report.error("E_FIELD_TYPE", path + "[%d]" % i, "必须是非空字符串")
    return True


def validate(bundle, manuscript, min_scenes=2):
    report = Report()
    manuscript = manuscript or ""
    m_norm = norm(manuscript)

    if not isinstance(bundle, dict):
        report.error("E_BUNDLE_TYPE", "$", "bundle 顶层必须是对象")
        return report

    chapter = _require(report, bundle, "chapter", "int", "$")
    _require(report, bundle, "title", "str", "$")
    _require(report, bundle, "pov", "str", "$")
    if "status" in bundle and bundle.get("status") not in STATUSES:
        report.error("E_STATUS", "$.status", "status 只能是 %s" % "/".join(sorted(STATUSES)))
    target = _require(report, bundle, "word_target", "int", "$")
    tolerance = bundle.get("tolerance", 0.1)
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool) or not (0 <= tolerance <= 0.5):
        report.error("E_TOLERANCE", "$.tolerance", "必须是 0–0.5 之间的数字")
        tolerance = 0.1
    count_mode = bundle.get("count_mode", "cjk")
    if count_mode not in COUNT_MODES:
        report.error("E_COUNT_MODE", "$.count_mode", "只能是 cjk 或 chars")
        count_mode = "cjk"

    # ---------- plan ----------
    plan = bundle.get("plan")
    if not isinstance(plan, dict):
        report.error("E_FIELD_TYPE", "$.plan", "必须是对象")
        plan = {}
    goal = _require(report, plan, "goal", "str", "$.plan")
    entry = _require(report, plan, "entry_state", "str", "$.plan")
    exit_state = _require(report, plan, "exit_state", "str", "$.plan")
    if entry and exit_state and norm(entry) == norm(exit_state):
        report.error("E_NO_CHANGE", "$.plan", "entry_state 与 exit_state 不能相同；本章必须有一项不可逆变化")

    info_gap = plan.get("info_gap")
    if not isinstance(info_gap, dict):
        report.error("E_FIELD_TYPE", "$.plan.info_gap", "必须是对象（pov/others/reader）")
    else:
        for key in ("pov", "others", "reader"):
            if key not in info_gap or not _check_str_list(report, info_gap.get(key), "$.plan.info_gap." + key, allow_empty=False):
                if key not in info_gap:
                    report.error("E_FIELD_MISSING", "$.plan.info_gap." + key, "缺少信息差字段")

    threads = plan.get("threads")
    if not isinstance(threads, dict):
        report.error("E_FIELD_TYPE", "$.plan.threads", "必须是对象（plant/payoff/avoid）")
    else:
        for key in ("plant", "payoff", "avoid"):
            if key not in threads:
                report.error("E_FIELD_MISSING", "$.plan.threads." + key, "缺少伏笔字段")
            else:
                _check_str_list(report, threads.get(key), "$.plan.threads." + key)

    scenes = plan.get("scenes")
    scene_count = 0
    scene_ids = set()
    if not isinstance(scenes, list) or not scenes:
        report.error("E_NO_SCENES", "$.plan.scenes", "至少需要 1 个场景")
        scenes = []
    else:
        scene_count = len(scenes)
        if scene_count < min_scenes:
            report.error("E_TOO_FEW_SCENES", "$.plan.scenes", "场景数 %d 少于下限 %d；短章可显式传 --min-scenes 1" % (scene_count, min_scenes))
        for i, scene in enumerate(scenes):
            path = "$.plan.scenes[%d]" % i
            if not isinstance(scene, dict):
                report.error("E_FIELD_TYPE", path, "场景必须是对象")
                continue
            sid = scene.get("id")
            if not is_nonempty_str(sid):
                report.error("E_FIELD_MISSING", path + ".id", "场景缺少 id")
            elif sid in scene_ids:
                report.error("E_DUP_SCENE_ID", path + ".id", "场景 id 重复：%s" % sid)
            else:
                scene_ids.add(sid)
            s_goal = _require(report, scene, "goal", "str", path)
            _require(report, scene, "obstacle", "str", path)
            turn = _require(report, scene, "turn", "str", path)
            _require(report, scene, "exit_state", "str", path)
            if s_goal and turn and norm(s_goal) == norm(turn):
                report.error("E_SCENE_NO_TURN", path + ".turn", "turn 不能是 goal 的同义复述")
            anchors = scene.get("anchors", [])
            if _check_str_list(report, anchors, path + ".anchors"):
                for j, anchor in enumerate(anchors):
                    if is_nonempty_str(anchor) and norm(anchor) not in m_norm:
                        report.error("E_ANCHOR_MISSING", path + ".anchors[%d]" % j,
                                      "锚点未在正文中原样出现：%s" % anchor)

    hook = _require(report, plan, "hook", "str", "$.plan")
    hook_quote = _require(report, plan, "hook_quote", "str", "$.plan")
    if hook_quote:
        hq = norm(hook_quote)
        pos = m_norm.rfind(hq)
        if pos < 0:
            report.error("E_HOOK_QUOTE_NOT_FOUND", "$.plan.hook_quote", "章末钩子引文未在正文中逐字找到")
        elif len(m_norm) and pos < int(len(m_norm) * 0.8):
            report.warn("W_HOOK_EARLY", "$.plan.hook_quote", "钩子引文出现在正文前 80%，可能不是章末落点")

    if "forbidden" not in plan:
        report.error("E_FIELD_MISSING", "$.plan.forbidden", "缺少禁止提前事件列表（可为空数组）")
    else:
        _check_str_list(report, plan.get("forbidden"), "$.plan.forbidden")

    if "risks" not in plan:
        report.error("E_FIELD_MISSING", "$.plan.risks", "缺少风险与预案列表（可为空数组）")
    else:
        _check_str_list(report, plan.get("risks"), "$.plan.risks")

    # ---------- beats ----------
    beats = bundle.get("beats")
    if not isinstance(beats, dict):
        report.error("E_FIELD_TYPE", "$.beats", "必须是对象")
        beats = {}
    for key in ("timeline", "location", "end_state"):
        _require(report, beats, key, "str", "$.beats")

    cast = beats.get("cast")
    if not isinstance(cast, list) or not cast:
        report.error("E_BEATS_NO_CAST", "$.beats.cast", "至少需要一个在场人物")
    else:
        for i, person in enumerate(cast):
            path = "$.beats.cast[%d]" % i
            if not isinstance(person, dict):
                report.error("E_FIELD_TYPE", path, "人物必须是对象")
                continue
            _require(report, person, "name", "str", path)
            knows = person.get("knows")
            if not isinstance(knows, list):
                report.error("E_FIELD_TYPE", path + ".knows", "必须是数组（可为空）")
            else:
                _check_str_list(report, knows, path + ".knows")

    items = beats.get("items", [])
    if not isinstance(items, list):
        report.error("E_FIELD_TYPE", "$.beats.items", "必须是数组")
    else:
        for i, item in enumerate(items):
            path = "$.beats.items[%d]" % i
            if not isinstance(item, dict):
                report.error("E_FIELD_TYPE", path, "物件必须是对象")
                continue
            _require(report, item, "name", "str", path)
            _require(report, item, "state", "str", path)

    constraints = beats.get("constraints", [])
    _check_str_list(report, constraints, "$.beats.constraints")
    chain = beats.get("causal_chain", [])
    if not isinstance(chain, list) or not chain:
        report.error("E_BEATS_NO_CHAIN", "$.beats.causal_chain", "至少写一条因果链（因为 → 所以）")
    else:
        _check_str_list(report, chain, "$.beats.causal_chain")

    # ---------- manuscript ----------
    length = count_cjk(manuscript) if count_mode == "cjk" else count_chars(manuscript)
    report.stats["length"] = length
    report.stats["word_target"] = target
    report.stats["tolerance"] = tolerance
    if length < 100:
        report.error("E_MANUSCRIPT_SHORT", "$.manuscript", "正文只有 %d 字，低于最低可交付长度 100" % length)

    if MD_HEADING_RE.search(manuscript):
        report.error("E_MARKDOWN", "$.manuscript", "正文包含 Markdown 标题（#）；章名不要写进正文")
    if MD_FENCE_RE.search(manuscript):
        report.error("E_MARKDOWN", "$.manuscript", "正文包含代码块围栏")
    if MD_LIST_RE.search(manuscript):
        report.warn("W_MARKDOWN_LIST", "$.manuscript", "正文包含列表标记；小说正文通常不用列表")
    if MD_RULE_RE.search(manuscript):
        report.warn("W_MARKDOWN_RULE", "$.manuscript", "正文包含分隔线；建议用空行与时间/地点锚点过渡")
    if MD_BOLD_RE.search(manuscript):
        report.warn("W_MARKDOWN_BOLD", "$.manuscript", "正文包含 Markdown 粗体标记")
    if TITLE_RE.search(manuscript.splitlines()[0] if manuscript.splitlines() else ""):
        report.warn("W_TITLE_IN_BODY", "$.manuscript", "正文第一行像章名标题；章名应放在 bundle.title")
    if TRAILER_RE.search(manuscript):
        report.warn("W_TRAILER", "$.manuscript", "正文包含“本章完/未完待续”等非正文标记")

    paragraphs = [p for p in re.split(r"\n\s*\n", manuscript) if p.strip()]
    seen = {}
    for i, para in enumerate(paragraphs):
        key = norm(para)
        if len(key) >= 20:
            if key in seen:
                report.error("E_DUP_PARAGRAPH", "$.manuscript", "第 %d 段与第 %d 段完全重复" % (i + 1, seen[key] + 1))
            else:
                seen[key] = i
    if len(paragraphs) >= 6:
        thin = sum(1 for p in paragraphs if len(SENTENCE_RE.findall(p)) <= 1 and len(norm(p)) < 40)
        if thin / float(len(paragraphs)) > 0.4:
            report.warn("W_ONE_SENTENCE_LINES", "$.manuscript", "超过 40% 的段落只有一句；检查是否写成了“一句一行”")

    if target and length:
        low = target * (1 - tolerance)
        high = target * (1 + tolerance)
        if not (low <= length <= high):
            report.error("E_WORD_COUNT", "$.manuscript",
                          "正文 %d 字，目标 %d ± %d%%（允许 %d–%d）" %
                          (length, target, int(round(tolerance * 100)), int(low), int(high)))

    # ---------- review ----------
    review = bundle.get("review")
    if not isinstance(review, dict):
        report.error("E_FIELD_TYPE", "$.review", "必须是对象")
        review = {}
    verdict = review.get("verdict")
    if verdict not in VERDICTS:
        report.error("E_VERDICT", "$.review.verdict", "只能是 pass / needs_revision / re_plan")

    issues = review.get("issues", [])
    if not isinstance(issues, list):
        report.error("E_FIELD_TYPE", "$.review.issues", "必须是数组")
        issues = []
    if len(issues) > 7:
        report.error("E_TOO_MANY_ISSUES", "$.review.issues", "问题超过 7 条；先收敛，不要逐句挑刺")

    issue_ids = set()
    must_fix = 0
    for i, issue in enumerate(issues):
        path = "$.review.issues[%d]" % i
        if not isinstance(issue, dict):
            report.error("E_FIELD_TYPE", path, "问题必须是对象")
            continue
        iid = issue.get("id")
        if not is_nonempty_str(iid):
            report.error("E_FIELD_MISSING", path + ".id", "问题缺少 id")
        elif iid in issue_ids:
            report.error("E_DUP_ISSUE_ID", path + ".id", "问题 id 重复：%s" % iid)
        else:
            issue_ids.add(iid)
        if issue.get("type") not in ISSUE_TYPES:
            report.error("E_ISSUE_TYPE", path + ".type", "type 必须是 %s" % "/".join(sorted(ISSUE_TYPES)))
        severity = issue.get("severity")
        if severity not in SEVERITIES:
            report.error("E_SEVERITY", path + ".severity", "severity 必须是 %s" % "/".join(sorted(SEVERITIES)))
        elif severity == "must_fix":
            must_fix += 1
        _require(report, issue, "problem", "str", path)
        _require(report, issue, "fix", "str", path)
        quote = issue.get("quote")
        if not is_nonempty_str(quote):
            report.error("E_FIELD_MISSING", path + ".quote", "必须引用正文原句")
            continue
        qn = norm(quote)
        if count_cjk(qn) < 6:
            report.error("E_QUOTE_TOO_SHORT", path + ".quote", "引文只有 %d 个汉字，无法定位（至少 6 个）" % count_cjk(qn))
        elif len(qn) > 120:
            report.warn("W_QUOTE_TOO_LONG", path + ".quote", "引文超过 120 字，建议缩到 8–80 字")
        if qn not in m_norm:
            report.error("E_QUOTE_NOT_FOUND", path + ".quote", "引文未在正文中逐字找到：%s" % quote[:40])
        location = issue.get("location")
        if location is not None and not is_nonempty_str(location):
            report.error("E_FIELD_TYPE", path + ".location", "location 必须是非空字符串")

    if verdict == "pass" and must_fix:
        report.error("E_VERDICT_MISMATCH", "$.review", "verdict=pass 但存在 %d 条 must_fix" % must_fix)
    if verdict == "needs_revision" and must_fix == 0:
        report.warn("W_REVISION_WITHOUT_MUST_FIX", "$.review", "verdict=needs_revision 但没有 must_fix")
    if verdict in ("pass", "needs_revision") and must_fix > 3:
        report.error("E_VERDICT_MISMATCH", "$.review", "must_fix 超过 3 条，应判 re_plan")

    strengths = review.get("strengths", [])
    if not isinstance(strengths, list):
        report.error("E_FIELD_TYPE", "$.review.strengths", "必须是数组")
        strengths = []
    if len(strengths) > 3:
        report.warn("W_TOO_MANY_STRENGTHS", "$.review.strengths", "优点最多 3 条")
    for i, item in enumerate(strengths):
        path = "$.review.strengths[%d]" % i
        if not isinstance(item, dict):
            report.error("E_FIELD_TYPE", path, "优点必须是对象")
            continue
        quote = item.get("quote")
        _require(report, item, "why", "str", path)
        if not is_nonempty_str(quote):
            report.error("E_FIELD_MISSING", path + ".quote", "优点也必须引用原文")
        elif norm(quote) not in m_norm:
            report.error("E_QUOTE_NOT_FOUND", path + ".quote", "优点引文未在正文中逐字找到：%s" % quote[:40])

    if "not_checked" not in review:
        report.error("E_FIELD_MISSING", "$.review.not_checked", "必须声明未检查项（可为空数组）")
    else:
        _check_str_list(report, review.get("not_checked"), "$.review.not_checked")

    report.stats["scenes"] = scene_count
    report.stats["issues"] = len(issues)
    report.stats["must_fix"] = must_fix

    # ---------- revisions ----------
    revisions = bundle.get("revisions", [])
    if not isinstance(revisions, list):
        report.error("E_FIELD_TYPE", "$.revisions", "必须是数组")
    else:
        for i, rev in enumerate(revisions):
            path = "$.revisions[%d]" % i
            if not isinstance(rev, dict):
                report.error("E_FIELD_TYPE", path, "修复记录必须是对象")
                continue
            if not isinstance(rev.get("round"), int) or isinstance(rev.get("round"), bool) or rev.get("round") < 1:
                report.error("E_FIELD_TYPE", path + ".round", "round 必须是正整数")
            if rev.get("mode") not in MODES:
                report.error("E_REVISION_MODE", path + ".mode", "mode 必须是 patch / scene_rewrite / re_plan")
            _require(report, rev, "summary", "str", path)
            ids = rev.get("issue_ids", [])
            if not isinstance(ids, list):
                report.error("E_FIELD_TYPE", path + ".issue_ids", "必须是数组")
            else:
                _check_str_list(report, ids, path + ".issue_ids")

    # ---------- memory ----------
    memory = bundle.get("memory_delta")
    if not isinstance(memory, dict):
        report.error("E_FIELD_TYPE", "$.memory_delta", "必须是对象")
        memory = {}
    _require(report, memory, "timeline", "str", "$.memory_delta")
    _require(report, memory, "next_entry", "str", "$.memory_delta")

    list_fields = ("facts_added", "facts_changed", "threads_opened", "threads_closed", "character_states")
    total_memory = 0
    for key in list_fields:
        value = memory.get(key, [])
        if not isinstance(value, list):
            report.error("E_FIELD_TYPE", "$.memory_delta." + key, "必须是数组")
            continue
        total_memory += len(value)
    if total_memory == 0:
        report.error("E_EMPTY_MEMORY", "$.memory_delta", "记忆增量为空；本章没有任何变化，或没有落账")

    for i, fact in enumerate(memory.get("facts_added", []) or []):
        path = "$.memory_delta.facts_added[%d]" % i
        if not isinstance(fact, dict):
            report.error("E_FIELD_TYPE", path, "事实必须是对象")
            continue
        for key in ("entity", "fact", "source"):
            _require(report, fact, key, "str", path)

    for i, fact in enumerate(memory.get("facts_changed", []) or []):
        path = "$.memory_delta.facts_changed[%d]" % i
        if not isinstance(fact, dict):
            report.error("E_FIELD_TYPE", path, "事实变更必须是对象")
            continue
        for key in ("entity", "from", "to", "cause", "source"):
            _require(report, fact, key, "str", path)

    for i, thread in enumerate(memory.get("threads_opened", []) or []):
        path = "$.memory_delta.threads_opened[%d]" % i
        if not isinstance(thread, dict):
            report.error("E_FIELD_TYPE", path, "伏笔必须是对象")
            continue
        for key in ("id", "text", "due"):
            _require(report, thread, key, "str", path)

    for i, thread in enumerate(memory.get("threads_closed", []) or []):
        path = "$.memory_delta.threads_closed[%d]" % i
        if not isinstance(thread, dict):
            report.error("E_FIELD_TYPE", path, "伏笔回收必须是对象")
            continue
        for key in ("id", "text", "source"):
            _require(report, thread, key, "str", path)

    for i, state in enumerate(memory.get("character_states", []) or []):
        path = "$.memory_delta.character_states[%d]" % i
        if not isinstance(state, dict):
            report.error("E_FIELD_TYPE", path, "人物状态必须是对象")
            continue
        for key in ("name", "state"):
            _require(report, state, key, "str", path)

    report.stats["memory_items"] = total_memory
    report.stats["chapter"] = chapter
    report.stats["title"] = bundle.get("title")
    report.stats["count_mode"] = count_mode
    return report


def load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def print_human(report, bundle_path, manuscript_path):
    stats = report.stats
    print("novel-writing check")
    print("bundle: %s" % bundle_path)
    print("manuscript: %s" % manuscript_path)
    if stats:
        title = stats.get("title") or ""
        print("chapter %s%s" % (stats.get("chapter", "?"), (" 《%s》" % title) if title else ""))
        if "length" in stats:
            print("length: %s %s (target %s ± %s%%)" % (
                stats.get("length"), "CJK" if stats.get("count_mode") == "cjk" else "chars",
                stats.get("word_target"), int(round((stats.get("tolerance") or 0) * 100))))
        print("scenes: %s | issues: %s (must_fix %s) | memory: %s" % (
            stats.get("scenes"), stats.get("issues"), stats.get("must_fix"), stats.get("memory_items")))
    for item in report.warnings:
        print("WARN  [%s] %s: %s" % (item["code"], item["path"], item["message"]))
    for item in report.errors:
        print("ERROR [%s] %s: %s" % (item["code"], item["path"], item["message"]))
    if report.ok:
        print("OK 契约通过（未检查文采、动机、节奏与伏笔质量）")
    else:
        print("FAIL 有 %d 个错误" % len(report.errors))


def selftest():
    manuscript = (
        "雨停在凌晨四点。林晚把钥匙插进锁孔，门内没有开灯，只有冰箱压缩机在响。\n\n"
        "她数到第三声，才听见卧室里有人翻身。母亲的声音隔着门传来：“你回来得比说好的早。”\n\n"
        "“车晚点了。”林晚把行李放在玄关，没有换鞋。她看见鞋柜上多了一只男人的手表，表盘裂了一道缝。\n\n"
        "母亲没有接话。过了很久，她说：“先睡吧，明天再说。”\n\n"
        "林晚盯着那道裂缝。她没有问，只把行李箱又提了起来。"
    )
    base = {
        "chapter": 12,
        "title": "裂表",
        "pov": "林晚",
        "word_target": count_cjk(manuscript),
        "tolerance": 0.1,
        "count_mode": "cjk",
        "plan": {
            "goal": "林晚想在不惊动母亲的情况下确认屋里有没有第三个人，但母亲隔着门挡她。",
            "entry_state": "林晚以为家里只有母亲一人。",
            "exit_state": "林晚确认有第三人在场，但选择不追问。",
            "info_gap": {
                "pov": ["鞋柜上有男表", "卧室有人翻身"],
                "others": ["屋里有男人", "林晚提前回来"],
                "reader": ["表盘有裂缝，但不知道主人是谁"],
            },
            "threads": {"plant": ["裂表的来历"], "payoff": [], "avoid": ["周叔的身份"]},
            "scenes": [
                {
                    "id": "S1", "goal": "进门确认屋内是否有人。",
                    "obstacle": "母亲隔着卧室门答话，不开门。",
                    "turn": "玄关鞋柜上出现一只陌生的裂表。",
                    "exit_state": "林晚确认有第三人在场。",
                    "anchors": ["鞋柜", "表盘裂了一道缝"], "words": 80,
                },
                {
                    "id": "S2", "goal": "让母亲解释男表。",
                    "obstacle": "母亲回避，只催她睡。",
                    "turn": "林晚看见裂缝，决定不追问。",
                    "exit_state": "林晚提着行李离开玄关。",
                    "anchors": ["先睡吧"], "words": 70,
                },
            ],
            "hook": "林晚提着行李离开玄关，问题留到第二天早饭。",
            "hook_quote": "她没有问，只把行李箱又提了起来。",
            "forbidden": ["周叔正面出场"],
            "risks": ["母亲解释太多 → 改成回避 + 动作"],
        },
        "beats": {
            "timeline": "凌晨四点，雨停后；接上一章同一夜",
            "location": "母亲家玄关与卧室门外",
            "cast": [
                {"name": "林晚", "knows": ["车晚点", "鞋柜上有男表", "表盘有裂缝"]},
                {"name": "母亲", "knows": ["屋里有男人", "林晚提前回来"]},
            ],
            "items": [{"name": "裂表", "state": "在鞋柜上，未被移动"}],
            "constraints": ["林晚没有换鞋", "卧室门始终关着"],
            "causal_chain": ["车晚点 → 林晚提前到家", "提前到家 → 撞见男表", "男表 → 确认第三人在场"],
            "end_state": "林晚确认第三人在场，提着行李离开玄关",
        },
        "review": {
            "verdict": "pass",
            "issues": [
                {
                    "id": "S1", "type": "craft", "severity": "suggestion",
                    "location": "第2段", "quote": "她数到第三声",
                    "problem": "“数到第三声”略像设计过的紧张动作。",
                    "fix": "可换成她听见门后有人翻身，直接进入信息。",
                }
            ],
            "strengths": [
                {"quote": "她没有问，只把行李箱又提了起来。", "why": "用动作代替追问，保住人物克制。"}
            ],
            "not_checked": ["未通读全文，只做了契约自测。"],
        },
        "revisions": [],
        "memory_delta": {
            "facts_added": [
                {"entity": "林晚", "fact": "发现鞋柜上有一只表盘开裂的男表",
                 "source": "鞋柜上多了一只男人的手表，表盘裂了一道缝"}
            ],
            "facts_changed": [],
            "threads_opened": [{"id": "T-07", "text": "裂表的主人是谁", "due": "第14章前"}],
            "threads_closed": [],
            "character_states": [{"name": "林晚", "state": "确认第三人在场，选择暂不追问"}],
            "timeline": "第12章凌晨四点，雨停后",
            "next_entry": "第二天早饭，林晚把裂表放在母亲面前",
        },
    }

    cases = []

    def case(name, mutate, expected_code, expect_ok=False, min_scenes=2):
        bundle = copy.deepcopy(base)
        text = manuscript
        result = mutate(bundle)
        if isinstance(result, str):
            text = result
        report = validate(bundle, text, min_scenes=min_scenes)
        codes = [e["code"] for e in report.errors] + [w["code"] for w in report.warnings]
        if expect_ok:
            assert report.ok, "%s: expected ok, got %s" % (name, codes)
        else:
            assert expected_code in codes, "%s: expected %s, got %s" % (name, expected_code, codes)
        cases.append(name)

    case("valid", lambda b: None, None, expect_ok=True)

    def mutate_quote(b):
        b["review"]["issues"][0]["quote"] = "她弯腰换鞋时，膝盖没有疼。"
    case("quote_not_found", mutate_quote, "E_QUOTE_NOT_FOUND")

    def mutate_short_quote(b):
        b["review"]["issues"][0]["quote"] = "“车晚点了。”"
    case("quote_too_short", mutate_short_quote, "E_QUOTE_TOO_SHORT")

    def mutate_words(b):
        b["word_target"] = count_cjk(manuscript) * 2
        b["tolerance"] = 0.01
    case("word_count", mutate_words, "E_WORD_COUNT")

    def mutate_turn(b):
        b["plan"]["scenes"][0]["turn"] = b["plan"]["scenes"][0]["goal"]
    case("scene_no_turn", mutate_turn, "E_SCENE_NO_TURN")

    def mutate_verdict(b):
        b["review"]["issues"][0]["severity"] = "must_fix"
    case("pass_with_must_fix", mutate_verdict, "E_VERDICT_MISMATCH")

    def mutate_memory(b):
        for key in ("facts_added", "facts_changed", "threads_opened", "threads_closed", "character_states"):
            b["memory_delta"][key] = []
    case("empty_memory", mutate_memory, "E_EMPTY_MEMORY")

    case("markdown_heading", lambda b: "# 第12章\n\n" + manuscript, "E_MARKDOWN")

    def mutate_hook(b):
        b["plan"]["hook_quote"] = "雨停在凌晨四点。"
    case("hook_early", mutate_hook, "W_HOOK_EARLY", expect_ok=True)

    def mutate_anchor(b):
        b["plan"]["scenes"][0]["anchors"].append("不存在的锚点")
    case("anchor_missing", mutate_anchor, "E_ANCHOR_MISSING")

    def mutate_dup(b):
        return manuscript + "\n\n" + manuscript.split("\n\n")[0]
    case("duplicate_paragraph", mutate_dup, "E_DUP_PARAGRAPH")

    def mutate_change(b):
        b["plan"]["exit_state"] = b["plan"]["entry_state"]
    case("no_change", mutate_change, "E_NO_CHANGE")

    def mutate_not_checked(b):
        del b["review"]["not_checked"]
    case("missing_not_checked", mutate_not_checked, "E_FIELD_MISSING")

    def mutate_scene_count(b):
        b["plan"]["scenes"] = b["plan"]["scenes"][:1]
    case("too_few_scenes", mutate_scene_count, "E_TOO_FEW_SCENES")

    def mutate_status(b):
        b["status"] = "done"
    case("bad_status", mutate_status, "E_STATUS")

    def mutate_threads_closed(b):
        b["memory_delta"]["threads_closed"] = [{"id": "T-01", "text": "旧伏笔"}]
    case("threads_closed_missing_source", mutate_threads_closed, "E_FIELD_MISSING")

    print("selftest ok: %d cases" % len(cases))
    for name in cases:
        print("  - %s" % name)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="novel-writing 交付契约校验器")
    parser.add_argument("bundle", nargs="?", help="bundle.json 路径")
    parser.add_argument("--manuscript", help="正文 .md 路径")
    parser.add_argument("--min-scenes", type=int, default=2, help="场景数下限，短章可设 1（默认 2）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--selftest", action="store_true", help="运行内置用例")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()

    if not args.bundle or not args.manuscript:
        parser.error("需要 bundle 路径与 --manuscript 路径")

    try:
        bundle = load_json(args.bundle)
    except (OSError, ValueError) as exc:
        print("ERROR 读取 bundle 失败：%s" % exc, file=sys.stderr)
        return 2
    try:
        manuscript = load_text(args.manuscript)
    except OSError as exc:
        print("ERROR 读取正文失败：%s" % exc, file=sys.stderr)
        return 2

    report = validate(bundle, manuscript, min_scenes=args.min_scenes)
    if args.json:
        payload = {
            "ok": report.ok,
            "errors": report.errors,
            "warnings": report.warnings,
            "stats": report.stats,
            "bundle": args.bundle,
            "manuscript": args.manuscript,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_human(report, args.bundle, args.manuscript)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
