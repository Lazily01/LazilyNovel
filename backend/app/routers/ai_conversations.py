"""AI 对话会话路由：按故事持久化的多轮对话。

产品设计：
- 会话属于某个故事（story_id），作者断断续续写作时对话跨天保留
- 「+新对话」= 新建会话（旧会话保留在列表中可回看）
- 会话标题由 AI 根据首条用户消息总结（异步，不阻塞回复）
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.exceptions import NotFound
from app.models.ai_conversation import AiConversation, AiMessage
from app.models.story import Story
from app.models.user import User
from app.services.text_model import complete_chat

logger = get_logger("routers.ai_conversations")

router = APIRouter(prefix="/api", tags=["ai-conversations"], dependencies=[Depends(get_current_user)])


# ─── Schema ─────────────────────────────────────────
class ConversationSummaryOut(BaseModel):
    id: int
    story_id: int
    title: str
    message_count: int = 0
    created_at: str
    updated_at: str


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    quote: str | None = None
    created_at: str


class ConversationDetailOut(BaseModel):
    id: int
    story_id: int
    title: str
    messages: list[MessageOut]


class ConversationCreateIn(BaseModel):
    title: str = "新对话"


class ChatSendIn(BaseModel):
    content: str = Field(..., min_length=1, max_length=20000)
    quote: str | None = Field(None, max_length=2000)
    chapter_context: str | None = Field(None, max_length=12000)


def _conv_out(c: AiConversation, message_count: int = 0) -> ConversationSummaryOut:
    return ConversationSummaryOut(
        id=c.id,
        story_id=c.story_id,
        title=c.title or "新对话",
        message_count=message_count,
        created_at=c.created_at.isoformat() if c.created_at else "",
        updated_at=c.updated_at.isoformat() if c.updated_at else "",
    )


def _msg_out(m: AiMessage) -> MessageOut:
    return MessageOut(
        id=m.id,
        role=m.role,
        content=m.content,
        quote=m.quote,
        created_at=m.created_at.isoformat() if m.created_at else "",
    )


# ─── 会话 CRUD ───────────────────────────────────────
@router.get("/stories/{story_id}/conversations", response_model=list[ConversationSummaryOut])
def list_conversations(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """故事的全部会话（按更新时间倒序）。"""
    convs = (
        db.query(AiConversation)
        .filter(AiConversation.story_id == story.id)
        .order_by(AiConversation.updated_at.desc())
        .limit(100)
        .all()
    )
    return [
        _conv_out(c, message_count=len(c.messages))
        for c in convs
    ]


@router.post("/stories/{story_id}/conversations", response_model=ConversationSummaryOut)
def create_conversation(
    body: ConversationCreateIn | None = None,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """新建会话（「+新对话」）。"""
    conv = AiConversation(
        user_id=user.id,
        story_id=story.id,
        title=(body.title if body and body.title else "新对话")[:100],
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return _conv_out(conv)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
def get_conversation(
    conversation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """会话详情（含全部消息）。"""
    conv = (
        db.query(AiConversation)
        .filter(AiConversation.id == conversation_id, AiConversation.user_id == user.id)
        .first()
    )
    if not conv:
        raise NotFound("对话不存在")
    return ConversationDetailOut(
        id=conv.id,
        story_id=conv.story_id,
        title=conv.title or "新对话",
        messages=[_msg_out(m) for m in conv.messages],
    )


@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """删除会话（级联删除消息）。"""
    conv = (
        db.query(AiConversation)
        .filter(AiConversation.id == conversation_id, AiConversation.user_id == user.id)
        .first()
    )
    if not conv:
        raise NotFound("对话不存在")
    db.delete(conv)
    db.commit()
    return {"ok": True}


# ─── 发消息（AI 回复 + 持久化） ──────────────────────
_TITLE_PROMPT = """请给下面这段对话起一个简短的标题（10 字以内，不要引号，不要标点结尾）。

用户说：{first_message}

