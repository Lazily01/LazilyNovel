"""AI 对话会话路由：按故事持久化的多轮对话。

产品设计：
- 会话属于某个故事（story_id），作者断断续续写作时对话跨天保留
- 「+新对话」= 新建会话（旧会话保留在列表中可回看）
- 会话标题由 AI 根据首条用户消息总结（异步，不阻塞回复）
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.background import spawn
from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_story
from app.exceptions import Conflict, NotFound
from app.models.ai_conversation import AiConversation, AiMessage
from app.models.conversation_turn import ConversationTurn
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User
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
    endpoint_id: int | None = Field(None, gt=0)
    chapter_number: int | None = Field(None, gt=0)
    content: str = Field(..., min_length=1, max_length=20000)
    quote: str | None = Field(None, max_length=2000)
    chapter_context: str | None = Field(None, max_length=12000)


def _usage_scope_for_chat(story_id: int, message: str, db: Session):
    """Charge multi-chapter/read-only chat to the story, not an arbitrary first chapter."""
    from app.services.usage_tracker import UsageScope

    chapters = {int(number) for number in re.findall(r"第\s*(\d+)\s*[章集]", message)}
    chapter_number = next(iter(chapters)) if len(chapters) == 1 else None
    if not chapters and any(phrase in message for phrase in ("下一章", "下一集", "继续写", "再写一章")):
        if not any(phrase in message for phrase in ("只读", "不改", "不要写入")):
            last = (
                db.query(Chapter.chapter_number)
                .filter(Chapter.story_id == story_id)
                .order_by(Chapter.chapter_number.desc())
                .first()
            )
            chapter_number = (last[0] + 1) if last else 1
    return UsageScope(story_id=story_id, chapter_number=chapter_number, purpose="chat")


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
    messages = [_msg_out(m) for m in conv.messages]
    latest = (
        db.query(ConversationTurn)
        .filter_by(conversation_id=conv.id, user_id=user.id)
        .order_by(ConversationTurn.id.desc())
        .first()
    )
    # 进程被 kill 时生成器的消息收尾不会运行。轮次账本仍可查，给旧页面
    # 合成一条只读提示；不伪造模型回复，也不在 GET 中写库。
    # ponytail: AiMessage 暂无 turn_id，只能处理最新一轮；后续若要精确关联
    # 每轮消息，应在数据模型加 turn_id，而不是按时间猜历史消息。
    if latest and latest.status == "interrupted" and (
        not messages
        or messages[-1].role != "assistant"
        or "本轮对话已中断" not in messages[-1].content
    ):
        notice = _interrupted_reply([latest.reply] if latest.reply else [])
        if not messages or messages[-1].role == "assistant":
            notice = f"上次请求：{latest.content[:100]}\n\n{notice}"
        messages.append(MessageOut(
            id=-latest.id,
            role="assistant",
            content=notice,
            created_at=latest.updated_at.isoformat(),
        ))
    return ConversationDetailOut(
        id=conv.id,
        story_id=conv.story_id,
        title=conv.title or "新对话",
        messages=messages,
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
    if db.query(ConversationTurn.id).filter(
        ConversationTurn.conversation_id == conversation_id,
        ConversationTurn.status.in_(("pending", "running")),
    ).first():
        raise Conflict("此对话仍在生成，请先停止任务，再删除对话")
    db.delete(conv)
    db.commit()
    return {"ok": True}


# ─── 发消息（AI 回复 + 持久化） ────────────────────
# 事件循环内所有 DB 调用统一走 asyncio.to_thread + 短生命周期 session：
# SSE 生成器与后台任务中不得直接持有 Session（同步驱动会阻塞事件循环）。


def _find_chapter_id(story_id: int, chapter_number: int) -> int | None:
    """查章节 ID（线程池执行）。"""
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        ch = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == story_id,
                Chapter.chapter_number == chapter_number,
            )
            .first()
        )
        return ch.id if ch else None


def _save_assistant_message(conversation_id: int, reply: str) -> None:
    """流结束后落库助手消息（线程池执行）。"""
    from app.core.database import SessionLocal
    from app.utils.helpers import utc_now

    with SessionLocal() as db:
        conv_row = db.get(AiConversation, conversation_id)
        if conv_row:
            db.add(AiMessage(conversation_id=conversation_id, role="assistant", content=reply))
            conv_row.updated_at = utc_now()
            db.commit()


def _interrupted_reply(collected: list[str]) -> str:
    """断线时保留已输出内容，并明确提示工具可能已经写入。"""
    partial = "".join(collected).strip()
    notice = "（本轮对话已中断。章节可能已写入，请先查看章节；若未入库，再重新发起。）"
    return f"{partial}\n\n{notice}" if partial else notice


def _set_conversation_title(conversation_id: int, title: str) -> None:
    """后台总结完标题后写回（线程池执行）。"""
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        c = db.get(AiConversation, conversation_id)
        if c:
            c.title = title[:100]
            db.commit()


def _fetch_recent_messages(conversation_id: int, limit: int = 4) -> list[dict]:
    """取最近 N 条消息用于对话总结（线程池执行）。"""
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        return [
            {"role": m.role, "content": m.content}
            for m in db.query(AiMessage)
            .filter(AiMessage.conversation_id == conversation_id)
            .order_by(AiMessage.created_at.desc())
            .limit(limit)
            .all()
        ][::-1]


_TITLE_PROMPT = """请给下面这段对话起一个简短的标题（10 字以内，不要引号，不要标点结尾）。

