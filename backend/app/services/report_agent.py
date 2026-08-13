"""ReACT分析报告Agent。

从prediction_service.py拆分出，负责：规划大纲→逐章检索+生成→总结。
基于 pydantic-ai V2：大纲规划走结构化输出（不再手写 JSON 解析）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.core.logging import get_logger
from app.exceptions import UpstreamError
from app.services.agent_base import ReactStep
from app.services.prediction_service import (
    _format_world_state,
    _world_state_to_snapshot,
)
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.report_agent")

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


class _ReportPlan(BaseModel):
    """报告大纲的结构化输出。"""

    title: str = Field(description="报告标题")
    summary: str = Field(description="一句话概括核心发现")
    sections: list[dict] = Field(description='章节数组，每项含 "title" 和 "description"')

    @property
    def section_plans(self) -> list[dict]:
        return self.sections or []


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
    """报告Agent：规划大纲（结构化）→ 逐章检索+生成 → 总结。"""
    # ── Step 0: 获取世界状态（必须依赖作品记忆） ──
    from app.services.novel_graph_service import get_graphiti, get_story_world_state
    from app.exceptions import BadRequest

    if story_id is None:
        raise BadRequest("生成分析报告需要关联故事ID")

    graphiti = await get_graphiti()
    if graphiti is None:
        raise BadRequest("作品记忆服务不可用，请先确认已同步作品记忆")

    world_state = await get_story_world_state(story_id)
    if not world_state.get("characters"):
        raise BadRequest('作品记忆暂无数据，请先点击「同步作品记忆」')

    snapshot = _world_state_to_snapshot(world_state)
    world_text = _format_world_state(snapshot)
    trace: list[ReactStep] = []

    # ── Step 1: 规划大纲（pydantic-ai 结构化输出，替代手写 JSON 解析） ──
    from app.services.agent_base import create_agent, run_agent

    plan_agent = create_agent(
        cfg,
        instructions=(
            "你是一位资深小说分析专家，正在规划一份小说分析报告的大纲。\n"
            "设计 2-4 个章节的报告结构，每个章节聚焦一个核心分析维度。\n"
            "要求：章节之间逻辑连贯不重复；每个章节有独特分析角度；章节标题有吸引力。"
        ),
        output_type=_ReportPlan,
    )
    plan_result = await run_agent(
        plan_agent,
        f"## 小说世界状态\n{world_text}\n\n请规划分析报告的大纲。",
    )
    plan: _ReportPlan = plan_result.output or _ReportPlan()
    if not plan.section_plans:
        raise UpstreamError("报告大纲为空")

    report_title = plan.title or "小说分析报告"
    report_summary = plan.summary or ""
    sections_plan = plan.section_plans

    # ── Step 2: 逐章节检索+生成 ──
    sections: list[ReportSection] = []
    for idx, sec in enumerate(sections_plan):
        sec_title = sec.get("title", f"第{idx+1}章")
        sec_desc = sec.get("description", "")

        research_material = await _research_section(story_id, sec_title, sec_desc, world_text, trace)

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