标题："""


@router.post("/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: int,
    body: ChatSendIn,
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """发一条用户消息，保存到会话，AI 回复以 SSE 流式返回（打字机效果）。"""
    from app.routers._sse import sse_event, sse_response

    conv = (
        db.query(AiConversation)
        .filter(AiConversation.id == conversation_id, AiConversation.user_id == user.id)
        .first()
    )
    if not conv:
        raise NotFound("对话不存在")

    # 会话存在后才解析 LLM 配置（404 优先于配置错误）
    cfg = get_text_config(user=user, db=db)

    # 保存用户消息
    user_msg = AiMessage(
        conversation_id=conv.id,
        role="user",
        content=body.content,
        quote=body.quote,
    )
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)

    # 首条消息 → 异步生成标题（不阻塞回复）
    existing_count = db.query(AiMessage).filter(AiMessage.conversation_id == conv.id).count()
    is_first = existing_count <= 1
    if is_first and conv.title in ("", "新对话"):

        async def _summarize_title():
            try:
                raw = await complete_chat(
                    [{"role": "user", "content": _TITLE_PROMPT.format(first_message=body.content[:200])}],
                    cfg,
                    timeout=30,
                    max_tokens=30,
                )
                title = (raw or "").strip().strip('"').strip("「」").strip()
                if not title or len(title) > 30:
                    raise ValueError("标题生成无效")
            except Exception as exc:
                logger.debug("标题总结失败，用首条消息兜底: %s", exc)
                # 兜底：取首条消息前几个字作标题，保证可辨识
                title = body.content.strip().replace("\n", " ")[:8]
            if title:
                from app.core.database import SessionLocal
                with SessionLocal() as bg_db:
                    c = bg_db.get(AiConversation, conv.id)
                    if c:
                        c.title = title[:100]
                        bg_db.commit()

        asyncio.create_task(_summarize_title())

    # 构造 AI 对话历史：取更多（如 100 条）再压缩，保证长会话不丢关键信息
    raw_history = [
        {"role": m.role, "content": m.content}
        for m in db.query(AiMessage)
        .filter(AiMessage.conversation_id == conv.id)
        .order_by(AiMessage.created_at)
        .limit(100)
        .all()
    ]
    # 上下文压缩（三级降级：tool截断 → 轮次超限丢一半 → token超限压缩/丢一半）
    from app.services.context_compressor import compress_context
    history = compress_context(raw_history, {
        "max_turns": 30,
        "max_tokens": 60_000,
        "max_result_chars": 4_000,
    })

    conv_id = conv.id

    # 对话 agent：LLM 按需调用检索工具（角色/伏笔/事件/冲突），
    # 闲聊/写作类问题零图谱开销；过程通过事件流透明展示。
    from app.services.agent_base import create_agent, stream_agent
    from app.services.conversation_tools import CONVERSATION_TOOLS, _ConvDeps
    from app.services.conversation_summary import format_summary_for_prompt

    system_prompt = (
        "你是 LazilyNovel 写作工作台的 AI 助手，帮助作者讨论剧情、角色、设定和文笔。\n"
        "回答格式要求（重要）：\n"
        "1. 用 Markdown 结构化输出：需要时用 ### 小标题、- 列表、**加粗** 组织内容，让作者一眼看清结构；\n"
        "2. 回答结合小说创作场景：解释概念后，尽量给出「如何用到这部作品里」的具体建议和例子"
        "（如代入当前故事的设定/角色/情节举例，或给一段示范写法）；\n"
        "3. 内容要有信息量：像写作顾问一样展开，不要两三句打发；但也不要啰嗦凑字。\n"
        "其他要求：\n"
        "这是「对话」不是「创作」——除非作者明确要求，不要自顾自写大段小说正文。\n"
        "你可以调用工具：检索作品记忆（角色/伏笔/事件/冲突），或按章节号/关键词获取正文。"
        "当用户问到具体角色、伏笔、情节细节时，先调用工具获取事实再回答，不要凭空编造；"
        "当用户问某章写了什么、某个情节在哪一章时，用正文工具查原文。\n"
        "引用溯源：工具结果末尾会标注「（以上信息出自：第N章…）」。"
        "你在回答中引用这些信息时，在对应句末标注【第N章】让作者能核对出处；"
        "工具没查到的事实，明说不知道，不要编造。"
    )
    system_prompt += format_summary_for_prompt(conv.summary)
    if body.chapter_context:
        system_prompt += f"\n\n【作者正在写的章节正文（仅供参考）】\n{body.chapter_context}"
    if body.quote:
        system_prompt += f"\n\n【作者选中的引用片段】\n{body.quote}"

    agent = create_agent(
        cfg,
        instructions=system_prompt,
        tools=CONVERSATION_TOOLS,
        deps_type=_ConvDeps,
    )

    async def gen():
        async def client_disconnected() -> bool:
            return await request.is_disconnected() if request is not None else False

        if await client_disconnected():
            return
        yield sse_event("thinking", {"message": "正在思考…"})

        collected: list[str] = []
        try:
            async for ev in stream_agent(
                agent,
                body.content,
                deps=_ConvDeps(story_id=conv.story_id),
                history_text=_format_history_text(history),
                cancel_check=client_disconnected,
                request_limit=8,
            ):
                if ev["type"] == "tool_start":
                    name = ev.get("name", "")
                    yield sse_event(
                        "tool",
                        {"status": "start", "name": name,
                         "message": f"正在查阅{_tool_label(name)}…"},
                    )
                elif ev["type"] == "tool_result":
                    failed = ev.get("failed", False)
                    yield sse_event(
                        "tool",
                        {
                            "status": "failed" if failed else "done",
                            "name": ev.get("name", ""),
                            "message": "检索失败，AI 将基于现有信息回答"
                            if failed
                            else "",
                        },
                    )
                elif ev["type"] == "delta":
                    collected.append(ev.get("text", ""))
                    yield sse_event("delta", ev.get("text", ""))
                elif ev["type"] == "error":
                    yield sse_event("error", {"message": ev.get("message", "AI 回复失败")})
                    return
            # stream_agent 在检测到客户端断开后会正常结束生成器；这里必须
            # 再检查一次，避免把半截回复落库并发送 done。
            if await client_disconnected():
                return
        except asyncio.CancelledError:
            logger.debug("对话流被取消 conv=%s", conv_id)
            return
        except Exception as exc:
            logger.warning("对话生成失败 conv=%s: %s", conv_id, exc)
            yield sse_event("error", {"message": "AI 暂时无法回复，请稍后重试。"})
            return

        # 流结束：保存完整回复到会话
        reply = "".join(collected).strip()
        if not reply:
            reply = "（AI 没有返回内容）"
        from app.core.database import SessionLocal
        from app.utils.helpers import utc_now

        with SessionLocal() as save_db:
            conv_row = save_db.get(AiConversation, conv_id)
            if conv_row:
                save_db.add(AiMessage(
                    conversation_id=conv_id,
                    role="assistant",
                    content=reply,
                ))
                conv_row.updated_at = utc_now()
                save_db.commit()
        # 对话结论沉淀：后台把本轮「新确认的设定」追加到会话 summary（用户无感）
        # M29：必须在 yield done 之前 create_task，否则客户端收到 done 后断开连接，
        # 生成器被取消，_settle 永不执行，对话设定不会沉淀到 summary。
        async def _settle():
            from app.core.database import SessionLocal as _SL
            from app.services.conversation_summary import append_conversation_summary

            with _SL() as bg_db:
                recent = [
                    {"role": m.role, "content": m.content}
                    for m in bg_db.query(AiMessage)
                    .filter(AiMessage.conversation_id == conv_id)
                    .order_by(AiMessage.created_at.desc())
                    .limit(4)
                    .all()
                ][::-1]
            await append_conversation_summary(
                conversation_id=conv_id,
                recent_messages=recent,
                cfg=cfg,
            )

        asyncio.create_task(_settle())

        yield sse_event("done", {"message": reply})
    return sse_response(gen())


def _tool_label(name: str) -> str:
    return {
        "search_character": "角色",
        "search_foreshadowing": "伏笔",
        "search_events": "事件",
        "search_conflicts": "冲突",
        "search_chapter_content": "章节正文",
    }.get(name, "作品记忆")


def _format_history_text(history: list[dict]) -> str:
    """把压缩后的历史消息转成文本，拼进 prompt 延续多轮对话。

    history 已包含刚保存的当前用户消息（最后一条），prompt 又会传入当前消息，
    因此这里排除最后一条，避免重复。
    """
    prior = history[:-1]  # 去掉最后一条（= 当前用户消息）
    if not prior:
        return ""
    lines = ["## 之前的对话"]
    for m in prior:
        role = m.get("role", "user")
        content = str(m.get("content") or "")
        if not content:
            continue
        label = "用户" if role == "user" else "助手"
        lines.append(f"{label}：{content[:500]}")
    return "\n".join(lines)[:12000]
