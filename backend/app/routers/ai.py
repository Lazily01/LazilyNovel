"""AI 写作路由：聊天 / 续写 / 内联补全 / 选区辅助 / 全文生成 / 导入。"""
from __future__ import annotations

import asyncio
import json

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


# ─── /api/ai/gen-outline ──────────────────────────
class GenOutlineIn(BaseModel):
    prompt: str = ""
    genre: str = ""
    audience: str = ""   # 男频/女频/全频
    length: str = ""     # 短篇/长篇
    style: str = ""      # 文风（热血爽文/细腻文艺/…）
    protagonist: str = ""   # 主角极简信息（名字+当下处境+心情）
    opening: str = ""       # 开头场景+结尾落点（本片段确切剧情）
    title: str = ""         # 书名（用户指定时严格遵循）
    viewpoint: str = ""     # 第一人称/第三人称
    word_count: int = 0     # 每章字数
    adjust: str = ""        # 用户对上一版概要的调整意见


_GEN_OUTLINE_SYSTEM = """你是一位网文策划编辑。根据用户的创作需求，先产出作品概要，不要写正文。

输出严格 JSON（无 markdown 标记），格式：
{
  "title": "作品标题（4-10字）",
  "style_note": "一句话说明本书文风（如：热血爽文，短句推进，打脸直接）",
  "premise": "一段100-150字的开篇概要：主角是谁、什么处境、开篇发生什么、落在哪个点（给用户确认用）",
  "outline": [
    {"volume": "卷名（如：第一卷 废柴的逆袭）", "chapters": [
      {"name": "章节名（4-10字）", "summary": "本章一句话剧情（15-30字）"}
    ]}
  ]
}

规则：
- 短篇：1卷3-6章；长篇：2-4卷，每卷4-8章
- 章节名和剧情要具体（谁做了什么、发生了什么），不要空泛
- 首章必须是黄金开局（冲突/钩子直接给足）
- 用户给了主角/开头场景/视角/字数信息时，必须严格遵循，不得自创
"""


@router.post("/ai/gen-outline")
async def gen_outline(
    payload: GenOutlineIn,
    cfg: TextModelConfig = Depends(get_text_config),
):
    """一句话+5要素 → 概要+大纲（SSE 流式返回 JSON）。"""
    prompt = payload.prompt.strip()
    if not prompt:
        raise BadRequest("需求不能为空")

    parts: list[str] = [f"创作需求：{prompt}"]
    if payload.genre:
        parts.append(f"题材基调：{payload.genre}")
    if payload.audience:
        parts.append(f"目标读者：{payload.audience}")
    if payload.length:
        parts.append(f"篇幅：{payload.length}")
    if payload.style:
        parts.append(f"文风要求：{payload.style}")
    if payload.protagonist.strip():
        parts.append(f"主角（必须遵循）：{payload.protagonist.strip()}")
    if payload.title.strip():
        parts.append(f"书名（必须遵循）：{payload.title.strip()}")
    if payload.opening.strip():
        parts.append(f"开篇剧情与结尾落点（必须遵循）：{payload.opening.strip()}")
    if payload.viewpoint.strip():
        parts.append(f"叙事视角：{payload.viewpoint.strip()}")
    if payload.word_count > 0:
        parts.append(f"每章字数：约{payload.word_count}字")
    if payload.adjust.strip():
        parts.append(f"用户调整意见（必须遵循）：{payload.adjust.strip()}")
    user_content = "\n".join(parts)

    async def gen():
        async for delta in stream_with_system(
            [{"role": "user", "content": user_content}],
            cfg,
            system_prompt=_GEN_OUTLINE_SYSTEM,
            max_tokens=4096,
        ):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/ai/gen-chapter ──────────────────────────
class GenChapterIn(BaseModel):
    title: str = ""
    style_note: str = ""
    outline_json: str = ""      # 大纲 JSON 字符串
    chapter_index: int = 0      # 写第几卷/第几章（扁平索引）
    audience: str = ""
    genre: str = ""


_GEN_CHAPTER_SYSTEM = """你是网文作者。根据作品大纲，写指定章节的正文。

规则：
- 只写这一章正文（2000-3000字），分段落，段落间空一行
- 严格按大纲给出的章节剧情写，不偏离
- 章节开头可先输出一行【标题】xxx（该章章名）
- 文风遵循 style_note
- 纯文本，不要 markdown 标记
"""


@router.post("/ai/gen-chapter")
async def gen_chapter(
    payload: GenChapterIn,
    cfg: TextModelConfig = Depends(get_text_config),
):
    """按大纲写指定章节正文（SSE 流式）。"""
    if not payload.outline_json.strip():
        raise BadRequest("大纲不能为空")

    user_content = (
        f"作品标题：{payload.title}\n"
        f"文风：{payload.style_note or '未指定'}\n"
        f"题材：{payload.genre}；目标读者：{payload.audience}\n"
        f"【全书大纲】\n{payload.outline_json}\n\n"
        f"请写第 {payload.chapter_index + 1} 章（按大纲顺序）。"
    )

    async def gen():
        async for delta in stream_with_system(
            [{"role": "user", "content": user_content}],
            cfg,
            system_prompt=_GEN_CHAPTER_SYSTEM,
            max_tokens=4096,
        ):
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


# ─── /api/ai/apply-outline ────────────────────────
class ApplyOutlineIn(BaseModel):
    title: str = ""
    style_note: str = ""
    premise: str = ""
    genre: str = ""
    audience: str = ""
    length: str = ""
    outline: list[dict] = []  # [{volume, chapters:[{name, summary}]}]


@router.post("/ai/apply-outline")
async def apply_outline(
    payload: ApplyOutlineIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """向导确认后：按大纲创建真实作品（Story+卷+章），返回 story_id。"""
    if not payload.outline:
        raise BadRequest("大纲不能为空")

    from app.models.story import Volume as VolumeModel

    story = Story(
        user_id=user.id,
        title=(payload.title or "未命名故事").strip(),
        description=(payload.premise or "").strip()[:500],
        genre=(payload.genre or "其他").strip(),
        audience=(payload.audience or "").strip(),
        length_type=(payload.length or "长篇").strip(),
        style_constraint=(
            json.dumps({"tone": (payload.style_note or "").strip()}, ensure_ascii=False)
            if payload.style_note else None
        ),
    )
    db.add(story)
    db.flush()

    # 创建卷与章（大纲结构）
    chapter_index = 0
    for vi, vol in enumerate(payload.outline, 1):
        v = VolumeModel(
            story_id=story.id,
            title=(vol.get("volume") or f"第{vi}卷").strip(),
            volume_number=vi,
        )
        db.add(v)
        db.flush()
        for ch in vol.get("chapters", []):
            chapter_index += 1
            from app.models.chapter import Chapter as ChapterModel
            c = ChapterModel(
                user_id=user.id,
                story_id=story.id,
                volume_id=v.id,
                chapter_number=chapter_index,
                title=(ch.get("name") or f"第{chapter_index}章").strip(),
                novel_content="",
                content_source="manual",
            )
            db.add(c)

    db.commit()
    return {"story_id": story.id, "chapter_count": chapter_index}
