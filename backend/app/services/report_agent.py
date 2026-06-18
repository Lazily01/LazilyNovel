"""ReACT分析报告Agent。

从prediction_service.py拆分出，负责：规划大纲→逐章检索+生成→总结。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.logging import get_logger
from app.exceptions import UpstreamError
from app.services.prediction_service import (
    ReactStep, WorldSnapshot, _extract_json, _format_world_state,
    _world_state_to_snapshot,
)
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.report_agent")

_REPORT_PLAN_PROMPT = """你是一位资深小说分析专家，正在规划一份小说分析报告的大纲。

## 小说世界状态
{world_state}

请根据以上信息，设计2-4个章节的报告结构。每个章节聚焦一个核心分析维度。

严格输出 JSON：
{{
  "title": "报告标题",
  "summary": "一句话概括核心发现",
  "sections": [
    {{
      "title": "章节标题",
      "description": "这个章节要分析什么，需要检索什么信息"
    }}
  ]
}}

要求：
- 章节之间逻辑连贯，不要重复
- 每个章节必须有独特的分析角度
- 章节标题要有吸引力"""

_REPORT_SECTION_PROMPT = """你是一位资深小说分析专家，正在撰写分析报告的一个章节。

报告标题: {report_title}
报告摘要: {report_summary}
当前章节: {section_title}

## 已检索到的素材
{research_material}

## 撰写要求

1. 所有分析必须基于检索到的事实，不要凭空编造
2. 大量引用原文事实，用 > 格式引用
3. 使用**粗体**代替子标题，不要用 # 标题语法
4. 200-500字，精炼有深度
5. 不要重复其他章节的内容

直接输出正文内容，不要任何标题。"""

_REPORT_FINAL_PROMPT = """你是一位资深小说分析专家，正在为一份分析报告撰写总结。

报告标题: {report_title}
报告摘要: {report_summary}
各章节要点:
{section_summaries}

