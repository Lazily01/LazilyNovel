"""LLM 一致性检查：拿章节正文 + 已建立的世界状态，让 LLM 找叙述矛盾。

统一入口：设定页「冲突」tab 与（未来）写作页都走这里，按章节范围检查。
替代旧的规则检测（conflict_detector.py 那 6 条玄幻专属硬编码规则）。
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
import re

from src.infra.llm_client import get_llm_client
from src.services.entity_aggregator import _load_chapter_facts, get_all_entities
from src.services.foreshadowing_service import get_foreshadowing_list

logger = logging.getLogger(__name__)

MIN_CHECK_CHARS = 40
MAX_CHAPTER_TEXT = 8000
_ITEM_HEADING = "# 与本章相关的道具实物（同名不代表同一件）"
_NON_FINDING_END = re.compile(
    r"(?:不构成(?:[^，。；]{0,6})?(?:矛盾|冲突|违反)|未违反(?:规则|设定)?|"
    r"没有(?:逻辑)?(?:矛盾|冲突)|不存在(?:逻辑)?(?:矛盾|冲突)|"
    r"符合(?:规则|设定)|完全一致)[。！!\s]*$"
)
_CLOCK_NOUN = re.compile(r"挂钟|时钟|钟表")
_MINUTE_HAND = re.compile(
    r"分针(?:正)?(?:指到|指向|停在|对准)(12|11|10|[1-9]|十二|十一|十|九|八|七|六|五|四|三|二|一)"
)
_CLOCK_TIME = re.compile(
    r"(?:(?:[01]?\d|2[0-3])[:：]([0-5]\d)|"
    r"[零〇一二三四五六七八九十两\d]{1,3}点([零〇一二三四五六七八九十两\d]{1,3})分)"
)
_CLOCK_NONFACT = re.compile(r"如果|假如|假设|回忆|梦里|梦中|幻觉|想象|仿佛|以为|听说|据说|开玩笑|“|”|\"")
_CLOCK_TIME_LINK = re.compile(r"——|—|即|显示|读作|就是|时间(?:是|为)|停在")


def _cn_number(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3,
              "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if text == "十":
        return 10
    if "十" in text:
        before, after = text.split("十", 1)
        if (not before or before in digits) and (not after or after in digits):
            return (digits.get(before, 1) * 10) + digits.get(after, 0)
    if len(text) == 1:
        return digits.get(text)
    return None


def _clock_geometry_findings(chapter_text: str) -> list[dict]:
    """仅核对同一句、同一钟面的精确分针刻度与所宣称的时间。"""
    findings: list[dict] = []
    for sentence in re.findall(r"[^。！？!?\n]+[。！？!?]?", chapter_text):
        sentence = sentence.strip()
        if _CLOCK_NONFACT.search(sentence) or len(_CLOCK_NOUN.findall(sentence)) != 1:
            continue
        if re.search(r"两[只座个面]|两个|分别|左边|右边", sentence):
            continue
        pointer = _MINUTE_HAND.search(sentence)
        if not pointer or re.search(r"(?:约|大约|附近|快到|刚过).{0,5}分针", sentence):
            continue
        marker = _cn_number(pointer.group(1))
        if marker is None:
            continue
        for time in _CLOCK_TIME.finditer(sentence, pointer.end()):
            between = sentence[pointer.end():time.start()]
            if len(between) > 45 or not _CLOCK_TIME_LINK.search(between):
                continue
            minutes = _cn_number(time.group(1) or time.group(2))
            if minutes is None or minutes > 59:
                continue
            if minutes % 5 == 0 and marker == (minutes // 5 or 12):
                break
            findings.append({
                "sentence": sentence,
                "issue": f"钟面称为 {minutes} 分时，分针不能精确指向 {marker} 点刻度。",
                "evidence": f"{pointer.group(0)}；{time.group(0)}",
                "severity": "high",
                "status": "confirmed",
                "source": "clock_geometry",
            })
            break
    return findings[:3]

_CHECK_PROMPT = """你是一位严谨的小说编辑，正在检查一章正文的逻辑矛盾。

【当前章节正文】
{chapter_text}

【已有设定 / 世界状态】
{world_state_text}

【任务】
找出正文中的两类问题，最多报告 3 处互不重复的问题：

第一类：与已有设定冲突（对照上面的世界状态）
- 角色性格 / 身份 / 能力与设定矛盾
- 伏笔被遗忘或重复展开
- 时间线 / 地点穿越
- 物品 / 规则不一致

