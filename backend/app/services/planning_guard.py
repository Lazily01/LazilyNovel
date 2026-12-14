"""从作者原句解析实体断言；只对绑定实体的明确相反陈述报错。

支持明确的互异、固定位置及不可变状态句式。无法解析的硬规则返回待核提示，
不使用故事专属实体、地点、简称或事件词典推断身份。
"""
from __future__ import annotations

import re
from collections.abc import Iterator


_SUBJECT = r"[^\n，。；：！？!?]+?"
_DISTINCT = re.compile(rf"(?P<subject>{_SUBJECT})(?:绝非|绝不是|并非|不是|不可能是|永远不是)(?:同一|相同)")
_LOCATION = re.compile(rf"(?P<entity>{_SUBJECT})(?:始终|一直|仍然|必须|固定)(?:存放在|封存于|位于|留于|在)(?P<origin>[^，。；]+)")
_STATE = re.compile(rf"(?P<entity>{_SUBJECT})(?:永远|永久|始终|一直)(?P<kind>停在|停于|保持|处于)(?P<value>[^，。；]+)")
_NEVER = re.compile(rf"(?P<entity>{_SUBJECT})(?:永远不|永不|绝不)(?P<action>[^，。；]+)")
_NONASSERTED = re.compile(r"(?:误以为|误认|以为|猜测|梦见|梦里|假如|如果|谣言|传闻|假称|否认|质疑|希望|渴望|打算|想要|试图|并非|不是|绝非|不曾|没有|未曾|尚未)[^，。；]{0,12}$")


def extract_author_hard_rules(prompt: str) -> list[str]:
    rules = []
    for fragment in re.findall(r"[^\n。！？!?]+[。！？!?]?", prompt or ""):
        sentence = fragment.strip()
        if sentence and any(rx.search(sentence) for rx in (_DISTINCT, _LOCATION, _STATE, _NEVER)):
            if sentence not in rules:
                rules.append(sentence)
    return rules