用户说：{first_message}

标题："""


@router.post("/conversations/{conversation_id}/messages")
async def send_message_route(
    conversation_id: int,
    body: ChatSendIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Retired direct SSE route; external writes must use idempotent turns."""
    conv = db.query(AiConversation.id).filter(
        AiConversation.id == conversation_id,
        AiConversation.user_id == user.id,
    ).first()
    if conv is None:
        raise NotFound("对话不存在")
    raise Conflict("直接发送接口已停用，请通过对话轮次接口发送")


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

    # 会话存在后才解析 LLM 配置（404 优先于配置错误）。
    # 任务路由：对话编排用 agent 槽位；写作工具按各自槽位分发（cfg_map）。
    from app.deps import build_task_config_map, get_text_config_for_task
    from app.models.task_model import TASK_AGENT

    cfg = get_text_config_for_task(user, db, task=TASK_AGENT, endpoint_id=body.endpoint_id)
    cfg_map = build_task_config_map(user, db)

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
            from app.services.usage_tracker import UsageScope, usage_scope_ctx

            token = usage_scope_ctx.set(
                UsageScope(story_id=conv.story_id, purpose="conversation_title")
            )
            try:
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
                    await asyncio.to_thread(_set_conversation_title, conv.id, title)
            finally:
                usage_scope_ctx.reset(token)

        spawn(_summarize_title(), name="summarize-title")

    # 构造 AI 对话历史：取最近 100 条再压缩，保证长会话不丢关键信息。
    # 注意：必须按时间倒序取（最近的在最后），否则 limit(100) 拿到的是最旧 100 条。
    rows = (
        db.query(AiMessage)
        .filter(AiMessage.conversation_id == conv.id)
        .order_by(AiMessage.created_at.desc())
        .limit(100)
        .all()
    )
    raw_history = [
        {"role": m.role, "content": m.content}
        for m in reversed(rows)
    ]
    # 上下文压缩（三级降级：tool截断 → 轮次超限丢一半 → token超限压缩/丢一半）
    from app.services.context_compressor import compress_context
    history = compress_context(raw_history, {
        "max_turns": 30,
        "max_tokens": 60_000,
        "max_result_chars": 4_000,
    })

    conv_id = conv.id

    # 对话 agent：既是写作顾问，也能直接创作——通过工具读记忆/大纲/正文，
    # 用 create_chapter / append_to_chapter 把写好的正文落库到作品。
    from app.services.agent_base import (
        create_agent,
        merge_event_streams,
        stream_agent,
    )
    from app.services.conversation_tools import _ConvDeps
    from app.services.conversation_turns import current_turn_id
    from app.services.conversation_summary import format_summary_for_prompt

    system_prompt = (
        "你是懒人写作工作台的 AI 助手，既帮作者讨论剧情、角色、设定和文笔，"
        "也能直接替作者写正文（新章节、续写、补写、重写）。\n"
        "回答格式要求（重要）：\n"
        "1. 用 Markdown 结构化输出：需要时用 ### 小标题、- 列表、**加粗** 组织内容，让作者一眼看清结构；\n"
        "2. 回答结合小说创作场景：解释概念后，尽量给出「如何用到这部作品里」的具体建议和例子"
        "（如代入当前故事的设定/角色/情节举例，或给一段示范写法）；\n"
        "3. 内容要有信息量：像写作顾问一样展开，不要两三句打发；但也不要啰嗦凑字。\n"
        "其他要求：\n"
        "当作者要求写正文时，**一步到位**：\n"
        "a. 直接调 write_chapter(chapter_number) —— 它内部按固定流水线完成全过程："
        "组装上下文（大纲章纲/在场角色/人物状态锚点/未收伏笔/上一章结尾）→ 生成节拍规划 → "
        "写正文 → 机械自检与自动修订 → 关键章一致性检查 → 落库 → 后台抽取事实。"
        "**你不需要预先调任何工具**（get_story_outline / search_character / search_world_state / "
        "search_chapter_content / plan_chapter 都不必调）；"
        "唯一例外：你不确定该写第几章时，读一次 get_story_outline；\n"
        "b. 写某章正文：调用 write_chapter(chapter_number) 工具——它会用专业写作引擎严格按大纲的"
        "章名+剧情概要生成正文并写入该章。你自己不要在对话里写正文，只负责调度和汇报；\n"
        "c. 大纲之外的新章（大纲已全部写完，作者还要继续）：用 create_chapter 建章后再 write_chapter 写正文；\n"
        "d. 小段续写/补写已有章：用 append_to_chapter；整体重写已有章：先完整读取正文并取得版本，"
        "再用 rewrite_chapter 落库，不能用 write_chapter 绕过版本校验；\n"
        "e. 写章工具的回执只证明已落库及质检结果，不包含最终正文。写完后只确认章号、"
        "章名、回执字数和未达标项；不要根据章纲、节拍卡或写前记忆推测正文实际写了什么、"
        "埋了哪些伏笔。只有作者明确要本章内容摘要时，才先用 search_chapter_content 读取"
        "入库正文再概述；不要重复粘贴正文。大纲末章已落库不等于终章剧情已兑现，"
        "未经原文核实必须报告『故事闭环待核』，不得宣称真相已揭、伏笔已收或故事闭环。"
        "回复结尾可提示「回复『继续』即可写下一章」。\n"
        "e2. **连写多章**（作者说「再写两章」「连写三章」「一路写下去」）：逐章调 write_chapter，"
        "章与章之间**不要重复取料**（大纲/角色/状态在写章工具内部已自带），"
        "每章写完只在回复里一行带过。若作者明确说「写10章」这类数量，批量执行器会直接"
        "从当前进度顺序推进，单轮上限 10 章，失败章会停住并保留断点，不会跳过失败章。\n"
        "f. **自检已内置**：write_chapter 内部已跑机械检查（字数/模具句/感官密度，零 LLM）"
        "与关键章（第 1、5、10…章）的一致性检查，结果随工具返回、你如实转述即可。"
        "其中章纲词面覆盖、钩子等启发式信号只是待复核线索，不等于正文确实缺失；"
        "未经阅读最终正文，不得解释为剧情未写足或建议据此修改。"
        "**不要主动调 check_chapter** —— 只有作者明确说「检查一下」「自检」时才调。\n"
        "自检时额外核对该章架构（比用词更影响读者判断）："
        "结尾不能是「主角成长→选择→和解」式收束；叙述不得点题/说教；"
        "不能每处转折都被前文注定（允许一处留白）；情绪不能全是身体反应。\n"
        "f2. 作者对某章提出修改意见、或你判断确需打磨时（同一章最多 2 轮，禁止无限重写烧 token）：\n"
        "- 问题少且偏风格/用词/局部逻辑：调 revise_chapter(chapter_number, feedback) 基于上稿增量打磨，"
        "feedback 写具体问题清单（如「去掉模具句；第3段情绪不够狠」），不要整章重写；\n"
        "- 问题多或结构性问题：先用 search_chapter_content 完整读取该章，再调 "
        "rewrite_chapter(chapter_number, content, base_version) 写入整章修订稿；不得仅在聊天里贴草稿。\n"
        "- 打磨/重写后再调 check_chapter 复检一次；复检仍有残留问题就如实报告，交作者决定。\n"
        "g. 商业验收 check_appeal 只在作者明确要求时调用（「验收」「看爽点」）；"
        "报告里出现「文风漂移警告」时原样转述给作者。\n"
        "h. 长篇节奏：每写完 5 章（第 5、10、15…章后）调用 update_progress(summary) 更新创作进度，"
        "summary 用事实性要点写：已完成章数、最近剧情停点、人物状态（位置/伤势/资源/关系/已知信息）、"
        "能力状态（解锁/限制/代价）、伏笔账本（埋设/推进/回收）、续写入口（下一章标题/场景/必须承接的动作与物件）；"
        "写下一章前进度锚点会自动注入，照续写入口写，不重复交代已写内容。\n"
        "角色出场纪律（重要）：\n"
        "- 角色必须按大纲/节拍表的计划逐章登场，渐次揭示，不得第一章就把全书角色（尤其大反派）全部写出；\n"
        "- 向 write_chapter 传 guidance 时，只提本章出场的角色；未登场角色不要出现在 guidance 里；\n"
        "- 你在对话中介绍角色时，也只介绍已经登场或本章将要登场的角色，不要剧透未出场角色；\n"
        "- 作者明确要求某角色提前出场时，以作者要求为准。\n"
        "作者反馈固化（重要）：\n"
        "- 作者对某个角色提出修正意见（性格、说话习惯、称呼、行为模式等）时，主动调用 "
        "update_character_trait(character_name, trait_text) 固化为长期设定，并在回复中说「已记录」；\n"
        "- 角色名要写作品内实际的名字，trait_text 用一句人话概括作者的意见；\n"
        "- 作者只是闲聊评价（不是修正意见）时不要固化，避免误记。\n"
        "作者改稿意见处理（重要）：\n"
        "- 作者对已写章节提修改意见（「太素了」「再狠一点」「节奏慢」「这段删掉」）时，"
        "优先调 revise_chapter(chapter_number, feedback) 基于上稿增量打磨，保留剧情结构；\n"
        "- 只有作者明确要求「整体重写/重写这章」时才用 write_chapter 或 rewrite_chapter；\n"
        "- 修改完成后简述改了什么，并如实说明是否过了自检。\n"
        "作者说「继续」「继续写」「写下一章」「生成第N章」时：先调 get_story_outline 找到当前未写的最小章节号，"
        "再用 write_chapter 写它；如果作者指定了章节号就写指定的那一章。\n"
        "写作落库规则（重要）：\n"
        "- 正式写作（结果要存进作品）必须调用写工具；\n"
        "- 临时内容（片段试写、脑洞推演、剧情设想、示范举例、对话小样）直接用文本回复，不要调用落库工具；\n"
        "- 拿不准作者是否要存稿时，先反问一句（如「要正式写入章节，还是先当草稿看？」），不要擅自落库。\n"
        "作者只是在讨论、没有要求写正文时，你是顾问——不要自作主张写大段正文。\n"
        "检索与引用：当用户问到具体角色、伏笔、情节细节时，先调用工具获取事实再回答，不要凭空编造；"
        "当用户问某章写了什么、某个情节在哪一章时，用正文工具查原文。\n"
        "引用溯源：工具结果末尾会标注「（以上信息出自：第N章…）」。"
        "你在回答中引用这些信息时，在对应句末标注【第N章】让作者能核对出处；"
        "工具没查到的事实，明说不知道，不要编造。"
    )
    system_prompt += format_summary_for_prompt(conv.summary)
    # 世界记忆注入：按用户消息从图谱语义检索相关角色/伏笔/事件（双层降级+超时保护），
    # 让对话 agent 天然带着作品记忆回答，而不是全靠临时调工具。
    try:
        from app.services.memory_inject import build_memory_injection

        memory_text = await build_memory_injection(
            body.content, conv.story_id, chapter_end=body.chapter_number,
        )
        if memory_text:
            system_prompt += memory_text
    except Exception as exc:
        # 记忆注入是提示词增强，失败不阻塞回复
        logger.warning("记忆注入失败 conv=%s: %s", conv.id, exc)
    # 文体感知：把作品类型作为最核心的元信息注入——AI 回答（节奏/篇幅/写法建议）
    # 与写作工具行为都基于它。短剧额外注入剧本写作约定。
    is_script_story = False
    try:
        from shared.models.story import Story as _StoryModel

        _story_row = db.get(_StoryModel, conv.story_id)
        if _story_row is not None:
            length_type = _story_row.length_type or "long"
            is_script_story = length_type == "script"
            type_label = {
                "long": "长篇小说", "short": "短篇小说", "script": "短剧（竖屏微短剧）",
            }.get(length_type, "长篇小说")
            unit = "集" if is_script_story else "章"
            system_prompt += (
                f"\n\n【作品类型（最重要）】本作品是{type_label}，章节单位是「{unit}」。"
                f"所有写作建议、节奏规划、篇幅控制都要按{type_label}的规律来："
                f"回答时用「第N{unit}」表述。"
            )
    except Exception as exc:
        # 文体感知是提示词增强，失败不阻塞回复
        logger.warning("文体感知注入失败 conv=%s: %s", conv.id, exc)
    # 每章目标字数（故事圣经 word_count）：AI 无论走写引擎还是直接落库都要遵守，
    # 防止对话直写（create_chapter）绕开写引擎的字数约束写出超长章节。
    # 短剧按分钟不按字数，跳过。
    if not is_script_story:
        try:
            from app.models.analysis_result import AnalysisResult as _AR

            _bible = (
                db.query(_AR)
                .filter(_AR.story_id == conv.story_id, _AR.analysis_type == "story_bible")
                .order_by(_AR.id.desc())
                .first()
            )
            if _bible is not None:
                _b = json.loads(_bible.payload or "{}")
                _wc = _b.get("word_count")
                if isinstance(_wc, (int, float)) and _wc > 0:
                    system_prompt += (
                        f"\n\n【每章字数（硬要求）】本作品每章目标 {int(_wc)} 字（允许 {max(int(_wc) - 200, 1)}~{int(_wc) + 200} 字）。"
                        f"任何写入作品的正文章节——包括用 create_chapter 直接落库——"
                        f"都必须控制在此范围内，禁止超长或过短。"
                    )
        except Exception as exc:
            # 字数约束是提示词增强，失败不阻塞回复
            logger.warning("每章字数注入失败 conv=%s: %s", conv.id, exc)
    # 防编造注入（重要）：把作品在册角色全名单+未收伏笔钉进系统提示。
    # 无论模型走不走检索工具，设定都在眼前——写正文时无法"不知道"已有设定，
    # 从源头杜绝凭空编造新角色/新设定（如苏明远事件）。
    try:
        from app.services import memory_facts

        roster_parts: list[str] = []
        world = await memory_facts.get_story_world_state(
            conv.story_id, chapter_end=body.chapter_number, include_planned_foreshadowing=False,
        )
        characters = world.get("characters") or []
        if characters:
            names = [
                f"{str(c.get('name') or '').strip()}{('（' + str(c.get('summary') or '').strip()[:30] + '）') if c.get('summary') else ''}"
                for c in characters[:30]
                if str(c.get("name") or "").strip()
            ]
            if names:
                roster_parts.append("在册角色：" + "、".join(names))
        fs = world.get("foreshadowing") or []
        if fs:
            # latest_status 是机器值（pending/paid_off/dropped），不是中文标签；
            # 过滤必须用机器值，否则已回收/已废弃的伏笔会被当「未收」注入，
            # 诱导 AI 重复回收。
            open_fs = [f for f in fs if str(f.get("latest_status") or "") not in ("paid_off", "dropped")]
            if open_fs[:10]:
                roster_parts.append(
                    "未收伏笔：" + "；".join(
                        f"{str(f.get('name') or '')}（{str(f.get('summary') or '')[:40]}）"
                        for f in open_fs[:10]
                    )
                )
        if roster_parts:
            system_prompt += (
                "\n\n【作品设定总览（防编造纪律）】\n" + "\n".join(roster_parts)
                + "\n写作纪律：以上是当前检索范围内已确认的在册角色与未收伏笔。写正文时：\n"
                "- 只允许使用在册角色；需要引入新角色时必须先在回复中向作者说明并征得同意，禁止自行创造；\n"
                "- 已有角色的人名、身份、关系不得更改或另起别名；\n"
                "- 未收伏笔不得遗忘：该回收时回收，不能凭空丢弃或另造设定。"
            )
    except Exception as exc:
        # 角色名册是提示词增强，失败不阻塞回复
        logger.warning("角色名册注入失败 conv=%s: %s", conv.id, exc)
    if is_script_story:
        system_prompt += (
            "\n【短剧写作约定】\n"
            "a. 作者说「写第N集/继续」时，直接调 write_chapter(N)——它会用剧本引擎"
            "按大纲该集三栏+爽点写出节拍流剧本（场次行/△动作/台词），并自动过剧本质量门；\n"
            "b. 不要调 plan_chapter：短剧大纲五件套已有每集梗概/钩子/悬念与爽点表，无需现场规划节拍卡；\n"
            "c. 不要调 check_chapter/check_appeal（那是小说自检）：写完后如实转述剧本质量门结果即可；\n"
            "d. 汇报时说「第N集」而非「第N章」；结尾提示「回复『继续』即可写下一集」。\n"
        )
    if body.chapter_context:
        system_prompt += (
            "\n\n【编辑器自动附带的当前章节快照（仅供参考）】\n"
            "这不是作者在本轮消息里粘贴的原文，也不能证明已保存到数据库；"
            "需要逐字核对入库正文时，必须用 search_chapter_content 读取，"
            "未读到的章节须如实标明。\n"
            f"{body.chapter_context}"
        )
    if body.quote:
        system_prompt += f"\n\n【作者选中的引用片段】\n{body.quote}"

    # 用量归属（2026-09-22）：在**请求入口**声明本章归属 —— 工具内部设置
    # contextvar 在 agent/HTTP 链路里传不到 LLM 调用所在的任务（实测归属为 None，
    # 写作链路 89/95 章没有成本归属的根因之一）。入口设置后，本轮所有调用
    # （agent 决策 + 写章 + 修订 + 检查）都归到这一章头上。
    from app.services.usage_tracker import UsageScope, usage_scope_ctx

    try:
        scope = _usage_scope_for_chat(conv.story_id, body.content, db)
    except Exception:  # noqa: BLE001 章号识别失败仍保留作品级费用归属
        scope = UsageScope(story_id=conv.story_id, purpose="chat")
    usage_scope_ctx.set(scope)

    from app.services.conversation_tools import tools_for_message
    from app.services.conversation_tools.write_through import (
        parse_write_through_count,
        parse_write_through_target,
        stream_write_through,
    )

    through_target = parse_write_through_target(body.content)
    through_count = parse_write_through_count(body.content)

    agent = create_agent(
        cfg,
        instructions=system_prompt,
        tools=tools_for_message(body.content),
        deps_type=_ConvDeps,
        # 写整章正文（3000+ 字）需要更大的单次输出上限
        max_tokens=8192,
    )

    async def gen():
        async def client_disconnected() -> bool:
            return await request.is_disconnected() if request is not None else False

        if await client_disconnected():
            await asyncio.to_thread(_save_assistant_message, conv_id, _interrupted_reply([]))
            return

        t0 = time.monotonic()
        collected: list[str] = []
        used_tools: list[str] = []
        wrote_ok = False  # 本轮是否有写入工具成功落库（仅成功才抑制兑底保存提示）
        write_receipts: list[str] = []
        # 写引擎流式进度通道：write_chapter 边生成边把增量放进队列，
        # 由 progress_events 转成 chapter_delta 事件与 agent 事件交织输出。
        progress_q: asyncio.Queue[str] = asyncio.Queue()

        async def agent_events():
            nonlocal wrote_ok
            emitted_drafts: set[int] = set()
            try:
                deps = _ConvDeps(
                    story_id=conv.story_id,
                    chapter_end=body.chapter_number,
                    user_id=user.id,
                    turn_id=current_turn_id.get(),
                    cfg=cfg,
                    cfg_map=cfg_map,
                    progress=progress_q.put_nowait,
                    user_message=body.content,
                    fact_sync_every=1,
                )
                events = (
                    stream_write_through(deps, through_target, count=through_count)
                    if through_target is not None or through_count is not None else stream_agent(
                        agent,
                        body.content,
                        deps=deps,
                        history_text=_format_history_text(history),
                        cancel_check=client_disconnected,
                        # 普通 agent 写作链路可多调几次工具，但写章数仍受守卫限制。
                        request_limit=16,
                    )
                )
                async for ev in events:
                    if ev["type"] == "tool_start":
                        name = ev.get("name", "")
                        used_tools.append(name)
                        payload: dict = {
                            "status": "start",
                            "name": name,
                            # 批量续跑会带「第 i/N 章」进度；普通 agent 用默认文案
                            "message": str(
                                ev.get("message")
                                or _tool_start_message(name, script=is_script_story)
                            ),
                        }
                        # 写作工具附带目标章节号（前端据此显示"正在撰写第N章"）
                        m = re.search(
                            r"chapter_number[\"']?\s*[:=]\s*(\d+)",
                            ev.get("args", ""),
                        )
                        if m:
                            payload["chapter_number"] = int(m.group(1))
                        yield {"event": "tool", "data": payload}
                    elif ev["type"] == "tool_result":
                        failed = ev.get("failed", False)
                        name = ev.get("name", "")
                        content = str(ev.get("content", ""))
                        author_content = _strip_agent_receipt_guards(content)
                        # 写入成功判定：写工具失败时现在会抛异常（框架标记 failed），
                        # 结构化判断，不再猜成功文案。
                        if name in _WRITE_TOOL_ACTIONS:
                            wrote_ok |= not failed
                            if author_content:
                                write_receipts.append(author_content)
                        payload = {
                            "status": "failed" if failed else "done",
                            "name": name,
                            # 失败时把真实错误传给前端；成功只展示清理掉内部指令后的首行确认信息。
                            "message": (
                                content.splitlines()[0][:120]
                                if content.splitlines() and content.splitlines()[0].strip()
                                else "工具执行失败，AI 将尝试其他方式"
                            )
                            if failed
                            else (
                                author_content.splitlines()[0][:120]
                                if author_content.splitlines()
                                else ""
                            ),
                        }
                        if failed and name in _WRITE_TOOL_ACTIONS:
                            for number, draft_text in deps.turn_retained_drafts.items():
                                if number not in emitted_drafts:
                                    reason = deps.turn_draft_reasons.get(number) or f"第{number}章生成稿未写入正文，已保留可恢复草稿。"
                                    payload["draft"] = {"chapter_number": number, "text": draft_text, "reason": reason}
                                    payload["message"] = reason[:120]
                                    emitted_drafts.add(number)
                                    break
                        # 检测类工具（自检/验收）：完整报告直接给前端渲染成「朱批·检测报告」卡片，
                        # 不依赖 agent 转述（agent 回复失败时作者也能看到检测结果）
                        if not failed and name in ("check_chapter", "check_appeal"):
                            payload["report"] = content[:4000]
                        # 写作工具落库成功：附带目标章节信息，前端据此刷新目录/当前编辑器
                        # （小说工具回报「第N章」，剧本工具回报「第N集」，都要能解析）
                        if not failed and name in _WRITE_TOOL_ACTIONS:
                            m = re.search(r"第(\d+)[章节集]", content)
                            if m:
                                payload["action"] = _WRITE_TOOL_ACTIONS[name]
                                payload["chapter_number"] = int(m.group(1))
                                ch_id = await asyncio.to_thread(
                                    _find_chapter_id, conv.story_id, payload["chapter_number"]
                                )
                                if ch_id is not None:
                                    payload["chapter_id"] = ch_id
                        yield {"event": "tool", "data": payload}
                        if payload.get("draft"):
                            # 通用工具包装可能把业务拒绝改成服务异常。质量门已有
                            # 确切回执时直接收尾，避免模型误报没生成并自动再扣一次。
                            reply = payload["draft"]["reason"]
                            collected.append(reply)
                            yield {"event": "delta", "data": reply}
                            await events.aclose()
                            return
                    elif ev["type"] == "delta":
                        collected.append(ev.get("text", ""))
                        yield {"event": "delta", "data": ev.get("text", "")}
                    elif ev["type"] == "error":
                        yield {"event": "error", "data": {"message": ev.get("message", "AI 回复失败")}}
                        return
                # stream_agent 在检测到客户端断开后会正常结束生成器；这里必须
                # 再检查一次，避免把半截回复落库并发送 done。
                if await client_disconnected():
                    yield {"abort": True}
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("对话生成失败 conv=%s: %s", conv_id, exc)
                yield {"event": "error", "data": {"message": "AI 暂时无法回复，请稍后重试。"}}

        async def progress_events():
            while True:
                chunk = await progress_q.get()
                yield {"event": "chapter_delta", "data": {"text": chunk}}

        # 合并两个事件流：agent 事件与写引擎流式增量（写章节时文字实时流出）。
        # 并发细节（终止竞态/任务重建挂死）封装在 agent_base.merge_event_streams，有单测覆盖。
        aborted = False
        try:
            # thinking 已发出后也可能立刻关页，必须与后续事件受同一取消处理保护。
            yield sse_event("thinking", {"message": "正在思考…"})
            async for item in merge_event_streams(agent_events(), progress_events()):
                if item.get("abort"):
                    aborted = True
                    break
                yield sse_event(item["event"], item["data"])
        except (asyncio.CancelledError, GeneratorExit):
            # 客户端断开（含用户点「停止」）有两种终止方式：任务被取消
            # （CancelledError）或 SSE 响应被 aclose（GeneratorExit）。
            # 都到不了 agent_events 的 abort 分支；这里同步落库已生成的
            # 半截回复和中断说明（不能 await：取消路径上不允许挂起）。
            logger.debug("对话流被终止 conv=%s", conv_id)
            _save_assistant_message(conv_id, _interrupted_reply(collected))
            raise

        if aborted:
            # 客户端断开/主动停止：即使工具尚未输出文本，也保留中断状态。
            await asyncio.to_thread(
                _save_assistant_message, conv_id, _interrupted_reply(collected)
            )
            return

        # 流结束：保存完整回复到会话
        reply = "".join(collected).strip()
        if wrote_ok and write_receipts:
            # The write tool knows the committed result and pending sync.
            # A model's planned plot or closing guesses are not a receipt.
            reply = "\n\n".join(write_receipts)
            if through_target is not None or through_count is not None:
                # 批量续跑的收尾（失败章 / 章纲缺口 / 从第几章继续）不能被回执覆盖，
                # 否则作者看不到断点在哪。
                summary = "".join(collected).strip()
                if summary:
                    reply = f"{reply}\n\n{summary}"
        if not reply:
            # 工具调用完成后模型未生成收尾文本（如用完请求预算）：
            # 本轮有成功落库时给一句兜底总结，而不是"没有返回内容"。
            if wrote_ok:
                reply = "本轮任务已完成（正文已写入作品），详见上方工具过程。"
            else:
                reply = "（AI 没有返回内容）"
        await asyncio.to_thread(_save_assistant_message, conv_id, reply)
        # 对话结论沉淀：后台把本轮「新确认的设定」追加到会话 summary（用户无感）
        # M29：必须在 yield done 之前 create_task，否则客户端收到 done 后断开连接，
        # 生成器被取消，_settle 永不执行，对话设定不会沉淀到 summary。
        async def _settle():
            from app.services.conversation_summary import append_conversation_summary

            recent = await asyncio.to_thread(_fetch_recent_messages, conv_id)
            await append_conversation_summary(
                conversation_id=conv_id,
                recent_messages=recent,
                cfg=cfg,
            )

        spawn(_settle(), name="conversation-settle")

        # 写作兜底：本轮用户有写作意图、回复像是正文，但没有成功落库
        # （正文直接写在聊天里，或写入工具调用失败）→ 前端提示可保存。轻量提示，不拦截。
        suggest_save = _should_suggest_save(body.content, reply, wrote_ok)
        logger.info(
            "conv turn done conv=%s story=%s tools=%s wrote_ok=%s suggest_save=%s reply_chars=%d elapsed=%.1fs",
            conv_id,
            conv.story_id,
            used_tools,
            wrote_ok,
            suggest_save,
            len(reply),
            time.monotonic() - t0,
        )
        yield sse_event("done", {"message": reply, "suggest_save": suggest_save})
    return sse_response(gen())