第二类：正文内部自相矛盾（不需要对照设定，单看正文就能发现）
- 时间先后矛盾
- 物品状态与事件进程矛盾
- 因果链断裂：前文确立的事实被后文违背
- 人物信息权限矛盾：角色说出/使用了其不可能知道的信息（如初次见面却知道对方隐私）
- 人物关系前后矛盾
- 数字/空间/时间常识错误：距离、速度、时长、价格、人数前后算错

判定前先核对同名道具是否其实是两件实物，分别追踪取得时间、状态和存放位置；
不要把「新票/旧票」「口袋里/家中抽屉」自动合并。时间的 12/24 小时写法
（例如夜里十一点四十一分与 23:41）是同一时刻，不能报矛盾。
同一物件不同表面可有不同磨损；物品在衣服下面且衣服在抽屉里，同时也在抽屉里。
悬疑作品有意保留的谜团、人物未解的疑问，不等于已证实的逻辑矛盾。
人物最近状态是对应章节的起点快照。衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，无需全章逐项维持或复述，不能仅因穿衣或情绪不同就报冲突。
死亡、羁押、重伤等持续处境不能无依据消失；先查正文是否给出合理原因、经过及时间支撑。时间过去或未再提及不自动证明复生、释放或康复；作者明确的永久规则仍优先。
证据不足时宁可不报；每条问题必须说明哪两处原文无法同时成立。
sentence 和 evidence 必须分别逐字引用正文与已有设定中的短原句，不得改写、拼接或概述。

**严格按 JSON 数组格式输出**，不要任何额外说明：
[
  {{"sentence": "正文中冲突的原句", "issue": "冲突点说明", "evidence": "依据原文或设定原文", "severity": "high"}}
]
severity 只能是 "high" / "medium" / "low"。
如果没有任何问题，输出空数组：[]"""

_VERIFY_PROMPT = """你只负责复核下列候选矛盾，不增加新问题。对每项寻找一个能让两句原文同时为真的合理解释。
同一物件不同表面、容器与其内部物件的嵌套位置、不同时间或不同实物，均可并存。
人物起点快照中的衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，不要求全章恒定；有依据的变化判 compatible。
死亡、羁押、重伤等持续处境需要合理原因、经过及时间支撑，不能仅以时间过去或未再提及就消解冲突。作者明确的永久规则仍优先；转变依据或时间范围不明时判 uncertain。
同一实物在同一时刻的同一属性互斥，或同一经历的观察来源、人物知识、因果及时间条件明确互斥，且上下文不能消解时判 confirmed；
可并存判 compatible；时间/指代/范围不明判 uncertain。不可把模型概述当事实。

【候选与原文上下文】
{candidates}