_CHAPTER_GATE_RE = re.compile(
    r"第([零一二三四五六七八九十百千万\d]+)章(?:起|后|以后|之后|结束后|开始|末|中)"
)
_ZH_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ZH_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _parse_chapter_token(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    total = 0
    num = 0
    for ch in token:
        if ch in _ZH_DIGITS:
            num = _ZH_DIGITS[ch]
        elif ch in _ZH_UNITS:
            unit = _ZH_UNITS[ch]
            if unit == 10000:
                total = (total + num) * unit
                num = 0
            else:
                total += (num or 1) * unit
                num = 0
        else:
            return None
    val = total + num
    return val if val > 0 else None


def filter_rule_by_chapter(rule: str, chapter_number: int | None) -> str:
    """过滤带「第N章后/起」门控的未来子句，避免第1章提前剧透第4章才发生的爆破/毁坏状态。"""
    text = (rule or "").strip()
    if not text or chapter_number is None or chapter_number < 1:
        return text
    if not _CHAPTER_GATE_RE.search(text):
        return text

    kept_sentences: list[str] = []
    for sent_part in re.split(r"(?<=[。！？!?；;])", text):
        sent = sent_part.strip()
        if not sent:
            continue
        clauses = re.split(r"([，,])", sent)
        active_parts: list[str] = []
        current_gate: int | None = None
        for piece in clauses:
            if piece in ("，", ","):
                if active_parts and active_parts[-1] not in ("，", ","):
                    active_parts.append(piece)
                continue
            m = _CHAPTER_GATE_RE.search(piece)
            if m:
                parsed = _parse_chapter_token(m.group(1))
                if parsed is not None:
                    current_gate = parsed
            if current_gate is not None and current_gate > chapter_number:
                continue
            active_parts.append(piece)
        cleaned = "".join(active_parts).strip(" ，,；;")
        if cleaned:
            if sent[-1] in "。！？!?；;" and cleaned[-1] not in "。！？!?；;":
                cleaned += sent[-1]
            kept_sentences.append(cleaned)
    return "".join(kept_sentences).strip()


def _asserted(text: str, match: re.Match) -> bool:
    before = text[max(0, match.start() - 24):match.start()].strip(' ：:，,\t\n“')
    after = text[match.end():match.end() + 16].lstrip(' ：:，,\t\n”')
    return not (_NONASSERTED.search(before) or re.match(r"(?:是|为)?(?:谣言|误导|假的|骗局|错觉|假象|误会|不成立|被证伪)", after))


def _subject_pattern(subject: str) -> str | None:
    subject = subject.strip()
    pair = re.fullmatch(r"([^与和跟]+)(?:与|和|跟)([^与和跟]+)", subject)
    if pair:
        a, b = (re.escape(x.strip()) for x in pair.groups())
        return rf"(?:{a}(?:与|和|跟){b}|{b}(?:与|和|跟){a})"
    group = re.fullmatch(r"[两二](?:个|件|张|本|条|支|把|位|部|份|枚|颗|座)?(.+)", subject)
    if group:
        return rf"[两二](?:个|件|张|本|条|支|把|位|部|份|枚|颗|座)?{re.escape(group[1])}"
    return None


def _plan_fields(bible: dict, outline: list[dict], premise: str) -> Iterator[tuple[str, str]]:
    if premise:
        yield "premise", premise
    for name in ("core_conflict",):
        value = bible.get(name)
        if isinstance(value, str) and value:
            yield f"bible.{name}", value
    for i, rule in enumerate(bible.get("world_rules") or []):
        if isinstance(rule, str) and rule:
            yield f"bible.world_rules[{i}]", rule
    mainline = bible.get("mainline") or {}
    if isinstance(mainline, dict):
        for name in ("opening", "midpoint", "ending"):
            value = mainline.get(name)
            if isinstance(value, str) and value:
                yield f"bible.mainline.{name}", value
    for i, item in enumerate(bible.get("foreshadowing_plan") or []):
        if not isinstance(item, dict):
            continue
        for name in ("seed", "payoff"):
            value = item.get(name)
            if isinstance(value, str) and value:
                yield f"bible.foreshadowing_plan[{i}].{name}", value
    for vi, volume in enumerate(outline):
        if not isinstance(volume, dict):
            continue
        for name in ("goal", "climax"):
            value = volume.get(name)
            if isinstance(value, str) and value:
                yield f"outline[{vi}].{name}", value
        for ci, chapter in enumerate(volume.get("chapters") or []):
            if isinstance(chapter, dict):
                summary = chapter.get("summary")
                if isinstance(summary, str) and summary:
                    yield f"outline[{vi}].chapters[{ci}].summary", summary



def validate_plan_consistency(
    *, bible: dict, outline: list[dict], premise: str = "", author_prompt: str = "",
) -> list[dict[str, str]]:
    rules = list(dict.fromkeys(extract_author_hard_rules(author_prompt) + [
        rule for rule in (bible.get("world_rules") or []) if isinstance(rule, str)
    ]))
    fields = list(_plan_fields(bible, outline, premise))
    findings: list[dict[str, str]] = []

    def report(code: str, path: str, text: str, rule: str, severity: str = "error") -> None:
        finding = {"severity": severity, "code": code, "path": path, "rule": rule,
                   "evidence": text[:200], "message": {
                       "distinct_entities_merged": "规划将作者明确区分的实体断言为同一实体。",
                       "entity_fusion_ambiguous": "规划提到实体拼合，是否改变身份仍需核对。",
                       "entity_without_prerequisite": "实体出现在约束目标位置，但此前没有原位置取出该实体的明确动作。",
                       "immutable_state_changed": "规划改变了作者规定的不可变状态。",
                       "hard_rule_unparsed": "此规则无法完整解析，请人工核对；未视为自动通过。",
                   }[code]}
        if finding not in findings:
            findings.append(finding)

    for rule in rules:
        parsed = False
        for match in _DISTINCT.finditer(rule):
            subject = _subject_pattern(match["subject"])
            if not subject:
                continue
            parsed = True
            same = re.compile(rf"{subject}(?:原来|原本|本来|其实|竟然|原)?(?:就)?(?:是|为|乃)(?:同一|一[个件张本条支把位部份枚颗座]|相同)")
            fusion = re.compile(rf"{subject}(?:拼合|合并|合二为一)")
            for path, text in fields:
                claims = [m for m in same.finditer(text) if _asserted(text, m)]
                if claims:
                    report("distinct_entities_merged", path, text, rule)
                elif any(_asserted(text, m) for m in fusion.finditer(text)) and not re.search(r"仍是不同|并不是同一|未合并", text):
                    report("entity_fusion_ambiguous", path, text, rule, "warning")

        for match in _LOCATION.finditer(rule):
            target = re.search(r"(?:若要在|若在|要在)([^，。；]+?)(?:出现|现身)", rule[match.end():])
            if not target or not re.search(r"(?:必须|先).*(?:取出|取回|拿出|带出)", rule):
                continue
            parsed = True
            entity, origin, destination = map(re.escape, (match["entity"].strip(), match["origin"].strip(), target[1].strip()))
            appearance = re.compile(rf"{entity}[^，。；]{{0,12}}?(?:出现在|现身在|位于|到了|躺在|落在){destination}|{destination}[^，。；]{{0,8}}?(?:出现|发现|找到){entity}")
            retrieval = re.compile(rf"(?:从|在){origin}[^，。；]{{0,8}}?(?:取出|取回|拿出|带出){entity}")
            prior_done = False
            for path, text in fields:
                if path.startswith("bible.world_rules["):
                    continue
                chapter = path.startswith("outline[") and ".chapters[" in path
                moves = [m for m in retrieval.finditer(text) if _asserted(text, m)]
                for claim in appearance.finditer(text):
                    if _asserted(text, claim) and not any(m.end() <= claim.start() for m in moves) and not (chapter and prior_done):
                        report("entity_without_prerequisite", path, text, rule)
                if chapter and moves:
                    prior_done = True

        for match in _STATE.finditer(rule):
            parsed = True
            entity, kind, value = match["entity"].strip(), match["kind"], match["value"].strip()
            # 转移谓词是通用语法；实体和固定值完全来自规则。
            change = re.compile(rf"{re.escape(entity)}(?:重新|再次|开始|终于|已经|变得|变成|变为|改为|转为|成为|处于|保持|停在|停于)+([^，。；]+)")
            for path, text in fields:
                if text == rule:
                    continue
                for claim in change.finditer(text):
                    if not _asserted(text, claim):
                        continue
                    state = claim[1].strip()
                    stopped = kind in ("停在", "停于")
                    moving = re.match(r"(?:开始)?(?:走动|运转|移动|转动|运行)", state)
                    explicit_value = any(x in claim.group() for x in ("变成", "变为", "改为", "转为", "成为", "处于", "保持", "停在", "停于"))
                    if (stopped and moving) or (explicit_value and state != value and not state.startswith(value)):
                        report("immutable_state_changed", path, text, rule)

        for match in _NEVER.finditer(rule):
            parsed = True
            entity, action = map(re.escape, (match["entity"].strip(), match["action"].strip().rstrip("。")))
            claim_re = re.compile(rf"{entity}(?:终于|已经|再次|重新|开始|被)?{action}")
            for path, text in fields:
                if any(_asserted(text, m) for m in claim_re.finditer(text)):
                    report("immutable_state_changed", path, text, rule)
        if not parsed and extract_author_hard_rules(rule):
            report("hard_rule_unparsed", "author_rules", "", rule, "warning")
    return findings