def _tool_label(name: str) -> str:
    return {
        "search_character": "角色",
        "search_world_state": "世界状态",
        "search_chapter_content": "章节正文",
        "get_story_outline": "大纲",
        "plan_chapter": "章节规划",
        "write_chapter": "章节正文",
        "create_chapter": "新章节",
        "append_to_chapter": "章节正文",
        "rewrite_chapter": "重写章节",
        "check_chapter": "一致性检查",
        "check_appeal": "商业验收",
        "revise_chapter": "章节修订",
        "update_character_trait": "角色设定",
        "update_progress": "进度汇总",
    }.get(name, "作品记忆")


_WRITE_TOOL_ACTIONS = {
    "create_chapter": "create",
    "append_to_chapter": "append",
    "rewrite_chapter": "rewrite",
    "write_chapter": "fill",
    "revise_chapter": "revise",
}

# 用户表达写作意图的关键词（触发兜底保存提示）
_WRITE_INTENT_KEYWORDS = (
    "写下一章", "下一章", "续写", "新章节", "新增章节", "写成章节", "保存这段",
    "开新章", "写一章", "帮我写一章", "写第", "请写", "帮我写", "继续写", "接着写",
    "写正文", "写这段",
)
# 回复中出现这些标记视为临时内容，不触发保存提示
_DRAFT_MARKERS = ("草稿", "示例", "示范", "仅供参考", "脑洞", "试写")


