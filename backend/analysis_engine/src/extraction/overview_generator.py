"""总概页数据：从事实层生成一本书的完整拆解报告。

- summary：全书剧情概述（一段可读文字）
- volumes：每卷论述 + 技法标注（爽点/钩子/情绪/伏笔）
- skeleton：结构骨架（复用 L2 分卷大纲）
- style：文风画像（复用主应用 style_service）

缓存于 analyzer_app_settings（overview_{novel_id}）。
"""

from __future__ import annotations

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
    """生成总概拆解报告。章节多时按批生成卷论述再拼接。"""
    llm = get_llm_client()
    digest = _build_event_digest(facts)
    if not digest:
        return {"summary": "", "volumes": [], "skeleton": l2_outline, "style": {}}

    # L2 骨架文本（帮 LLM 对齐卷划分）
    l2_lines = []
    for vi, vol in enumerate(l2_outline or [], 1):
        l2_lines.append(f"第{vi}卷 {vol.get('text', '')}：" + "、".join(
            c.get("text", "") for c in vol.get("children", []) or []
        ))
    l2_text = "\n".join(l2_lines)

    chapters = [row.get("chapter_id", 0) for row in facts]
    total_chapters = max(chapters) if chapters else 0

    if len(facts) <= batch_size:
        result, _ = await llm.generate(
            system=_OVERVIEW_PROMPT,
            prompt=(
                f"本书共 {total_chapters} 章。\n\n"
                f"【分卷大纲】\n{l2_text}\n\n"
                f"【章节事件摘要】\n{digest}\n\n请输出拆解报告 JSON。"
            ),
            format=None, temperature=0.1, max_tokens=12000, timeout=600, num_ctx=None,
        )
        report = _parse_json(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
    else:
        # 分批：每批生成该批章节的卷论述；JSON 解析失败重试一次
        batches = [facts[i:i + batch_size] for i in range(0, len(facts), batch_size)]
        volumes: list[dict] = []
        summary = ""
        for bi, batch in enumerate(batches):
            b_digest = _build_event_digest(batch)
            first_ch = batch[0].get("chapter_id", 0)
            last_ch = batch[-1].get("chapter_id", 0)
            part = None
            for attempt in range(2):
                try:
                    result, _ = await llm.generate(
                        system=_OVERVIEW_PROMPT,
                        prompt=(
                            f"本书第 {first_ch}-{last_ch} 章（第 {bi + 1}/{len(batches)} 批）。\n\n"
                            f"【分卷大纲（本批相关部分）】\n{l2_text}\n\n"
                            f"【章节事件摘要】\n{b_digest}\n\n请输出拆解报告 JSON（summary 可留空）。"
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
        report = {"summary": summary, "volumes": volumes}

    report["skeleton"] = l2_outline
    return report
