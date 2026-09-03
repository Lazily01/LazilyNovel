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

_CHECK_PROMPT = """你是一位严谨的小说编辑，正在检查一章正文的逻辑矛盾。

【当前章节正文】
{chapter_text}

【已有设定 / 世界状态】
{world_state_text}

【任务】
找出正文中的两类问题：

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
- 所有角色说话同一个腔调（没有身份与利益差异）
- 反派无理由降智、无理由放过主角（除非正文写明现实限制）

第三类：表达层通病（来源：writing-and-revision.md 人工通读清单，脚本查不全的项）
- 动作复用：同一角色的标志动作被机械重复滥用（如连续多次同一小动作表达情绪）
- 复述性心理：复述刚发生之事的解释性心理活动（读者已看到的事再解释一遍）
- 对话无攻防：整齐一问一答、轮流递信息，没有隐瞒/误解/抢话/利益冲突
- 纯装饰环境：环境描写不参与剧情、线索、阻碍、身份或情绪
- 情绪机械表达：情绪变化靠重复动作堆砌，没有新的信息量

**严格按 JSON 数组格式输出**，不要任何额外说明：
[
  {{"sentence": "正文中冲突的原句", "issue": "冲突点说明", "evidence": "依据原文或设定原文", "severity": "high"}}
]
severity 只能是 "high" / "medium" / "low"。
如果没有任何问题，输出空数组：[]"""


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
        for r in relationships[:20]:
            lines.append(f"- {r.get('person_a')} ↔ {r.get('person_b')}：{r.get('relation_type')}")

    if events:
        lines.append("\n# 关键事件")
        for ev in events[:20]:
            lines.append(f"- {ev.get('summary')}")

    return "\n".join(lines) if lines else "（暂无足够设定信息）"


async def load_world_state(novel_id: str) -> str:
    """聚合世界状态：实体 + 伏笔 + 事件 + 关系（一次加载，多章复用）。"""
    entities = await get_all_entities(novel_id)
    foreshadowing = await get_foreshadowing_list(novel_id)
    facts = await _load_chapter_facts(novel_id)

    events: list[dict] = []
    relationships: list[dict] = []
    for fact in facts:
        for ev in fact.events:
            events.append({"summary": ev.summary, "chapter": fact.chapter_id})
        for rel in fact.relationships:
            relationships.append({
                "person_a": rel.person_a,
                "person_b": rel.person_b,
                "relation_type": rel.relation_type,
            })

    return _format_world_state(entities, foreshadowing, events, relationships)


def _parse_findings(raw: str, chapter_text: str) -> list[dict]:
    if not raw:
        return []
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end < start:
        return []
    try:
        items = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []

    cleaned: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        sentence = str(it.get("sentence", "")).strip()
        issue = str(it.get("issue", "")).strip()
        evidence = str(it.get("evidence", "")).strip()
        severity = str(it.get("severity", "medium")).strip().lower()
        if severity not in ("high", "medium", "low"):
            severity = "medium"
        if not sentence or not issue:
            continue
        # 过滤幻觉：原句必须在正文里
        if re.sub(r"\s+", "", sentence) not in re.sub(r"\s+", "", chapter_text):
            continue
        finding = {"sentence": sentence, "issue": issue, "severity": severity}
        if evidence:
            finding["evidence"] = evidence
        cleaned.append(finding)
    return cleaned


async def check_chapter_consistency(
    chapter_text: str,
    world_state: str,
) -> list[dict]:
    """检查一章正文与已建立设定的矛盾。返回 [{sentence, issue, severity, evidence}]。

    world_state 由调用方用 load_world_state() 加载一次后复用（批量检查省 LLM）。
    """
    text = _strip_html(chapter_text)
    if not text or len(text) < MIN_CHECK_CHARS:
        return []
    if len(text) > MAX_CHAPTER_TEXT:
        text = text[:MAX_CHAPTER_TEXT]

    # 世界状态为空时仍要跑第二类检查（正文内部自相矛盾）
    if not world_state or world_state == "（暂无足够设定信息）":
        world_state = "（暂无足够设定信息——只检查正文内部自相矛盾，跳过设定对照）"

    llm = get_llm_client()
    prompt = _CHECK_PROMPT.format(chapter_text=text, world_state_text=world_state)
    result, _usage = await llm.generate(
        system="你是严谨的小说编辑。",
        prompt=prompt,
        temperature=0.1,
        max_tokens=2048,
        timeout=300,
    )
    return _parse_findings(result, text)
