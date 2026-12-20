"""LLM 一致性检查：拿章节正文 + 已建立的世界状态，让 LLM 找叙述矛盾。

统一入口：设定页「冲突」tab 与（未来）写作页都走这里，按章节范围检查。
替代旧的规则检测（conflict_detector.py 那 6 条玄幻专属硬编码规则）。
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
import re

from shared.plain_text import html_to_plain as _html_to_plain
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
    r"符合(?:规则|设定)|完全一致|故不报|不予报告|不报)[。！!\s]*$"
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

第一类：与已有设定冲突（对照上面的世界状态；务必优先逐条核对「# 重要道具最新归属与状态账本」「# 已毁坏 / 封禁 / 停运设施长期约束账本」「# 与本章相关的道具实物」「# 上一章末现状」）
- 道具归属与状态反转：前章已明确转交他人、离手或损毁的唯一/随身道具，若正文未交代取回经过或另有一件，却由原持有者再度掏出使用，或运行/停走/完好/损坏等核心物理状态直接反转，必须报告。
- 已停用/锁死/摧毁的设施与通道：前章已明确关闭、断电、焊死、锁死、坍塌或烧毁的门锁/电梯/升降井/柴油机/通道/设备（尤其是「# 已毁坏 / 封禁 / 停运设施长期约束账本」中的条目），若正文未交代开启、解锁或修复依据却直接使用或正常运转，必须报告。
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

判定前先核对同名道具是否其实是两件实物（如「新票/旧票」「口袋里/家中抽屉」不要自动合并）；
但对**同一件唯一物品或明确转交/遗留给他人、留置他处、损毁/停用的物品**（如刚把随身物戴给/交给某人后独自离开），若后文未交代取回或另有第二件的明示来源，不能以“也许有同款第二件”放过；同一件物品的前后物理状态（如运行中/已停走、完好/损坏）直接相反也必须报告。
对前章已明确**关闭、断电、摧毁或锁死的设施、设备或通道**（如停电、升降机关闭、铁门锁死），后文若未交代恢复、修理或开启依据却直接使用，必须报告逻辑冲突。
时间的 12/24 小时写法（例如夜里十一点四十一分与 23:41）是同一时刻，不能报矛盾。
同一物件不同表面可有不同磨损；物品在衣服下面且衣服在抽屉里，同时也在抽屉里。
悬疑作品有意保留的谜团、人物未解的疑问，不等于已证实的逻辑矛盾（但前文已确立的物理锁死/焊死/烧毁/断电状态或已转交他人且未写取回的唯一道具，正文未经交代直接推翻属于实打实的逻辑矛盾，不得当成悬疑留白放过）。
人物最近状态是对应章节的起点快照。衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，无需全章逐项维持或复述，不能仅因穿衣或情绪不同就报冲突。
死亡、羁押、重伤等持续处境不能无依据消失；先查正文是否给出合理原因、经过及时间支撑。时间过去或未再提及不自动证明复生、释放或康复；作者明确的永久规则仍优先。
sentence 必须逐字复制【当前章节正文】中的冲突原句（不加“XX说：”等前缀）；evidence 必须逐字复制【已有设定 / 世界状态】中的对应条目行（包括「# 重要道具最新归属与状态账本」「# 已毁坏 / 封禁 / 停运设施长期约束账本」「# 上一章末现状」「# 关键事件」「# 与本章相关的道具实物」里的条目正文）或【当前章节正文】中的对比原句，不得自己总结改写，也不要多条拼凑。

**严格按以下 JSON 对象格式输出**，不要任何 Markdown 外层解释或额外说明（注意：务必先在 `"custody_and_state_scan"` 字段里逐项对照「道具归属账本 / 上一章末现状」写明核查结果，再填入 `"findings"` 数组，最多 3 处）：
{{
  "custody_and_state_scan": "逐项核对已转交/离手/损毁道具、锁死/焊死/断电/烧毁设施在正文中是否违规重现或无故正常使用（无异常则写正常）",
  "findings": [
    {{"sentence": "正文中冲突的原句", "issue": "冲突点说明（指明正文与已有设定如何无法同时成立）", "evidence": "逐字复制已有设定条目或原文对比句", "severity": "high"}}
  ]
}}
severity 只能是 "high" / "medium" / "low"。
只报告能指明两处具体依据无法同时成立的矛盾；确无此类矛盾时，`"findings"` 设为空数组 `[]`。"""

