"""总概页数据：从事实层生成一本书的完整拆解报告。

- summary：全书剧情概述（一段可读文字）
- volumes：每卷论述 + 技法标注（爽点/钩子/情绪/伏笔）
- skeleton：结构骨架（复用 L2 分卷大纲）
- style：文风画像（复用主应用 style_service）

缓存于 analyzer_app_settings（overview_{novel_id}）。
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
import re

from src.infra.llm_client import get_llm_client

logger = logging.getLogger(__name__)

_OVERVIEW_PROMPT = """你是一位资深网文编辑兼书评人。根据提供的章节事件摘要与分卷大纲，生成这本书的完整拆解报告。

输出严格 JSON（无 markdown、无说明），格式：
{
  "summary": "全书剧情概述（150-250字，一段可读文字，讲清主角、主线、核心冲突，不剧透大结局）",
  "volumes": [
    {
      "name": "卷名",
      "range": "第X-Y章",
      "summary": "本卷论述（100-180字，讲清本卷发生了什么、主角有什么变化）",
      "techniques": {
        "爽点": ["爽点标注1（事件+类型+为什么爽）", "爽点标注2"],
        "钩子": "章末钩子类型统计与代表例",
        "情绪": "本卷情绪曲线（如：压抑→爆发→舒缓）",
        "伏笔": ["伏笔1（埋于第X章，回收于第Y章）", "伏笔2"]
      }
    }
  ]
}

技法标注要求：
- 爽点：网文爽点类型（打脸/升级/装逼/收获/逆袭/身份揭晓），每卷2-4条，指出事件与类型
- 钩子：本卷常见的章末悬念类型
- 情绪：本卷整体情绪起伏走势
- 伏笔：本卷埋下/回收的伏笔及章节位置

严格规则：
- volumes 的卷划分必须与「分卷大纲」完全一致（卷名、顺序、数量都不能变，不得自创卷划分）
- range 为每卷覆盖的章节范围，从事件摘要的章号推断
"""


def _build_event_digest(facts: list[dict], max_per_chapter: int = 2) -> str:
    """每章取最重要的2条事件摘要，按章拼输入。

    facts: ChapterFact.model_dump() 列表（chapter_id=章号，events 在顶层）。
    """
    rank = {"high": 0, "medium": 1, "low": 2}
    lines: list[str] = []
    for row in facts:
        ch = row.get("chapter_id", 0)
        fact = row.get("fact") or row
        events = sorted(
            fact.get("events", []) or [],
            key=lambda e: rank.get(e.get("importance", "medium"), 1),
        )[:max_per_chapter]
        summaries = [e.get("summary", "").strip() for e in events if e.get("summary")]
        if summaries:
            lines.append(f"第{ch}章：" + "；".join(summaries)[:100])
    return "\n".join(lines)


def _parse_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end <= start:
        raise ValueError(f"输出无 JSON: {text[:100]}")
    return json.loads(t[start:end + 1])


async def generate_overview(
    facts: list[dict],
    l2_outline: list[dict],
    batch_size: int = 80,
) -> dict:
    """生成总概拆解报告。

    卷论述按 L2 卷的 range 精确对齐：每批=一个卷，prompt 只给该卷的
    章节事件，输出该卷的论述（一对一，无重复无遗漏）。
    L2 无 range 时退化为按固定章数分批。
    """
    llm = get_llm_client()
    digest = _build_event_digest(facts)
    if not digest:
        return {"summary": "", "volumes": [], "skeleton": l2_outline, "style": {}}

    def _range_of(vol: dict) -> tuple[int, int] | None:
        m = re.search(r"第\s*(\d+)\s*[-~—]\s*(\d+)\s*章", vol.get("range", "") or "")
        if m:
            return int(m.group(1)), int(m.group(2))
        return None

    # L2 骨架文本（帮 LLM 对齐卷划分）
    l2_lines = []
    for vi, vol in enumerate(l2_outline or [], 1):
        l2_lines.append(f"第{vi}卷 {vol.get('text', '')}：" + "、".join(
            c.get("text", "") for c in vol.get("children", []) or []
        ))
    l2_text = "\n".join(l2_lines)

    chapters = [row.get("chapter_id", 0) for row in facts]
    total_chapters = max(chapters) if chapters else 0
    facts_by_ch: dict[int, dict] = {row.get("chapter_id", 0): row for row in facts}

    # 按 L2 卷 range 分批
    vol_batches: list[tuple[dict, list[dict]]] = []
    for vol in l2_outline or []:
        r = _range_of(vol)
        if r is None:
            continue
        start, end = r
        batch_facts = [
            facts_by_ch[ch] for ch in range(start, end + 1) if ch in facts_by_ch
        ]
        vol_batches.append((vol, batch_facts))

    if not vol_batches:
        # L2 无 range：退化为固定章数分批
        batches = [facts[i:i + batch_size] for i in range(0, len(facts), batch_size)]
        vol_batches = [(None, b) for b in batches]

    volumes: list[dict] = []
    summary = ""
    total_batches = len(vol_batches)
    for bi, (vol, batch_facts) in enumerate(vol_batches):
        if not batch_facts:
            continue
        b_digest = _build_event_digest(batch_facts)
        first_ch = batch_facts[0].get("chapter_id", 0)
        last_ch = batch_facts[-1].get("chapter_id", 0)
        vol_hint = ""
        if vol is not None:
            vol_hint = (
                f"本批对应【{vol.get('text', '')}】（第{first_ch}-{last_ch}章）。"
                f"只输出这一个卷的论述，卷名与大纲一致，range 为第{first_ch}-{last_ch}章。"
            )
        part = None
        for attempt in range(2):
            try:
                result, _ = await llm.generate(
                    system=_OVERVIEW_PROMPT,
                    prompt=(
                        f"本书共 {total_chapters} 章（第 {bi + 1}/{total_batches} 批）。\n\n"
                        f"【分卷大纲】\n{l2_text}\n\n"
                        f"【本批章节事件摘要】\n{b_digest}\n\n"
                        f"{vol_hint}\nsummary 可留空。"
                    ),
                    format=None, temperature=0.1, max_tokens=12000, timeout=600, num_ctx=None,
                )
                part = _parse_json(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
                break
            except Exception as e:
                logger.warning("总概批次 %d 第 %d 次失败: %s", bi + 1, attempt + 1, e)
        if part:
            if part.get("summary"):
                summary = part["summary"]
            volumes.extend(part.get("volumes", []))

    # 后处理：修复相邻卷 range 重叠/包含（LLM 偶发）
    cleaned_volumes: list[dict] = []
    for vol in volumes:
        cur_r = _range_of(vol)
        if not cleaned_volumes:
            cleaned_volumes.append(vol)
            continue
        prev_r = _range_of(cleaned_volumes[-1])
        if prev_r and cur_r:
            if cur_r[1] <= prev_r[1]:
                # 当前卷被上一卷完全包含 → 丢弃（LLM 重复输出）
                continue
            if cur_r[0] <= prev_r[1]:
                vol["range"] = f"第{prev_r[1] + 1}-{cur_r[1]}章"
        cleaned_volumes.append(vol)
    volumes = cleaned_volumes

    report = {"summary": summary, "volumes": volumes}

    report["skeleton"] = l2_outline
    return report
