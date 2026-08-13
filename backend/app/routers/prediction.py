"""走向预测子路由：预测、推演、访谈、Agent 对话、本体生成。

从 prediction.py 拆分出，只负责 AI 推理类功能，图谱检索委托给 graph.py / novel_graph_service。
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from pydantic_ai import RunContext
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.models.chapter import Chapter
from app.models.story import Story
from app.schemas.graph import InterviewIn, ReactChatIn, SimulationIn
from app.services.prediction_service import generate_ontology, predict_fast, predict_story_direction
from app.services.simulation_service import simulate_characters
from app.services.interview_service import interview_character
from app.services.text_model import TextModelConfig

from ._prediction_helpers import resolve_world_snapshot

logger = get_logger("routers.prediction")

router = APIRouter(prefix="/api", tags=["prediction"], dependencies=[Depends(get_current_user)])


# ─── 走向预测（快速 / 深度两档） ───────────────────────


class PredictModeIn(BaseModel):
    mode: str = "fast"  # "fast" | "deep"


@router.post("/stories/{story_id}/predict")
async def predict(
    payload: PredictModeIn = PredictModeIn(),
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if payload.mode == "deep":
        # 深度模式：图谱 + ReACT 多轮
        chapters = (
            db.query(Chapter)
            .filter(Chapter.story_id == story.id)
            .limit(1)
            .all()
        )
        if not chapters:
            from app.exceptions import BadRequest
            raise BadRequest("没有章节内容可供预测")
        return await predict_story_direction(cfg, story_id=story.id)

    # 快速模式：读最近 5 章文本，一次 LLM 调用
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number.desc())
        .limit(5)
        .all()
    )
    if not chapters:
        from app.exceptions import BadRequest
        raise BadRequest("没有章节内容可供预测")

    # 拼接章节文本（每章截取前 2000 字）
    parts = []
    for ch in reversed(chapters):  # 按章节顺序
        text = re.sub(r"<[^>]+>", "", ch.novel_content or "")[:2000]
        if text.strip():
            title = ch.title or f"第{ch.chapter_number}章"
            parts.append(f"【{title}】\n{text}")

    if not parts:
        from app.exceptions import BadRequest
        raise BadRequest("章节内容为空，无法预测")

    chapters_text = "\n\n".join(parts)
    return await predict_fast(cfg, chapters_text, story_id=story.id)


# ─── 角色推演模拟 ──────────────────────────────────────


@router.post("/stories/{story_id}/simulate")
async def simulate(
    payload: SimulationIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """角色推演模拟：让角色自主决策，碰撞产生情节。"""
    snapshot = await resolve_world_snapshot(story.id)
    return await simulate_characters(snapshot, payload.scenario, cfg, story_id=story.id)


# ─── 角色访谈 ──────────────────────────────────────────


@router.post("/stories/{story_id}/interview")
async def interview(
    payload: InterviewIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """角色访谈：LLM 扮演角色回答问题。

    chat_history 不在 InterviewIn schema 里（接口设计单轮，多轮场景用 agent_chat）。
    """
    snapshot = await resolve_world_snapshot(story.id)
    return await interview_character(
        payload.character_name, payload.question, snapshot, cfg,
        story_id=story.id, chat_history=[],
    )


# ─── 本体自动生成 ──────────────────────────────────────


@router.post("/stories/{story_id}/generate-ontology")
async def generate_ontology_endpoint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """根据小说类型自动生成知识图谱本体定义。"""
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .limit(3)
        .all()
    )
    summaries = []
    for ch in chapters:
        content = re.sub(r"<[^>]+>", "", ch.novel_content or "")[:1000]
        if content:
            summaries.append(f"【{ch.title or f'第{ch.chapter_number}章'}】{content}")

    return await generate_ontology(
        genre=story.genre or "",
        era=story.era or "",
        description=story.description or "",
        content_summary="\n\n".join(summaries),
        cfg=cfg,
    )


# ─── ReACT Agent 对话 ──────────────────────────────────


class _AgentChatDeps(BaseModel):
    """agent-chat 工具依赖：故事 ID + 世界状态文本。"""

    story_id: int
    world_text: str


async def _chat_insight_forge(ctx: RunContext[_AgentChatDeps], query: str) -> str:
    """深度洞察检索：把问题分解为多个子问题，从角色/情节/结构多维度检索。"""
    try:
        from app.services.insight_forge import insight_forge
        result = await insight_forge(ctx.deps.story_id, query, context=ctx.deps.world_text[:500])
        return result.to_text()[:1500]
    except Exception as exc:
        logger.warning("agent-chat insight_forge 失败: %s", exc)
        return "（深度检索失败）"


async def _chat_graph_search(ctx: RunContext[_AgentChatDeps], query: str) -> str:
    """关键词检索：在作品记忆（角色/关系/伏笔/事件）中查找与 query 相关的事实。"""
    try:
        from app.services.novel_graph_service import search_graph
        raw = await search_graph(ctx.deps.story_id, query, num_results=10)
        facts = [e.get("fact", "") for e in raw.get("edges", []) if e.get("fact")]
        nodes = [n.get("name", "") for n in raw.get("nodes", [])[:5]]
        parts = []
        if nodes:
            parts.append("涉及实体：" + "、".join(nodes))
        if facts:
            parts.append("事实：")
            parts.extend(f"- {f}" for f in facts[:10])
        return "\n".join(parts)[:1500] or "未找到相关事实"
    except Exception as exc:
        logger.warning("agent-chat search_graph 失败: %s", exc)
        return "（图谱检索失败）"


@router.post("/stories/{story_id}/agent-chat")
async def agent_chat(
    payload: ReactChatIn,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """与 Agent 对话——pydantic-ai 原生工具循环，Agent 自主检索图谱回答。"""
    message = payload.message
    chat_history = payload.chat_history

    # 获取世界状态（失败时降级为空）
    world_text = ""
    try:
        from app.services.novel_graph_service import get_graphiti, get_story_world_state
        from app.services.prediction_service import _format_world_state, _world_state_to_snapshot

        graphiti_check = await get_graphiti()
        if graphiti_check is not None:
            world_state = await get_story_world_state(story.id)
            if world_state.get("characters"):
                snapshot = _world_state_to_snapshot(world_state)
                world_text = _format_world_state(snapshot)
    except Exception:
        logger.debug("图谱上下文补充失败，继续执行", exc_info=True)

    # 组装多轮历史：取更多（50条）再压缩，长对话不丢关键信息
    from app.services.context_compressor import compress_context

    compressed_history = compress_context(
        [{"role": h.get("role", "user"), "content": str(h.get("content", ""))}
         for h in chat_history if h.get("content")],
        {"max_turns": 20, "max_tokens": 40_000},
    )
    history_text = ""
    for h in compressed_history[-20:]:
        role = h.get("role", "user")
        content = h.get("content", "")
        history_text += f"{'用户' if role == 'user' else '助手'}：{content}\n"

    from app.services.agent_base import create_agent, run_agent

    agent = create_agent(
        cfg,
        instructions=(
            "你是一位小说分析助手，可以调用检索工具来回答用户的问题。\n"
            "工具会返回作品记忆中的事实（角色/关系/伏笔/事件）。\n"
            "回答要求（借鉴 MiroFish ReportAgent 的严谨性约束）：\n"
            "1. 回答前先调用工具获取事实——涉及角色/情节/伏笔的问题，"
            "至少调用 1 次工具再回答，不要凭空作答；\n"
            "2. 禁止编造：只能基于工具返回的原文和世界状态回答，"
            "不能编造不存在的角色、情节或数据；\n"
            "3. 信息不足时明确说明「图谱中暂无相关信息」，不要脑补；\n"
            "4. 引用图谱事实时，在句末标注【图谱】。"
        ),
        tools=[_chat_insight_forge, _chat_graph_search],
        deps_type=_AgentChatDeps,
    )

    deps = _AgentChatDeps(story_id=story.id, world_text=world_text[:3000])
    prompt = (
        f"## 当前小说的世界状态\n{world_text[:3000] or '暂无作品记忆数据'}\n\n"
        f"## 对话历史\n{history_text or '（无）'}\n\n"
        f"用户的问题：{message}"
    )

    result = await run_agent(agent, prompt, deps=deps)
    reply = result.output if isinstance(result.output, str) and result.output else "无法生成回复"

    # 把工具观察汇总为 sources（前端展示引用）
    sources = "\n".join(
        f"- {s.observation[:150]}" for s in result.react_trace if s.observation
    )[:500]
    return {"response": reply, "sources": sources}
