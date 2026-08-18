"""AI 写作路由：聊天 / 续写 / 内联补全 / 选区辅助 / 全文生成 / 导入。"""
from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.deps import (
    get_current_user,
    get_db,
    get_owned_chapter,
    get_text_config,
)
from app.exceptions import BadRequest, Conflict, PayloadTooLarge
from app.models.chapter import Chapter, ChatMessage
from app.models.story import Story
from app.models.user import User
from app.routers._sse import sse_event, sse_response
from app.schemas.ai import AIAssistIn, AIChatIn, AIInlineCompleteIn, ImportNovelToChapterIn
from app.schemas.chapter import ChatMessageIn
from app.services.style_service import format_style_for_prompt
from app.services.text_model import (
    TextModelConfig,
    chat_stream,
    generate_novel,
    stream_ai_assist,
    stream_inline_complete,
    stream_with_system,
)

logger = get_logger("routers.ai")

router = APIRouter(prefix="/api", tags=["ai"], dependencies=[Depends(get_current_user)])


# ─── /api/ai/assist ───────────────────────────────
@router.post("/ai/assist")
async def ai_assist(
    payload: AIAssistIn,
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    action = payload.action
    text = payload.text.strip()
    context = payload.context.strip()

    # 注入文风约束
    style_text = ""
    if payload.story_id:
        story = db.query(Story).filter(Story.id == payload.story_id, Story.user_id == user.id).first()
        if story and story.style_constraint:
            import json as _json
            try:
                constraint = _json.loads(story.style_constraint)
                style_text = format_style_for_prompt(constraint)
            except Exception:
                pass

    async def gen():
        async for delta in stream_ai_assist(action, text, context, cfg, style_constraint=style_text):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/ai/inline-complete ──────────────────────
@router.post("/ai/inline-complete")
async def ai_inline_complete(payload: AIInlineCompleteIn, cfg: TextModelConfig = Depends(get_text_config)):
    before = payload.before.strip()
    after = payload.after.strip()

    async def gen():
        async for delta in stream_inline_complete(before, after, cfg):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/ai/chat（通用多轮对话，写作页 AI 对话 Tab 用） ──────
_CHAT_SYSTEM_PROMPT = """你是懒人写作工作台的 AI 助手，帮助作者讨论和解决写作中的问题。

你的职责：
- 回答作者关于剧情、角色、设定、文笔的问题
- 基于作者提供的章节正文 / 引用片段给出针对性建议
- 像一位资深编辑 + 写作伙伴那样自然对话，不要长篇大论

注意：
- 这是「对话」不是「创作」。不要自顾自写大段小说正文，除非作者明确要求「帮我写一段」
- 回答简洁、具体、有用。能用 3 句话说清就不用 10 句
- 如果作者引用了正文片段，回答时要明确回应那段内容
"""


@router.post("/ai/chat")
async def ai_chat(
    payload: AIChatIn,
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """通用多轮对话。不绑定章节，纯对话。

    与 /api/ai/assist 的区别：assist 是文本变换（润色/扩写/重写），
    chat 是自然对话——AI 根据历史 + 可选的章节上下文 + 引用，自然回答。
    """
    # 章节正文 / 引用拼进 system prompt（stream_with_system 会在最前加 system）
    context_parts: list[str] = []
    if payload.chapter_context.strip():
        context_parts.append(f"【作者正在写的章节正文（仅供参考）】\n{payload.chapter_context.strip()}")
    if payload.quote.strip():
        context_parts.append(f"【作者选中的引用片段】\n{payload.quote.strip()}")

    # 注入文风约束
    if payload.story_id:
        story = db.query(Story).filter(Story.id == payload.story_id, Story.user_id == user.id).first()
        if story and story.style_constraint:
            import json as _json
            try:
                constraint = _json.loads(story.style_constraint)
                style_text = format_style_for_prompt(constraint)
                if style_text:
                    context_parts.append(style_text)
            except Exception:
                pass

    system_prompt = _CHAT_SYSTEM_PROMPT
    if context_parts:
        system_prompt = system_prompt + "\n\n" + "\n\n".join(context_parts)

    # 对话历史（user/assistant）
    history = [{"role": m.role, "content": m.content} for m in payload.messages]

    async def gen():
        # 用 stream_with_system 而非 chat_stream：后者会强加 NOVEL_SYSTEM_PROMPT
        # （那是「写小说」导向的，要求 4000-6000 字，不适合问答对话）
        async for delta in stream_with_system(
            history,
            cfg,
            system_prompt=system_prompt,
            max_tokens=2048,
        ):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/chapters/{id}/chat ──────────────────────
@router.post("/chapters/{chapter_id}/chat")
async def chat(
    body: ChatMessageIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if chapter.content_source == "import":
        raise Conflict("This chapter was imported and cannot use AI chat")

    # content_source='chat' 在流式成功后才设置（M4）：提前设置并 commit 后，
    # 一旦流式失败，已提交的 'chat' 状态无法被 rollback 撤销，会永久阻塞该章导入。
    user_msg = ChatMessage(
        user_id=user.id,
        chapter_id=chapter.id,
        role="user",
        content=body.content,
    )
    db.add(user_msg)
    db.commit()

    chapter_id = chapter.id
    story_id = chapter.story_id
    chapter_num = chapter.chapter_number

    all_chapters = (
        db.query(Chapter)
        .filter(
            Chapter.story_id == story_id,
            Chapter.chapter_number <= chapter_num,
        )
        .order_by(Chapter.chapter_number)
        .all()
    )
    raw_history: list[dict] = []
    for ch in all_chapters:
        for m in ch.messages:
            raw_history.append({"role": m.role, "content": m.content})
    # 上下文压缩（M5）：长篇小说全量消息会超出模型上下文窗口导致请求失败。
    # 与 ai_conversations.py / prediction.py 一致走三级降级压缩。
    from app.services.context_compressor import compress_context
    history = compress_context(raw_history, {
        "max_turns": 30,
        "max_tokens": 60_000,
        "max_result_chars": 4_000,
    })

    collected: list[str] = []

    def save_partial() -> None:
        full = "".join(collected).strip()
        if not full:
            return
        msg = ChatMessage(
            user_id=user.id,
            chapter_id=chapter_id,
            role="assistant",
            content=f"{full}\n\n[已中止]",
        )
        db.add(msg)
        db.commit()

    async def gen():
        try:
            async for token in chat_stream(history, cfg):
                collected.append(token)
                yield sse_event("token", {"content": token})
            full = "".join(collected)
            chapter.content_source = "chat"  # 流式成功后才标记（M4）
            db.add(
                ChatMessage(
                    user_id=user.id,
                    chapter_id=chapter_id,
                    role="assistant",
                    content=full,
                )
            )
            db.commit()
            yield sse_event("done", {"content": full})
        except asyncio.CancelledError:
            db.rollback()
            save_partial()
            raise
        except Exception as exc:
            db.rollback()
            persisted = db.get(ChatMessage, user_msg.id)
            if persisted:
                db.delete(persisted)
                db.commit()
            yield sse_event("error", {"error": str(exc)})

    return sse_response(gen())


@router.post("/chapters/{chapter_id}/generate-novel")
async def generate_novel_endpoint(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if chapter.content_source == "import":
        raise Conflict("Imported chapters cannot generate AI novel text")

    history = [{"role": m.role, "content": m.content} for m in chapter.messages]
    if not history:
        raise BadRequest("No chat history to generate novel from")

    novel_content = await generate_novel(history, cfg)
    chapter.novel_content = novel_content
    chapter.content_source = "chat"
    db.add(
        ChatMessage(
            user_id=user.id,
            chapter_id=chapter.id,
            role="assistant",
            content=novel_content,
        )
    )
    db.commit()
    db.refresh(chapter)
    return chapter


@router.post("/chapters/{chapter_id}/import-novel")
async def import_novel(
    payload: ImportNovelToChapterIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    text = payload.content.strip()
    if not text:
        raise BadRequest("content is empty")
    if len(text) > settings.max_imported_novel_chars:
        raise PayloadTooLarge(f"Novel too long. Max {settings.max_imported_novel_chars} chars")
    if chapter.content_source == "chat" or chapter.messages:
        raise Conflict("This chapter already uses AI chat. Create a new chapter to import.")
    if chapter.images:
        raise Conflict("This chapter already has manga images. Create a new chapter to import.")

    db.query(ChatMessage).filter(ChatMessage.chapter_id == chapter.id).delete()
    db.add(
        ChatMessage(
            user_id=user.id,
            chapter_id=chapter.id,
            role="user",
            content=text,
        )
    )
    chapter.novel_content = text
    chapter.content_source = "import"
    db.commit()
    db.refresh(chapter)
    return chapter


# ─── /api/ai/gen-draft ────────────────────────────
class GenDraftIn(BaseModel):
    prompt: str = ""
    genre: str = ""
    audience: str = ""   # 男频/女频/全频
    length: str = ""     # 短篇/长篇


_GEN_DRAFT_SYSTEM = """你是一位网文作者。根据用户的创作需求，直接写出作品的开篇第一章正文。

要求：
- 先输出一行标题（格式：【标题】xxx）
- 然后输出第一章正文（2000-3500字），分段落，段落间空一行
- 不写大纲、不写设定说明，直接写正文
- 文风符合题材与目标读者（男频重爽感打脸、女频重情感拉扯）
- 正文用纯文本，不要 markdown 标记
"""


@router.post("/ai/gen-draft")
async def gen_draft(
    payload: GenDraftIn,
    cfg: TextModelConfig = Depends(get_text_config),
):
    """一句话生成第一章初稿（SSE 流式：title 事件→delta 流→done）。"""
    prompt = payload.prompt.strip()
    if not prompt:
        raise BadRequest("需求不能为空")

    dims = []
    if payload.genre:
        dims.append(f"题材：{payload.genre}")
    if payload.audience:
        dims.append(f"目标读者：{payload.audience}")
    if payload.length:
        dims.append(f"篇幅：{payload.length}")
    dim_text = "；".join(dims)
    user_content = f"创作需求：{prompt}"
    if dim_text:
        user_content += f"\n{dim_text}"

    async def gen():
        title_sent = False
        async for delta in stream_with_system(
            [{"role": "user", "content": user_content}],
            cfg,
            system_prompt=_GEN_DRAFT_SYSTEM,
            max_tokens=4096,
        ):
            if not title_sent:
                # 标题事件：第一个 delta 若含【标题】，先发 title
                m = re.search(r"【标题】\s*([^\n【】]+)", delta)
                if m:
                    yield sse_event("title", m.group(1).strip())
                    title_sent = True
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/ai/gen-revise ───────────────────────────
class GenReviseIn(BaseModel):
    title: str = ""
    content: str = ""
    instruction: str = ""
    history: list[dict] = []  # [{role, content}] 之前的对话


_GEN_REVISE_SYSTEM = """你是网文改稿编辑。用户给你当前全文和一条修改意见，请输出修改后的完整全文。

规则：
- 只修改意见涉及的部分，其余部分保持原样
- 输出完整全文（不是只输出改动），纯文本、分段落
- 不要输出任何说明、不要 markdown 标记
"""


@router.post("/ai/gen-revise")
async def gen_revise(
    payload: GenReviseIn,
    cfg: TextModelConfig = Depends(get_text_config),
):
    """改稿：按修改意见重写全文（SSE 流式）。"""
    if not payload.content.strip():
        raise BadRequest("正文不能为空")
    if not payload.instruction.strip():
        raise BadRequest("修改意见不能为空")

    history = payload.history[-6:] if payload.history else []
    messages = [*history, {
        "role": "user",
        "content": (
            f"【当前全文】\n{payload.content[-20000:]}\n\n"
            f"【修改意见】\n{payload.instruction}"
        ),
    }]

    async def gen():
        async for delta in stream_with_system(
            messages,
            cfg,
            system_prompt=_GEN_REVISE_SYSTEM,
            max_tokens=4096,
        ):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())