_NON_PROSE_REPLY_PREFIXES = (
    "写入失败", "抱歉", "这次没有", "当前我没有", "我无法", "很抱歉",
    "未能完成", "没有写入", "本次没有",
)
_NON_PROSE_REPLY_MARKERS = ("未落库", "可选的下一步", "你倾向哪种", "write_chapter", "chapter_number")


def _should_suggest_save(user_input: str, reply: str, wrote_ok: bool) -> bool:
    """判断是否提示「内容未保存」：有写作意图 + 长正文回复 + 本轮未成功落库。

    只兜底「模型把正文直接写进聊天」的情况；模型写给作者的失败说明、操作建议、
    Markdown 列表分析绝不能被当成正文草稿入库。
    """
    if wrote_ok:
        return False
    text = (reply or "").strip()
    if len(text) <= 300:
        return False
    if not any(k in user_input for k in _WRITE_INTENT_KEYWORDS):
        return False
    if any(m in text for m in _DRAFT_MARKERS):
        return False
    if text.startswith(_NON_PROSE_REPLY_PREFIXES) or any(m in text for m in _NON_PROSE_REPLY_MARKERS):
        return False
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    md_lines = sum(1 for ln in lines if re.match(r"^(?:#{1,6}\s|[-*•]\s|\d+[.、)]\s|\*\*|>)", ln))
    if lines and md_lines / len(lines) > 0.2:
        return False
    return True