_VERIFY_PROMPT = """你只负责复核下列候选矛盾，不增加新问题。对每项寻找一个能让两句原文同时为真的合理解释。
注意：「# 重要道具最新归属与状态账本」「# 已毁坏 / 封禁 / 停运设施长期约束账本」「# 与本章相关的道具实物」「# 上一章末现状」「# 关键事件」中的条目均是从已写正文抽出的权威档案记录（即使条目不带“原句：”后缀，也是前章既定事实）。
同一物件不同表面、容器与其内部物件的嵌套位置、不同时间或不同实物，均可并存。
人物起点快照中的衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，不要求全章恒定；有依据的变化判 compatible。
死亡、羁押、重伤等持续处境需要合理原因、经过及时间支撑，不能仅以时间过去或未再提及就消解冲突。作者明确的永久规则仍优先；转变依据或时间范围不明时判 uncertain。
但注意：**同一件明确转交他人/留置原地的物品未经交代重新回到原持有者身上、同一物运行/停止等核心状态无故直接反转、或前章已关闭/锁死/焊死/坍塌/断电的设施设备未经恢复即被正常使用**，属于明确矛盾，不能脑补“或许有另一件/或许又修好了/或许悬疑伏笔”判为 compatible，应判 confirmed。
人物信息权限互斥：若某角色在正文中明确说出只有他人私下行动才能得知的来源/地点/细节（如私下从密室暗格取出某物、未公开的新藏匿点或暗号），而前文既定事实与正文上下文均未给出其窃听、监视、内应告密或已被告知的依据，不能脑补“或许他事先派人偷看到了”判为 compatible 或 uncertain，应判 confirmed。
同一实物在同一时刻的同一属性互斥，或同一经历的观察来源、人物知识、因果及时间条件明确互斥，且上下文不能消解时判 confirmed；
可并存判 compatible；时间/指代/范围不明判 uncertain。不可把模型概述当事实。

【候选与原文上下文】
{candidates}

严格输出 JSON 数组，逐项提供 index、verdict（confirmed/compatible/uncertain）、reason。
不要遗漏候选，不要输出额外文字。"""


_TRANSFER_ITEM_ACTIONS = (
    "赠予", "转交", "交给", "送给", "留给", "交出", "交付",
    "寄存", "寄放", "押给", "收走", "夺走", "没收",
    "遗失", "丢弃", "毁坏", "损坏", "耗尽", "烧毁", "消失",
)

_FACILITY_NOUN_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9\-·]{0,8}?"
    r"(?:升降井|升降机|电梯|货梯|扶梯|柴油机|发电机|机组|主机|配电井|铁门|大门|闸门|暗门|"
    r"通道|走廊|暗渠|爬梯|断桥|桥梁|电缆|线路|电路|总闸|电箱|供电|信号塔|发射器|灯塔|"
    r"机房|值班室|档案室|冷库|水泵|锅炉|栈桥|天桥))"
)
_FACILITY_DISABLE_RE = re.compile(
    r"炸毁|引爆|爆炸|炸塌|烧毁|焚毁|焚烧|烧光|坍塌|塌毁|倒塌|塌成|坠毁|熔断|"
    r"焊死|锁死|反锁|封死|封闭|封堵|封锁|断电|停电|停运|报废|瘫痪|损坏|损毁|断裂|砸碎|切断|淹没|水淹"
)
_FACILITY_RECOVER_RE = re.compile(
    r"修好|修复|抢修|恢复通电|恢复供电|恢复运转|重启|重新通电|重新启动|重新启用|重新开启|解锁|重建|接通|合闸|恢复使用"
)


def _facility_root_key(name: str) -> str:
    m = _FACILITY_NOUN_RE.search(name or "")
    if not m:
        return name.strip()
    full = m.group(1).strip()
    for base in (
        "升降井", "升降机", "电梯", "货梯", "柴油机", "发电机", "配电井",
        "铁门", "大门", "闸门", "暗门", "通道", "暗渠", "爬梯", "桥梁",
        "电缆", "线路", "电路", "总闸", "电箱", "机房", "值班室", "档案室",
    ):
        if full.endswith(base):
            return base
    return full


