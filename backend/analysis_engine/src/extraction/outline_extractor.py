"""从分析事实层生成剧情大纲树（拆书）。

输入：全书 events（每章高重要性事件摘要）
输出：大纲树（卷→章→要点），格式对齐主应用 Story.plots（id/text/order/parentId）
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
import re

from src.infra.llm_client import get_llm_client

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """你是一位资深文学编辑。根据提供的小说章节事件摘要，提炼全书剧情大纲。

要求：
1. 把章节归并为「卷」，每卷3-8字标题
2. 每卷必须给出章节范围 range（从事件摘要的章号推断，如"第1-28章"），相邻卷的范围连续不重叠
3. 每卷下列出章节要点（text 8-15字，一针见血）
4. 结构：卷是父节点，章要点是子节点
5. 只输出严格 JSON 数组，格式：
[{"text":"云岚婚约之变","range":"第1-28章","children":[{"text":"斗气测试，天才陨落"},{"text":"药老苏醒，戒指秘密"}]}]
6. 不要 markdown 代码块、不要额外说明
"""


def _build_chapter_event_digest(facts: list[dict], max_per_chapter: int = 2) -> list[str]:
    """每章取最重要的2条事件摘要，拼成章节级输入行。

    facts: 兼容两种格式——{chapter_id, fact:{...}} 或
    ChapterFact.model_dump()（{chapter_id, events}）。
    """
    lines: list[str] = []
    for row in facts:
        ch = row.get("chapter_id", 0)
        fact = row.get("fact") or row
        events = fact.get("events", []) or []
        # importance 排序：high > medium > low
        rank = {"high": 0, "medium": 1, "low": 2}
        events_sorted = sorted(events, key=lambda e: rank.get(e.get("importance", "medium"), 1))
        picked = events_sorted[:max_per_chapter]
        summaries = [e.get("summary", "").strip() for e in picked if e.get("summary")]
        if summaries:
            lines.append(f"第{ch}章：" + "；".join(summaries)[:120])
    return lines


def _parse_outline(raw: str) -> list[dict]:
    """解析 LLM 输出为大纲树 JSON。"""
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"大纲输出无 JSON 数组: {raw[:100]}")
    return json.loads(cleaned[start:end + 1])


async def generate_outline_from_facts(
    facts: list[dict],
    batch_size: int = 80,
) -> list[dict]:
    """从事实层生成大纲树。章节多时分批生成卷，再拼接。

    facts: analyzer_chapter_facts 的行（含 chapter_id/events）。
    返回: [{text, children:[{text}]}] 卷级大纲树。
    """
    llm = get_llm_client()
    digest = _build_chapter_event_digest(facts)

    if not digest:
        return []

    # 章节多时按批生成（每批一个 LLM 调用，避免输出截断）
    all_outline: list[dict] = []
    if len(digest) <= batch_size:
        batches = [digest]
    else:
        batches = [digest[i:i + batch_size] for i in range(0, len(digest), batch_size)]

    for bi, batch in enumerate(batches):
        # 卷号跨批连续：告诉 LLM 本批从第几卷开始编号（此前每批都从"第一卷"
        # 编号，3 批拼接出 3 个"第一卷"）
        start_vol = sum(1 for _ in all_outline) + 1
        user_prompt = (
            f"【章节事件摘要】（第 {bi + 1}/{len(batches)} 批）\n"
            + "\n".join(batch)
            + f"\n\n注意：本批卷号从「第{start_vol}卷」开始连续编号（不要从第一卷重新开始）。"
            + "\n请按上述要求输出本批章节的剧情大纲 JSON 数组。"
        )
        batch_outline: list[dict] = []
        for attempt in range(2):
            try:
                result, _usage = await llm.generate(
                    system=_SYSTEM_PROMPT,
                    prompt=user_prompt,
                    format=None,
                    temperature=0.1,
                    max_tokens=4096,
                    timeout=300,
                    num_ctx=None,
                )
                text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
                batch_outline = _parse_outline(text)
                break
            except Exception as e:
                logger.warning("大纲生成批次 %d 第 %d 次失败: %s", bi + 1, attempt + 1, e)
        all_outline.extend(batch_outline)

    # 后处理兜底：无论 LLM 是否听话，强制重编号（去"第X卷"前缀后按序重编）
    for idx, vol in enumerate(all_outline, 1):
        text = vol.get("text", "")
        text = re.sub(r"^第[一二三四五六七八九十百\d]+卷\s*", "", text)
        vol["text"] = f"第{idx}卷 {text}"

    return all_outline
