"""走向预测子路由：预测、推演、访谈、Agent 对话、本体生成。

从 prediction.py 拆分出，只负责 AI 推理类功能，图谱检索委托给 graph.py / novel_graph_service。
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_db, get_owned_story, get_text_config
from app.models.chapter import Chapter
from app.models.story import Story
from app.services.prediction_service import generate_ontology, predict_story_direction
from app.services.simulation_service import simulate_characters
from app.services.interview_service import interview_character
from app.services.text_model import TextModelConfig

from ._prediction_helpers import resolve_world_snapshot

logger = get_logger("routers.prediction")

router = APIRouter(prefix="/api", tags=["prediction"])


# ─── 走向预测（ReACT 模式） ───────────────────────────


@router.post("/stories/{story_id}/predict")
async def predict(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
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


# ─── 角色推演模拟 ──────────────────────────────────────


@router.post("/stories/{story_id}/simulate")
async def simulate(
    request: Request,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """角色推演模拟：让角色自主决策，碰撞产生情节。"""
    body = await request.json()
    scenario = body.get("scenario", "")
    if not scenario:
        from app.exceptions import BadRequest
        raise BadRequest("scenario 不能为空，请描述推演情境")

    snapshot = await resolve_world_snapshot(story.id)
    return await simulate_characters(snapshot, scenario, cfg, story_id=story.id)


# ─── 角色访谈 ──────────────────────────────────────────


@router.post("/stories/{story_id}/interview")
async def interview(
    request: Request,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """角色访谈：LLM 扮演角色回答问题。"""
    body = await request.json()
    character_name = body.get("character_name", "")
    question = body.get("question", "")
    if not character_name or not question:
        from app.exceptions import BadRequest
        raise BadRequest("character_name 和 question 不能为空")

    snapshot = await resolve_world_snapshot(story.id)

    chat_history = body.get("chat_history", [])
    return await interview_character(
        character_name, question, snapshot, cfg,
        story_id=story.id, chat_history=chat_history,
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


_AGENT_CHAT_PROMPT = """你是一位小说分析助手，可以自主调用知识图谱检索工具来回答用户的问题。

当前小说的世界状态：
{world_state}

你可以使用以下工具：
1. insight_forge — 深度洞察检索，把问题分解为多维度子问题后检索
2. panorama_search — 广度搜索，获取全貌视图
3. search — 简单关键词检索

用户可能会问你关于角色、关系、伏笔、情节走向等问题。
请基于图谱中的事实回答，不要编造。如果信息不足，说明"图谱中暂无相关信息"。"""


@router.post("/stories/{story_id}/agent-chat")
async def agent_chat(
    request: Request,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """与 ReACT Agent 对话——Agent 自动检索图谱回答问题。"""
    body = await request.json()
    message = body.get("message", "")
    chat_history = body.get("chat_history", [])
    if not message:
        from app.exceptions import BadRequest
        raise BadRequest("message 不能为空")

    # 获取世界状态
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
        pass

    # 用 InsightForge 检索相关信息
    from app.services.insight_forge import insight_forge
    from app.services.novel_graph_service import search_graph
    from app.services.text_model import complete_chat

    research = ""
    try:
        result = await insight_forge(story.id, message, context=world_text[:500])
        research = result.to_text()
    except Exception:
        try:
            raw = await search_graph(story.id, message, num_results=10)
            facts = [e.get("fact", "") for e in raw.get("edges", []) if e.get("fact")]
            research = "检索到的事实：\n" + "\n".join(f"- {f}" for f in facts[:10])
        except Exception:
            research = "图谱检索失败，基于已有信息回答"

    messages = [
        {
            "role": "system",
            "content": _AGENT_CHAT_PROMPT.format(
                world_state=world_text[:3000] or "暂无图谱数据"
            ),
        },
    ]
    for h in chat_history[-10:]:
        messages.append(h)
    messages.append({
        "role": "user",
        "content": f"我的问题：{message}\n\n图谱检索结果：\n{research[:3000]}",
    })

    reply = await complete_chat(messages, cfg, timeout=60, max_tokens=2048)
    return {"response": reply or "无法生成回复", "sources": research[:500] if research else ""}