def _update_facility_ledger(
    ledger: dict[str, dict],
    *,
    chapter_id: int,
    text: str,
    evidence: str = "",
) -> None:
    if not text:
        return
    clauses = [c.strip() for c in re.split(r"[。！？!?；;\n]+", text) if c.strip()]
    for clause in clauses:
        nouns = list(_FACILITY_NOUN_RE.finditer(clause))
        if not nouns:
            continue
        has_disable = bool(_FACILITY_DISABLE_RE.search(clause))
        has_recover = bool(_FACILITY_RECOVER_RE.search(clause))
        if not has_disable and not has_recover:
            continue
        for m in nouns:
            noun = m.group(1).strip()
            if len(noun) < 2:
                continue
            key = _facility_root_key(noun)
            if has_disable:
                ledger[key] = {
                    "name": noun,
                    "chapter": chapter_id,
                    "summary": _clip_quote(clause, 100),
                    "evidence": _clip_quote(evidence, 120),
                }
            elif has_recover and key in ledger:
                ledger.pop(key, None)


_SHORT_STOPWORDS = frozenset({
    "这个", "那个", "他们", "她们", "我们", "自己", "东西", "地方", "正在",
    "一个", "什么", "没有", "已经", "可以", "因为", "所以", "如果", "但是",
    "不过", "然后", "就是", "还是", "或者", "当时", "现在", "原来",
})


def _meaningful_bigrams(text: str) -> set[str]:
    compact = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text or "")
    grams = {compact[i:i + 2] for i in range(max(0, len(compact) - 1))}
    return {g for g in grams if g not in _SHORT_STOPWORDS}


def _short_evidence_relevant(
    candidate: str, sentence: str, issue: str, prior_invalid_evidence: str = "",
) -> bool:
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", candidate or "")
    if len(clean) >= 10:
        return True
    cand_grams = _meaningful_bigrams(clean)
    prior_clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", prior_invalid_evidence or "")
    extra_ref = prior_invalid_evidence if prior_clean and prior_clean != clean else ""
    ref_grams = _meaningful_bigrams(f"{sentence} {issue} {extra_ref}")
    if cand_grams & ref_grams:
        return True
    return False


def _clip_quote(text: str | None, limit: int = 200) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[:limit - 1] + "…"