严格输出 JSON 数组，逐项提供 index、verdict（confirmed/compatible/uncertain）、reason。
不要遗漏候选，不要输出额外文字。"""


def _strip_html(html: str) -> str:
    text = re.sub(r"</p\s*>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    import html as _html
    return _html.unescape(text).strip()


def _format_world_state(
    entities: list,
    foreshadowing: list[dict],
    events: list[dict],
    relationships: list[dict],
    item_events: list[dict] | None = None,
) -> str:
    lines: list[str] = []

    if entities:
        lines.append("# 角色 / 实体")
        for e in entities[:40]:
            lines.append(f"- {e.name}（{e.type}，出现 {e.chapter_count} 章）")

    if foreshadowing:
        lines.append("\n# 伏笔")
        for f in foreshadowing[:20]:
            status = {"pending": "待回收", "paid_off": "已回收", "dropped": "已废弃"}.get(f["status"], f["status"])
            lines.append(f"- {f['name']} [{status}]：{f['content'][:120]}")

    if relationships:
        lines.append("\n# 关系")
        for r in relationships[-20:]:
            lines.append(f"- {r.get('person_a')} ↔ {r.get('person_b')}：{r.get('relation_type')}")

    if events:
        lines.append("\n# 关键事件")
        for ev in events[-20:]:
            chapter = ev.get("chapter")
            source = f"第{chapter}章 " if type(chapter) is int and chapter > 0 else ""
            lines.append(f"- {source}{ev.get('summary')}")
            if ev.get("evidence"):
                lines.append(f"  原句：{ev['evidence']}")

    if item_events:
        lines.append(f"\n{_ITEM_HEADING}")
        for event in item_events:
            lines.append(
                f"- 第{event['chapter']}章 {event['name']}：{event['action']}；"
                f"{event['description'][:120]}"
            )

    return "\n".join(lines) if lines else "（暂无足够设定信息）"


async def load_world_state(
    novel_id: str, *, chapter_end: int | None = None, focus_text: str = "",
) -> str:
    """聚合世界状态；指定 chapter_end 时只取该章及以前已发生的正文事实。"""
    entities = await get_all_entities(novel_id, chapter_end=chapter_end, verified_only=True)
    foreshadowing = await get_foreshadowing_list(
        novel_id, include_planned=chapter_end is None, chapter_end=chapter_end, verified_only=True,
    )
    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end, verified_only=True)
    if chapter_end is not None:
        facts = [fact for fact in facts if fact.chapter_id > 0]

    events: list[dict] = []
    relationships: list[dict] = []
    item_events: list[dict] = []
    focus = _strip_html(focus_text)
    for fact in facts:
        for ev in fact.events:
            frame = (None if ev.narrative_frame == 'current' else
                {"flashback": "回忆", "reported": "转述", "dream": "梦境", "planned": "计划"}.get(ev.narrative_frame, '时层待核'))
            summary = f"【{frame}】{ev.summary}" if frame else ev.summary
            events.append({"summary": summary, "chapter": fact.chapter_id,
                           "actor": ev.actor, "evidence": ev.evidence})
        for rel in fact.relationships:
            relationships.append({
                "person_a": rel.person_a,
                "person_b": rel.person_b,
                "relation_type": rel.relation_type,
            })

        if focus:
            for event in fact.item_events:
                name = event.item_name.strip()
                kind = event.item_type.strip()
                if name and (name in focus or (len(kind) >= 2 and kind in focus)):
                    item_events.append({
                        "chapter": fact.chapter_id,
                        "name": name,
                        "action": event.action,
                        "description": (event.description or "").strip(),
                    })

    if len(item_events) > 12:
        item_events = item_events[:6] + item_events[-6:]

    return _format_world_state(entities, foreshadowing, events, relationships, item_events)


def _quote_present(quote: str, source: str) -> bool:
    literal = quote.strip().strip("“”\"' ")
    return len(literal) >= 4 and re.sub(r"\s+", "", literal) in re.sub(r"\s+", "", source)


def _quote_context(quote: str, source: str) -> str:
    pos = source.find(quote.strip().strip("“”\"' "))
    if pos < 0:
        return ""
    return source[max(0, pos - 160):min(len(source), pos + len(quote) + 160)]


def _parse_findings(raw: str, chapter_text: str, world_state: str = "") -> list[dict]:
    if not raw:
        raise ValueError("一致性模型没有返回内容")
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end < start:
        raise ValueError("一致性模型没有返回完整 JSON 数组")
    try:
        items = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError("一致性模型返回的 JSON 数组不完整") from exc
    if not isinstance(items, list):
        raise ValueError("一致性模型返回的不是 JSON 数组")

    cleaned: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        sentence = str(it.get("sentence", "")).strip()
        issue = str(it.get("issue", "")).strip()
        evidence = str(it.get("evidence", "")).strip()
        severity = str(it.get("severity", "medium")).strip().lower()
        if severity in {"无冲突", "无矛盾", "none", "no conflict", "no_conflict"}:
            continue
        if severity not in ("high", "medium", "low"):
            severity = "medium"
        if not sentence or not issue:
            continue
        # 模型有时把“符合规则，因此不构成违反”也塞进问题数组，不能当成发现上报。
        if _NON_FINDING_END.search(issue):
            continue
        # 过滤幻觉：原句必须在正文里
        if re.sub(r"\s+", "", sentence) not in re.sub(r"\s+", "", chapter_text):
            continue
        finding = {"sentence": sentence, "issue": issue, "severity": severity}
        if evidence:
            finding["evidence"] = evidence
        finding["status"] = "uncertain"
        if not evidence or not (
            _quote_present(evidence, chapter_text) or _quote_present(evidence, world_state)
        ):
            finding["verification_note"] = "依据原句未找到，不能确认矛盾"
        cleaned.append(finding)
    return cleaned


async def _verify_findings(llm, findings: list[dict], chapter_text: str, world_state: str) -> list[dict]:
    valid = [
        (index, finding) for index, finding in enumerate(findings)
        if "verification_note" not in finding
    ]
    if not valid:
        return findings
    candidates = []
    for index, finding in valid:
        evidence = finding["evidence"]
        evidence_source = chapter_text if _quote_present(evidence, chapter_text) else world_state
        candidates.append({
            "index": index,
            "sentence": finding["sentence"],
            "sentence_context": _quote_context(finding["sentence"], chapter_text),
            "evidence": evidence,
            "evidence_context": _quote_context(evidence, evidence_source),
            "claimed_issue": finding["issue"],
        })
    try:
        raw, _usage = await llm.generate(
            system="你是只核验证据蕴含关系的小说编辑。",
            prompt=_VERIFY_PROMPT.format(candidates=json.dumps(candidates, ensure_ascii=False)),
            temperature=0.0,
            max_tokens=1200,
            timeout=180,
        )
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
        verdicts = json.loads(text[text.find("["):text.rfind("]") + 1])
        if not isinstance(verdicts, list):
            raise ValueError("verdict array missing")
        by_index = {
            v.get("index"): v.get("verdict")
            for v in verdicts if isinstance(v, dict) and isinstance(v.get("index"), int)
        }
    except Exception as exc:  # 校验失败保留“不确定”，不能把一轮模型猜测升级为事实
        logger.warning("一致性候选复核失败: %s", exc)
        by_index = {}
    kept: list[dict] = []
    for index, finding in enumerate(findings):
        verdict = by_index.get(index)
        if verdict == "compatible":
            continue
        if verdict == "confirmed" and "verification_note" not in finding:
            finding["status"] = "confirmed"
        elif "verification_note" not in finding:
            finding["verification_note"] = "两句原文是否互斥未能确认"
        kept.append(finding)
    return kept


async def _repair_finding_evidence(llm, findings: list[dict], chapter_text: str, world_state: str) -> None:
    """只修复已发现候选的引用协议；不新增问题，也不确认矛盾。"""
    pending = [{"index": index, "sentence": finding["sentence"], "claimed_issue": finding["issue"],
                "invalid_evidence": finding.get("evidence", "")}
               for index, finding in enumerate(findings) if "verification_note" in finding]
    if not pending:
        return
    try:
        raw, _usage = await llm.generate(
            system="你只从给定源文定位已有候选的依据原句，不判断矛盾，不增加问题。",
            prompt=("以下候选的evidence混入了概述、拼接或解释，无法按原文校验。逐项选一个连续的短原句，"
                    "逐字复制，不加章号前缀、引号包装或解释。找不到就填null。原句仍会独立复核，不能凭此确认问题。\n"
                    f"【候选】\n{json.dumps(pending, ensure_ascii=False)}\n【正文】\n{chapter_text}\n"
                    f"【已有设定/源证据】\n{world_state}\n"
                    '严格输出JSON数组，每项仅有index和evidence，不能新增或重复index。'),
            temperature=0.0, max_tokens=1800, timeout=180,
        )
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
        values = json.loads(raw)
        ids = {item["index"] for item in pending}
        if (not isinstance(values, list) or len(values) != len(pending)
            or any(not isinstance(v, dict) or set(v) != {"index", "evidence"}
                   or type(v["index"]) is not int for v in values)
            or {v["index"] for v in values} != ids):
            return
        for value in values:
            evidence = value["evidence"]
            if isinstance(evidence, str) and (
                _quote_present(evidence, chapter_text) or _quote_present(evidence, world_state)
            ):
                finding = findings[value["index"]]
                finding["evidence"] = evidence
                finding.pop("verification_note", None)
    except Exception as exc:
        logger.warning("一致性引用修复失败，保留待核候选: %s", exc)


async def check_chapter_consistency(
    chapter_text: str,
    world_state: str,
) -> list[dict]:
    """检查一章正文与已建立设定的矛盾。返回 [{sentence, issue, severity, evidence}]。

    world_state 由调用方用 load_world_state() 加载一次后复用（批量检查省 LLM）。
    """
    full_text = _strip_html(chapter_text)
    if not full_text or len(full_text) < MIN_CHECK_CHARS:
        return []
    text = full_text[:MAX_CHAPTER_TEXT]

    # 世界状态为空时仍要跑第二类检查（正文内部自相矛盾）
    if not world_state or world_state == "（暂无足够设定信息）":
        world_state = "（暂无足够设定信息——只检查正文内部自相矛盾，跳过设定对照）"

    llm = get_llm_client()
    prompt = _CHECK_PROMPT.format(chapter_text=text, world_state_text=world_state)
    result, _usage = await llm.generate(
        system="你是严谨的小说编辑。",
        prompt=prompt,
        temperature=0.1,
        max_tokens=4096,
        timeout=300,
    )
    try:
        findings = _parse_findings(result, text, world_state)
    except ValueError as exc:
        raise RuntimeError("一致性模型回复不完整，未能完成检查，请重试") from exc
    await _repair_finding_evidence(llm, findings, text, world_state)
    findings = await _verify_findings(llm, findings, text, world_state)
    # 零模型成本的钟面校验覆盖整章；模型输入仍保持 8k 上限。
    clock = _clock_geometry_findings(full_text)
    return clock + [
        f for f in findings
        if not any(f["sentence"] in fixed["sentence"] or fixed["sentence"] in f["sentence"] for fixed in clock)
    ]