请输出 100-200 字的总结，提炼核心发现和给作者的建议。"""


@dataclass
class ReportSection:
    title: str
    content: str = ""


@dataclass
class AnalysisReport:
    title: str
    summary: str
    sections: list[ReportSection] = field(default_factory=list)
    conclusion: str = ""
    react_trace: list[ReactStep] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "summary": self.summary,
            "sections": [{"title": s.title, "content": s.content} for s in self.sections],
            "conclusion": self.conclusion,
            "react_trace": [
                {"thought": s.thought, "action": s.action, "observation": s.observation}
                for s in self.react_trace
            ],
        }

    def to_markdown(self) -> str:
        parts = [f"# {self.title}\n", f"> {self.summary}\n"]
        for s in self.sections:
            parts.append(f"## {s.title}\n\n{s.content}\n")
        parts.append(f"## 总结\n\n{self.conclusion}\n")
        return "\n".join(parts)


async def generate_analysis_report(
    cfg: TextModelConfig,
    *,
    story_id: int | None = None,
) -> AnalysisReport:
    """ReACT报告Agent：规划大纲→逐章检索+生成→总结。"""
    # ── Step 0: 获取世界状态（必须依赖知识图谱） ──
    from app.services.novel_graph_service import get_graphiti, get_story_world_state
    from app.exceptions import BadRequest

    if story_id is None:
        raise BadRequest("生成分析报告需要关联故事ID")

    graphiti = await get_graphiti()
    if graphiti is None:
        raise BadRequest("知识图谱服务不可用，请先确认 Neo4j 已启动并构建知识图谱")

    world_state = await get_story_world_state(story_id)
    if not world_state.get("characters"):
        raise BadRequest('知识图谱暂无数据，请先点击"构建图谱"按钮')

    snapshot = _world_state_to_snapshot(world_state)

    world_text = _format_world_state(snapshot)
    trace: list[ReactStep] = []

    # ── Step 1: 规划大纲 ──
    plan_messages = [
        {"role": "system", "content": _REPORT_PLAN_PROMPT.format(world_state=world_text)},
        {"role": "user", "content": "请规划分析报告的大纲。"},
    ]
    raw = await complete_chat(plan_messages, cfg, timeout=60, max_tokens=2048)
    if not raw:
        raise UpstreamError("报告大纲规划返回空内容")
    plan = _extract_json(raw)

    report_title = plan.get("title", "小说分析报告")
    report_summary = plan.get("summary", "")
    sections_plan = plan.get("sections", [])
    if not sections_plan:
        raise UpstreamError("报告大纲为空")

    # ── Step 2: 逐章节检索+生成 ──
    sections: list[ReportSection] = []
    for idx, sec in enumerate(sections_plan):
        sec_title = sec.get("title", f"第{idx+1}章")
        sec_desc = sec.get("description", "")

        # 用 InsightForge / Panorama 检索素材
        research_material = _research_section(story_id, sec_title, sec_desc, world_text, trace)

        sec_messages = [
            {"role": "system", "content": _REPORT_SECTION_PROMPT.format(
                report_title=report_title, report_summary=report_summary,
                section_title=sec_title, research_material=research_material[:4000],
            )},
            {"role": "user", "content": f"请撰写章节「{sec_title}」的正文。"},
        ]
        sec_raw = await complete_chat(sec_messages, cfg, timeout=120, max_tokens=2048)
        sections.append(ReportSection(title=sec_title, content=sec_raw.strip() if sec_raw else "（生成失败）"))

    # ── Step 3: 总结 ──
    section_summaries = "\n".join(f"- {s.title}: {s.content[:100]}…" for s in sections)
    conclusion_messages = [
        {"role": "system", "content": _REPORT_FINAL_PROMPT.format(
            report_title=report_title, report_summary=report_summary,
            section_summaries=section_summaries,
        )},
        {"role": "user", "content": "请撰写报告总结。"},
    ]
    conclusion_raw = await complete_chat(conclusion_messages, cfg, timeout=60, max_tokens=1024)

    return AnalysisReport(
        title=report_title, summary=report_summary,
        sections=sections, conclusion=conclusion_raw.strip() if conclusion_raw else "",
        react_trace=trace,
    )


async def _research_section(
    story_id: int | None,
    sec_title: str,
    sec_desc: str,
    world_text: str,
    trace: list[ReactStep],
) -> str:
    """检索章节素材：先深度后广度，信息不足时多轮补充。"""
    if story_id is None:
        return "暂无额外检索素材，基于世界状态生成"

    try:
        from app.services.insight_forge import insight_forge, panorama_search
        result = await insight_forge(story_id, f"{sec_title} {sec_desc}", context=world_text[:500])
        trace.append(ReactStep(
            thought=f"为章节「{sec_title}」检索素材（第1轮）",
            action=f"insight_forge({sec_title})",
            observation=f"获取 {result.total_facts} 条事实, {result.total_entities} 个实体",
        ))

        research_material = result.to_text()

        # 条件追加第2轮
        if result.total_facts < 3:
            from app.services.novel_graph_service import search_graph
            follow_up_query = f"{sec_title} {sec_desc} 详细背景 角色动机"
            try:
                pan_result = await panorama_search(story_id, follow_up_query, num_results=20)
                pan_facts = pan_result.get("active_facts", [])
                if pan_facts:
                    research_material += "\n\n### 第2轮补充检索\n"
                    for i, f in enumerate(pan_facts[:10], 1):
                        research_material += f"{i}. {f}\n"
                    trace.append(ReactStep(
                        thought=f"第1轮仅{result.total_facts}条事实，追加广度检索",
                        action=f"panorama_search({follow_up_query})",
                        observation=f"补充获取 {len(pan_facts)} 条事实",
                    ))
            except Exception as e:
                logger.warning("第2轮补充检索失败: %s", e)

        return research_material
    except Exception as e:
        logger.warning("章节素材检索失败: %s", e)
        return "检索失败，基于已有信息生成"