def _format_world_state(
    entities: list,
    foreshadowing: list[dict],
    events: list[dict],
    relationships: list[dict],
    item_events: list[dict] | None = None,
    *,
    last_chapter_snapshot: list[str] | None = None,
    item_custody_notes: list[str] | None = None,
    facility_state_notes: list[str] | None = None,
) -> str:
    lines: list[str] = []

    if entities:
        lines.append("# 角色 / 实体")
        for e in entities[:40]:
            lines.append(f"- {e.name}（{e.type}，出现 {e.chapter_count} 章）")

    if relationships:
        lines.append("\n# 关系")
        for r in relationships[-20:]:
            lines.append(f"- {r.get('person_a')} ↔ {r.get('person_b')}：{r.get('relation_type')}")

    if item_custody_notes:
        lines.append("\n# 重要道具最新归属与状态账本（无取回经过不得直接写回原持有者）")
        lines.extend(item_custody_notes[:8])

    if facility_state_notes:
        lines.append("\n# 已毁坏 / 封禁 / 停运设施长期约束账本（未经明确修复或开启依据不得正常使用）")
        lines.extend(facility_state_notes[:8])

    if last_chapter_snapshot:
        lines.append("\n# 上一章末现状（设施状态 / 处境约束，未经交代不能直接反转）")
        lines.extend(last_chapter_snapshot[:8])

    if item_events:
        lines.append(f"\n{_ITEM_HEADING}")
        for event in item_events:
            tag = ""
            if event.get("recipient"):
                tag = f"【当前转交→{event['recipient']}】"
            elif event.get("action") in _TRANSFER_ITEM_ACTIONS:
                tag = f"【{event['action']}】"
            lines.append(
                f"- 第{event['chapter']}章 {event['name']}：{event['action']}；"
                f"{tag}{event['description'][:120]}"
            )

    if events:
        lines.append("\n# 关键事件")
        for ev in events[-20:]:
            chapter = ev.get("chapter")
            source = f"第{chapter}章 " if type(chapter) is int and chapter > 0 else ""
            lines.append(f"- {source}{ev.get('summary')}")
            if ev.get("evidence"):
                lines.append(f"  原句：{_clip_quote(ev['evidence'])}")

    if foreshadowing:
        lines.append("\n# 伏笔")
        for f in foreshadowing[:20]:
            status = {"pending": "待回收", "paid_off": "已回收", "dropped": "已废弃"}.get(f["status"], f["status"])
            lines.append(f"- {f['name']} [{status}]：{f['content'][:120]}")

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

    from src.services.alias_resolver.cleaning import build_item_alias_map

    item_alias_map = build_item_alias_map(facts)
    events: list[dict] = []
    relationships: list[dict] = []
    seen_rels: set[tuple[tuple[str, str], str]] = set()
    item_events: list[dict] = []
    latest_item_state: dict[str, dict] = {}
    facility_ledger: dict[str, dict] = {}
    focus = _html_to_plain(focus_text)
    for fact in sorted(facts, key=lambda f: f.chapter_id):
        for ev in fact.events:
            frame = (None if ev.narrative_frame == 'current' else
                {"flashback": "回忆", "reported": "转述", "dream": "梦境", "planned": "计划"}.get(ev.narrative_frame, '时层待核'))
            summary = f"【{frame}】{ev.summary}" if frame else ev.summary
            events.append({"summary": summary, "chapter": fact.chapter_id,
                           "actor": ev.actor, "evidence": ev.evidence})
            ev_frame = getattr(ev, "narrative_frame", None) or "current"
            if ev_frame not in ("flashback", "reported", "dream", "planned") and fact.chapter_id > 0:
                _update_facility_ledger(
                    facility_ledger,
                    chapter_id=fact.chapter_id,
                    text=f"{ev.summary or ''}；{ev.evidence or ''}",
                    evidence=ev.evidence or "",
                )
        for loc in fact.locations or ():
            if fact.chapter_id > 0 and getattr(loc, "description", None):
                _update_facility_ledger(
                    facility_ledger,
                    chapter_id=fact.chapter_id,
                    text=f"{loc.name or ''}{loc.description or ''}",
                )
        for rel in fact.relationships:
            pa = (rel.person_a or "").strip()
            pb = (rel.person_b or "").strip()
            rt = (rel.relation_type or "").strip()
            if not pa or not pb or not rt:
                continue
            rkey = (tuple(sorted((pa, pb))), rt)
            if rkey in seen_rels:
                continue
            seen_rels.add(rkey)
            relationships.append({
                "person_a": pa,
                "person_b": pb,
                "relation_type": rt,
            })

        for event in fact.item_events:
            raw_name = event.item_name.strip()
            if not raw_name:
                continue
            canonical = item_alias_map.get(raw_name, raw_name)
            kind = event.item_type.strip()
            recipient = (getattr(event, "recipient", None) or "").strip()
            desc = (event.description or "").strip()
            latest_item_state[canonical] = {
                "chapter": fact.chapter_id,
                "name": canonical,
                "raw_name": raw_name,
                "action": (event.action or "").strip(),
                "actor": (getattr(event, "actor", None) or "").strip(),
                "recipient": recipient,
                "description": desc,
            }
            if focus and (
                raw_name in focus
                or canonical in focus
                or (len(kind) >= 2 and kind in focus)
                or (len(canonical) >= 3 and canonical[-2:] in focus)
            ):
                item_events.append({
                    "chapter": fact.chapter_id,
                    "name": canonical,
                    "action": event.action,
                    "recipient": recipient,
                    "description": desc,
                })

    if len(item_events) > 12:
        item_events = item_events[:6] + item_events[-6:]

    # 最近一章结尾现场约束：保留最后几条状态/设施状态，防止下章无视「设备关闭/通道锁死」
    last_snapshot: list[str] = []
    if chapter_end is not None and facts:
        tail_fact = max(facts, key=lambda f: f.chapter_id)
        if tail_fact.chapter_id > 0:
            for ev in (tail_fact.events or [])[-8:]:
                ev_str = _clip_quote(ev.evidence or "", 140)
                line = f"- 第{tail_fact.chapter_id}章 {ev.summary}"
                if ev_str:
                    line += f"（原句：{ev_str}）"
                last_snapshot.append(line)

    # 重点道具最新流向：若最近状态为转交他人/离手/损毁，即使聚焦名缩写也能提醒裁判
    custody_notes: list[str] = []
    for cname, st in latest_item_state.items():
        if not (st["recipient"] or st["action"] in _TRANSFER_ITEM_ACTIONS):
            continue
        if focus and not (
            cname in focus or st["raw_name"] in focus
            or (len(cname) >= 2 and cname[-2:] in focus)
            or (st["actor"] and st["actor"] in focus)
            or (st["recipient"] and st["recipient"] in focus)
        ):
            continue
        target_holder = st["recipient"] or "他处/已离手"
        custody_notes.append(
            f"- {cname}（第{st['chapter']}章）：{st['action']}→{target_holder}；{_clip_quote(st['description'], 120)}"
        )

    # 已毁坏/封禁/停运设施长期账本：按近期章节优先排序并始终保留，不受 [-20:] 滚动窗口淘汰
    facility_notes: list[str] = []
    if facility_ledger:
        ranked_facilities = sorted(
            facility_ledger.values(),
            key=lambda st: (
                bool(focus and (st["name"] in focus or _facility_root_key(st["name"]) in focus)),
                st["chapter"],
            ),
            reverse=True,
        )
        for st in ranked_facilities[:8]:
            ev_suffix = f"（原句：{st['evidence']}）" if st.get("evidence") else ""
            facility_notes.append(
                f"- {st['name']}（第{st['chapter']}章已毁坏/封禁/停运）：{st['summary']}{ev_suffix}"
            )

    return _format_world_state(
        entities,
        foreshadowing,
        events,
        relationships,
        item_events,
        last_chapter_snapshot=last_snapshot or None,
        item_custody_notes=custody_notes or None,
        facility_state_notes=facility_notes or None,
    )


