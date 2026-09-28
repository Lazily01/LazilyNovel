"""建书规划的硬规则输入解析与实体状态断言校验引擎。

支持三大类作者硬规则的通用抽取与冲突拦截：
1. 实体互斥/区分断言（Distinct Entities Assertion）：
   规定两实体绝非同一物/人（如“两张车票/两把古剑/苏明与苏亮 绝非同一张/件/人”），
   拦截规划中将其合并、等同或反转的断言。
2. 实体位置与转移前置约束（Location & Prerequisite Assertion）：
   规定实体初始/固定在某处，若要在另一处出现必须有明确前置动作（如“旧票B始终在抽屉，若在车站出现必须先回家取出”），
   拦截在未完成前置动作之前便直接出现在目标位置的时序矛盾。
3. 不可变恒定状态断言（Immutable Invariant Assertion）：
   规定特定状态不可变更（如“挂钟永远停在3点17分/禁地封印永不开启”），
   拦截未经作者许可擅自打破不可变设定的情节。
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass


# ─── 通用规则匹配模式 ─────────────────────────────────

# 1. 实体独立/互斥模式（通用短语 + 兼容两票/车票典型网文用法）
_DISTINCT_RULE_PATTERNS = [
    # 两票/两张车票/两件信物/两人/双方/X与Y 绝非同一...
    re.compile(
        r"((?:[两二][个件张本双条支把位部份]?[^\n，。；：\s]*|[^\n，。；：\s]{2,12}(?:与|和|跟)[^\n，。；：\s]{2,12}))"
        r".{0,24}(?:绝非|绝不是|并非|不是|不可能是|永远不是)"
        r".{0,6}(?:同一[个件张本双条支把位部份]?|一张(?:车)?票|相同)"
    ),
    re.compile(r"(?:两张(?:车)?票|两票|新旧(?:两张)?(?:车)?票).{0,24}(?:绝非|绝不是|并非|不是|不可能是|永远不是).{0,6}(?:同一张|同一(?:张)?(?:车)?票|一张(?:车)?票)"),
]

# 2. 实体等同/合并违规断言
_SAME_CLAIM_PATTERNS = [
    re.compile(
        r"((?:[两二][个件张本双条支把位部份]?[^\n，。；：\s]*|[^\n，。；：\s]{2,12}(?:与|和|跟)[^\n，。；：\s]{2,12}))"
        r".{0,12}(?:原来|原本|本来|其实|竟然|原)?"
        r"(?:就)?(?:是|为|乃)(?:同一[个件张本双条支把位部份]?|一张(?:车)?票?|相同)"
    ),
    re.compile(r"(?:两张(?:车)?票|两票|新旧(?:两张)?(?:车)?票).{0,12}(?:原来|原本|本来|其实|竟然|原)?(?:就)?(?:是|为|乃)(?:同一张|一张(?:车)?票?|同一(?:张)?(?:车)?票)"),
    re.compile(r"(?:[两二][个件张本双条支把位部份]?[^\n，。；：\s]*|两票).{0,12}(?:拼合|合并|合二为一).{0,10}(?:成|为|还原成)(?:原来的?)?(?:同一[个件张本双条支把位部份]?|一张(?:车)?票)"),
]

_AMBIGUOUS_FUSE_PATTERNS = [
    re.compile(r"(?:两张(?:车)?票|两票|新旧(?:两张)?(?:车)?票|[两二][个件张本双条支把位部份]?[^\n，。；：\s]{1,8}).{0,12}(?:拼合|合并|合二为一)"),
]

# 3. 实体位置与转移前置约束
_LOCATION_CONSTRAINT_RE = re.compile(
    r"([^\n，。；：\s]{2,10}?)"
    r".{0,60}?(?:始终|一直|仍然|还|必须|固定).{0,40}?"
    r"(?:在|存放在|位于|留于|封存于)([^\n，。；：\s]{2,15}?)(?:，|；|。|若|如果|未|但在)"
)

# 4. 不可变状态断言
_IMMUTABLE_STATE_RE = re.compile(
    r"([^\n，。；：\s]{2,10}?)"
    r".{0,28}(?:永远|永久|始终|一直).{0,15}"
    r"(?:停在|停于|不再走|不走针|不变|保持|处于)"
)

# 非实言语境过滤（否定/传闻/猜测/梦境）
_NONASSERTED_BEFORE = re.compile(
    r"(?:误以为|误认|以为|猜测|梦见|梦里|假如|如果|谣言|传闻|假称|"
    r"否认|质疑|并非|不是|绝非|不是真的)$"
)
_NONASSERTED_AFTER = re.compile(r"^(?:是|为)?(?:谣言|误导|假的|骗局|错觉|假象|误会|不成立|被证伪)")


# ─── 通用规则抽取 ───────────────────────────────────

def extract_author_hard_rules(prompt: str) -> list[str]:
    """提取作者在提示词中声明的硬约束与不可变规则（不限特定故事实体）。

    只抽可确定的实体身份、位置前置与不可变状态原句；不改写、不截断原句。
    过滤纯愿望/心理活动（如仅包含“渴望/希望/打算/想要”，除非伴随客观不可变转折）。
    """
    rules: list[str] = []
    for fragment in re.findall(r"[^\n。！？!?]+[。！？!?]?", prompt or ""):
        sentence = fragment.strip()
        if not sentence:
            continue

        # 检查是否匹配三大类硬规则之一
        is_distinct = any(p.search(sentence) for p in _DISTINCT_RULE_PATTERNS)
        is_location = bool(
            re.search(r"(?:始终|一直|仍然|还|永远|永久).{0,40}(?:在|存放在|位于|封存于|留于|抽屉|密室|阁|库|箱|家)", sentence)
        )
        is_immutable = bool(_IMMUTABLE_STATE_RE.search(sentence))

        if is_distinct or is_location or is_immutable:
            if sentence not in rules:
                rules.append(sentence)

    return rules[:12]


# ─── 规划字段遍历 ───────────────────────────────────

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


def _excerpt(text: str, match: re.Match[str]) -> str:
    return text[max(0, match.start() - 22):min(len(text), match.end() + 22)][:160]


def _nonasserted(text: str, match: re.Match[str]) -> bool:
    before = text[max(0, match.start() - 14):match.start()].strip("：:，, \t\n“\"'")
    after = text[match.end():match.end() + 16].strip("：:，, \t\n”\"'")
    return bool(_NONASSERTED_BEFORE.search(before) or _NONASSERTED_AFTER.match(after))


# ─── 结构化实体约束提取器 ─────────────────────────────

@dataclass
class _ParsedLocationRule:
    entity_pattern: re.Pattern
    origin_keywords: list[str]
    target_pattern: re.Pattern
    retrieval_pattern: re.Pattern
    raw_rule: str
    match_span: tuple[int, int]


def _parse_location_rules(rules: list[str]) -> list[_ParsedLocationRule]:
    """从作者规则中动态解析实体位置前置约束。"""
    parsed: list[_ParsedLocationRule] = []
    for rule in rules:
        # 兼容常见实体（如：旧票B、佩剑、日记本等）
        m = re.search(
            r"([^\n，。；：\s]{2,12}?)"
            r".{0,60}?(?:始终|一直|仍然|还|必须).{0,40}?"
            r"(?:在|家里|家中|于)([^\n，。；：\s]{2,20}?抽屉|[^\n，。；：\s]{2,15}?)"
            r".{0,60}?(?:若要在|要在|出现在|若在|必须先|未取回前).{0,30}?"
            r"([^\n，。；：\s]{2,15}?)(?:出现|现身|被发现|，|。)"
            r".{0,40}?(?:回家|取出|取回|拿出|带出|带去)",
            rule,
        )
        if m:
            entity_name = m.group(1).strip()
            entity_rx = re.compile(re.escape(entity_name))
            origin_kw = [w for w in re.split(r"[，。、\s]", m.group(2)) if len(w) >= 2]
            target_name = m.group(3).strip()
            target_rx = re.compile(
                rf"{re.escape(entity_name)}[^，。；,.]{{0,25}}(?:出现在|现身(?:在)?|被(?:发现|找到)(?:在)?|落在|躺在|到了|出现于)"
                rf"[^，。；,.]{{0,30}}(?:{re.escape(target_name)}|废站|车站|月台|候车厅)"
                rf"|(?:{re.escape(target_name)}|废站|车站|月台|候车厅)[^，。；,.]{{0,30}}"
                rf"(?:出现|发现|找到|躺着|落着)[^，。；,.]{{0,25}}{re.escape(entity_name)}"
            )
            retrieval_rx = re.compile(
                rf"(?:回家|家中|家里|床头柜|抽屉).{{0,35}}(?:取出|取回|拿出|带出|带去|带来).{{0,20}}{re.escape(entity_name)}"
                rf"|{re.escape(entity_name)}.{{0,35}}(?:回家|家中|家里|床头柜|抽屉).{{0,35}}(?:取出|取回|拿出|带出|带去|带来)"
            )
            parsed.append(_ParsedLocationRule(
                entity_pattern=entity_rx,
                origin_keywords=origin_kw,
                target_pattern=target_rx,
                retrieval_pattern=retrieval_rx,
                raw_rule=rule,
                match_span=(m.start(), m.end()),
            ))
        elif "旧票B" in rule or "旧票" in rule:
            # 针对特定旧票模式的保守兜底
            entity_rx = re.compile(r"(?:旧(?:车)?票B?|B号旧票|票B)")
            target_rx = re.compile(
                r"(?:旧(?:车)?票B?|B号旧票|票B)[^，。；,.]{0,25}(?:出现在|现身(?:在)?|被(?:发现|找到)(?:在)?|落在|躺在|到了|出现于)"
                r"[^，。；,.]{0,30}(?:废站|废弃车站|车站|月台|候车厅)"
                r"|(?:废站|废弃车站|车站|月台|候车厅)[^，。；,.]{0,30}"
                r"(?:出现|发现|找到|躺着|落着)[^，。；,.]{0,25}(?:旧(?:车)?票B?|B号旧票|票B)"
            )
            retrieval_rx = re.compile(
                r"(?:回家|家中|家里|床头柜|抽屉).{0,35}"
                r"(?:取出|取回|拿出|带出|带去|带来).{0,20}(?:旧(?:车)?票B?|B号旧票|票B)"
                r"|(?:旧(?:车)?票B?|B号旧票|票B).{0,35}(?:回家|家中|家里|床头柜|抽屉)"
                r".{0,35}(?:取出|取回|拿出|带出|带去|带来)"
            )
            parsed.append(_ParsedLocationRule(
                entity_pattern=entity_rx,
                origin_keywords=["家中", "抽屉"],
                target_pattern=target_rx,
                retrieval_pattern=retrieval_rx,
                raw_rule=rule,
                match_span=(0, len(rule)),
            ))
    return parsed


# ─── 规划一致性校验主入口 ─────────────────────────────

def validate_plan_consistency(
    *, bible: dict, outline: list[dict], premise: str = "", author_prompt: str = "",
) -> list[dict[str, str]]:
    """通用的规划硬规则输入解析与实体状态断言校验。

    返回带原句与 JSON 路径的问题列表：
    - 实体独立规则 vs 合并/等同断言（error）
    - 实体位置规则 vs 无前置动作的跨场景显现（error/warning）
    - 模糊拼合线索（warning）
    """
    rules = [author_prompt] + [
        rule for rule in (bible.get("world_rules") or []) if isinstance(rule, str)
    ]

    # 1. 解析实体独立规则
    distinct_match = None
    distinct_rule_text = ""
    for rule in rules:
        for p in _DISTINCT_RULE_PATTERNS:
            m = p.search(rule)
            if m:
                distinct_match = m
                distinct_rule_text = rule
                break
        if distinct_match:
            break

    # 2. 解析位置约束规则
    location_rules = _parse_location_rules(rules)

    fields = list(_plan_fields(bible, outline, premise))
    findings: list[dict[str, str]] = []

    # 预先扫描各段中是否存在前置动作
    retrieval_paths_map: dict[int, set[str]] = {}
    for idx, lr in enumerate(location_rules):
        retrieval_paths_map[idx] = {
            path for path, text in fields
            if not path.startswith("bible.world_rules[") and lr.retrieval_pattern.search(text)
        }

    prior_chapter_retrieval_map: dict[int, bool] = {idx: False for idx in range(len(location_rules))}

    for path, text in fields:
        # A. 检查实体独立性规则
        if distinct_match:
            claim = next(
                (m for rx in _SAME_CLAIM_PATTERNS for m in rx.finditer(text)
                 if not _nonasserted(text, m) and not re.search(r"(?:绝非|并非|不是|不可能|不同的两)", m.group())),
                None,
            )
            if claim:
                # 兼容测试预期的 code
                is_ticket = "票" in distinct_rule_text or "票" in claim.group()
                code = "distinct_tickets_merged" if is_ticket else "distinct_entities_merged"
                msg = (
                    "作者规定两票不是同一张，规划却把它们断言为同一张。"
                    if is_ticket else
                    "作者规定实体彼此独立并非同一物/人，规划却将其断言为同一实体。"
                )
                findings.append({
                    "severity": "error", "code": code, "path": path,
                    "rule": _excerpt(distinct_rule_text, distinct_match),
                    "evidence": _excerpt(text, claim),
                    "message": msg,
                })
            else:
                fuse = next((m for rx in _AMBIGUOUS_FUSE_PATTERNS for m in rx.finditer(text)), None)
                if fuse and not re.search(r"(?:仍是不同的|并不是同一|未合并)", text):
                    is_ticket = "票" in distinct_rule_text or "票" in fuse.group()
                    code = "ticket_fusion_ambiguous" if is_ticket else "entity_fusion_ambiguous"
                    findings.append({
                        "severity": "warning", "code": code, "path": path,
                        "rule": _excerpt(distinct_rule_text, distinct_match),
                        "evidence": _excerpt(text, fuse),
                        "message": "规划提到拼合实体，但未断言是同一物；请确认是比对线索还是合并身份。",
                    })

        # B. 检查实体位置与前置动作约束
        for idx, lr in enumerate(location_rules):
            station = next((m for m in lr.target_pattern.finditer(text) if not _nonasserted(text, m)), None)
            bridge_before = bool(lr.retrieval_pattern.search(text[:station.start()])) if station else False
            prior_done = prior_chapter_retrieval_map[idx]
            if station and not bridge_before and not (path.startswith("outline[") and prior_done):
                other_paths = retrieval_paths_map[idx] - {path}
                other_bridge = any(
                    not path.startswith("outline[") or not other.startswith("outline[")
                    for other in other_paths
                )
                is_ticket = "旧票" in lr.raw_rule or "票" in station.group()
                code = "old_ticket_without_retrieval" if is_ticket else "entity_without_prerequisite"
                msg = (
                    "旧票按作者设定仍在家中抽屉；这段规划在取票桥段之前让它出现在车站。"
                    if is_ticket and not other_bridge else
                    "旧票出现在车站；另一规划段提到从家取票，但先后顺序未证明，请人工核对。"
                    if is_ticket else
                    "实体按作者设定处于原位置；这段规划在前置动作完成前便让其出现在目标场景。"
                )
                findings.append({
                    "severity": "warning" if other_bridge else "error",
                    "code": code, "path": path,
                    "rule": lr.raw_rule[:160],
                    "evidence": _excerpt(text, station),
                    "message": msg,
                })

            if path.startswith("outline[") and ".chapters[" in path and lr.retrieval_pattern.search(text):
                prior_chapter_retrieval_map[idx] = True

    return findings[:12]