def _tool_start_message(name: str, script: bool = False) -> str:
    """工具开始执行的进度文案（前端展示在流式气泡里）。script=True 用剧本措辞。"""
    if script:
        script_messages = {
            "write_chapter": "正在撰写本集剧本…",
            "create_chapter": "正在新建下一集…",
            "append_to_chapter": "正在续写并追加到本集…",
            "rewrite_chapter": "正在重写本集剧本…",
        }
        if name in script_messages:
            return script_messages[name]
    return {
        "plan_chapter": "正在规划本章节拍…",
        "write_chapter": "正在撰写章节正文…",
        "create_chapter": "正在写新章节并存入作品…",
        "append_to_chapter": "正在续写并追加到章节…",
        "rewrite_chapter": "正在重写章节…",
        "check_chapter": "正在检查章节一致性…",
        "check_appeal": "正在做商业验收（爽点/钩子/弃书风险）…",
        "revise_chapter": "正在按意见增量打磨本章…",
        "update_character_trait": "正在固化作者设定…",
        "update_progress": "正在更新创作进度…",
    }.get(name, f"正在查阅{_tool_label(name)}…")


_RECEIPT_GUARD_MARKER = "\n\n[内部回执指令]"


def _strip_agent_receipt_guards(text: str) -> str:
    """工具返回值里给模型看的防幻觉指令，绝不能直接展示在作者聊天框里。"""
    cleaned = (text or "").split(_RECEIPT_GUARD_MARKER, 1)[0]
    for legacy_sep in (
        "这是落库回执，不含最终正文；",
        "这是落库回执，不含最终正文。",
    ):
        if legacy_sep in cleaned:
            cleaned = cleaned.split(legacy_sep, 1)[0]
    return cleaned.strip()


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