def _quote_present(quote: str, source: str) -> bool:
    literal = quote.strip().strip("“”\"' ")
    return len(literal) >= 4 and re.sub(r"\s+", "", literal) in re.sub(r"\s+", "", source)


def _resolve_evidence_in_sources(
    evidence: str,
    chapter_text: str,
    world_state: str,
    *,
    sentence: str = "",
    issue: str = "",
) -> str | None:
    """规范化依据原句：若模型拼接了「第N章原文：“...”；本章原文：“...”」，优先提取能在设定/正文中逐字命中的那段原句。"""
    if not evidence:
        return None
    if (_quote_present(evidence, world_state) or _quote_present(evidence, chapter_text)) and (
        not (sentence or issue) or _short_evidence_relevant(evidence, sentence, issue)
    ):
        return evidence
    quoted_spans = re.findall(r"[“\"]([^”\"]{4,})[”\"]", evidence)
    for src in (world_state, chapter_text):
        if not src:
            continue
        for span in quoted_spans:
            if _quote_present(span, src) and (
                not (sentence or issue) or _short_evidence_relevant(span, sentence, issue)
            ):
                return span
    parts = [p.strip() for p in re.split(r"[；;]", evidence) if p.strip()]
    for src in (world_state, chapter_text):
        if not src:
            continue
        for part in parts:
            cleaned = re.sub(
                r"^(?:[-•*]\s*|(?:第[零一二三四五六七八九十百千万\d]+章|前文|本章|正文|设定|原句)(?:原文|记忆)?[：:\s]*)+",
                "", part,
            ).strip()
            if _quote_present(cleaned, src) and (
                not (sentence or issue) or _short_evidence_relevant(cleaned, sentence, issue)
            ):
                return cleaned
    return None


_SENTENCE_PREFIX_RE = re.compile(
    r"^(?:(?:第[零一二三四五六七八九十百千万\d]+章|正文中?|原文)[：:\s]*"
    r"|[\u4e00-\u9fff]{1,6}(?:说|问|答|道|喊|叫|低语|冷笑|解释|叹道)[：:\s]+)"
)


def _resolve_sentence_in_text(sentence: str, chapter_text: str) -> str | None:
    """规范化并确认冲突原句存在于正文，避免因模型多加了「XX说：」前缀误丢真实发现。"""
    compact_body = re.sub(r"\s+", "", chapter_text)
    if re.sub(r"\s+", "", sentence) in compact_body:
        return sentence
    stripped = _SENTENCE_PREFIX_RE.sub("", sentence).strip()
    if len(re.sub(r"\s+", "", stripped)) >= 4 and re.sub(r"\s+", "", stripped) in compact_body:
        return stripped
    for quoted in re.findall(r"[“\"]([^”\"]{4,})[”\"]", sentence):
        if re.sub(r"\s+", "", quoted) in compact_body:
            return quoted
    return None


