"""AI 对话会话路由：按故事持久化的多轮对话。

产品设计：
- 会话属于某个故事（story_id），作者断断续续写作时对话跨天保留
- 「+新对话」= 新建会话（旧会话保留在列表中可回看）
- 会话标题由 AI 根据首条用户消息总结（异步，不阻塞回复）
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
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


@router.post("/conversations/{conversation_id}/messages", response_model=MessageOut)
async def send_message(
    conversation_id: int,
    body: ChatSendIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """发一条用户消息，保存到会话，并返回 AI 回复（同步等待）。"""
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
        import asyncio

        async def _summarize_title():
            try:
                raw = await complete_chat(
                    [{"role": "user", "content": _TITLE_PROMPT.format(first_message=body.content[:200])}],
                    cfg,
                    timeout=30,
                    max_tokens=30,
                )
                title = (raw or "").strip().strip('"').strip("「」").strip()
                if title and len(title) <= 30:
                    from app.core.database import SessionLocal
                    with SessionLocal() as bg_db:
                        c = bg_db.get(AiConversation, conv.id)
                        if c:
                            c.title = title[:100]
                            bg_db.commit()
            except Exception as exc:
                logger.debug("标题总结失败: %s", exc)

        asyncio.create_task(_summarize_title())

    # 构造 AI 对话历史（含引用）
    history = [
        {"role": m.role, "content": m.content}
        for m in db.query(AiMessage)
        .filter(AiMessage.conversation_id == conv.id)
        .order_by(AiMessage.created_at)
        .limit(20)
        .all()
    ]
    system_prompt = (
        "你是 LazilyNovel 写作工作台的 AI 助手，帮助作者讨论剧情、角色、设定和文笔。\n"
        "回答简洁、具体、有用。作者引用了正文片段时要明确回应那段内容。\n"
        "这是「对话」不是「创作」——不要自顾自写大段小说正文，除非作者明确要求。"
    )
    if body.chapter_context:
        system_prompt += f"\n\n【作者正在写的章节正文（仅供参考）】\n{body.chapter_context}"
    if body.quote:
        system_prompt += f"\n\n【作者选中的引用片段】\n{body.quote}"

    reply = await complete_chat(history, cfg, timeout=120, max_tokens=2048)

    assistant_msg = AiMessage(
        conversation_id=conv.id,
        role="assistant",
        content=reply or "（AI 没有返回内容）",
    )
    db.add(assistant_msg)
    # 刷新会话更新时间（onupdate 只在列被赋值时触发）
    from app.utils.helpers import utc_now
    conv.updated_at = utc_now()
    db.commit()
    db.refresh(assistant_msg)
    return _msg_out(assistant_msg)