def _quote_context(quote: str, source: str) -> str:
    clean = quote.strip().strip("“”\"' ")
    if not clean:
        return ""
    pos = source.find(clean)
    if pos < 0:
        # 容忍空白/换行差异，精确定位原文切片
        tokens = [re.escape(ch) for ch in re.sub(r"\s+", "", clean)[:36]]
        if tokens:
            m = re.search(r"\s*".join(tokens), source)
            if m:
                pos = m.start()
                clean = source[m.start():m.end()]
    if pos < 0:
        return ""
    return source[max(0, pos - 160):min(len(source), pos + len(clean) + 160)]


def _parse_findings(raw: str, chapter_text: str, world_state: str = "") -> list[dict]:
    if not raw:
        raise ValueError("一致性模型没有返回内容")
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    items = None
    obj_start = text.find("{")
    arr_start = text.find("[")
    if obj_start != -1 and (arr_start == -1 or obj_start < arr_start):
        obj_end = text.rfind("}")
        if obj_end == -1 or obj_end < obj_start:
            raise ValueError("一致性模型返回的 JSON 对象不完整")
        try:
            parsed_obj = json.loads(text[obj_start:obj_end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError("一致性模型返回的 JSON 对象不完整") from exc
        if isinstance(parsed_obj, dict) and "findings" in parsed_obj:
            items = parsed_obj["findings"]
        elif isinstance(parsed_obj, list):
            items = parsed_obj
        else:
            raise ValueError("一致性模型返回的 JSON 缺少 findings 数组")
    else:
        end = text.rfind("]")
        if arr_start == -1 or end == -1 or end < arr_start:
            raise ValueError("一致性模型没有返回完整 JSON 数组")
        try:
            items = json.loads(text[arr_start:end + 1])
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
        # 过滤幻觉：原句或核心引句必须在正文里（去掉模型擅自加的说话人前缀后再核验）
        resolved_sentence = _resolve_sentence_in_text(sentence, chapter_text)
        if resolved_sentence is None:
            continue
        finding = {"sentence": resolved_sentence, "issue": issue, "severity": severity}
        if evidence:
            finding["evidence"] = evidence
        finding["status"] = "uncertain"
        resolved_evidence = _resolve_evidence_in_sources(
            evidence, chapter_text, world_state, sentence=resolved_sentence, issue=issue,
        )
        if resolved_evidence:
            finding["evidence"] = resolved_evidence
        else:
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
            finding = findings[value["index"]]
            if isinstance(evidence, str) and (
                _quote_present(evidence, chapter_text) or _quote_present(evidence, world_state)
            ) and _short_evidence_relevant(
                evidence, finding["sentence"], finding["issue"], finding.get("evidence", ""),
            ):
                finding["evidence"] = evidence
                finding.pop("verification_note", None)
    except Exception as exc:
        logger.warning("一致性引用修复失败，保留待核候选: %s", exc)


_SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}


def _deduplicate_findings(findings: list[dict]) -> list[dict]:
    """合并重复原句候选，优先保留 confirmed、证据完整、高严重度的一条。"""
    best_by_key: dict[str, dict] = {}
    order: list[str] = []
    for item in findings:
        key = re.sub(r"\s+", "", item.get("sentence") or "")
        if not key:
            continue
        score = (
            1 if item.get("status") == "confirmed" else 0,
            1 if "verification_note" not in item else 0,
            _SEVERITY_RANK.get(item.get("severity") or "", 0),
            len(item.get("evidence") or ""),
        )
        if key not in best_by_key:
            best_by_key[key] = item
            order.append(key)
        else:
            prev = best_by_key[key]
            prev_score = (
                1 if prev.get("status") == "confirmed" else 0,
                1 if "verification_note" not in prev else 0,
                _SEVERITY_RANK.get(prev.get("severity") or "", 0),
                len(prev.get("evidence") or ""),
            )
            if score > prev_score:
                best_by_key[key] = item
    return [best_by_key[k] for k in order]


async def check_chapter_consistency(
    chapter_text: str,
    world_state: str,
) -> list[dict]:
    """检查一章正文与已建立设定的矛盾。返回 [{sentence, issue, severity, evidence}]。

    world_state 由调用方用 load_world_state() 加载一次后复用（批量检查省 LLM）。
    """
    full_text = _html_to_plain(chapter_text)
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
        temperature=0.0,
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
    merged = clock + [
        f for f in findings
        if not any(f["sentence"] in fixed["sentence"] or fixed["sentence"] in f["sentence"] for fixed in clock)
    ]
    return _deduplicate_findings(merged)
