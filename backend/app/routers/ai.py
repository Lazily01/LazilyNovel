"""AI 写作路由：聊天 / 续写 / 内联补全 / 选区辅助 / 全文生成 / 导入。"""
from __future__ import annotations

import asyncio
import json
import os

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.deps import (
    get_current_user,
    get_db,
    get_owned_chapter,
    get_text_config,
    get_plan_config,
    get_write_config,
    get_revise_config,
)
from app.exceptions import BadRequest, Conflict, NotFound, PayloadTooLarge
from shared.models.chapter import Chapter, ChatMessage
from shared.models.story import Story
from shared.models.user import User
from app.routers._sse import sse_event, sse_response
from app.schemas.ai import AIAssistIn, AIChatIn, AIInlineCompleteIn, ImportNovelToChapterIn
from app.schemas.chapter import ChatMessageIn
from app.services.style_service import format_style_for_prompt
from app.services import generation_job_service
from app.services.creation_profiles import (
    profile_prompt_block,
    resolve_creation_profile,
)
from app.models.generation_job import GenerationJobKind, GenerationJobStatus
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
def ai_assist(
    payload: AIAssistIn,
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    action = payload.action
    text = payload.text.strip()
    context = payload.context.strip()

    # 注入文风约束 + 设定硬约束
    style_text = ""
    canon_text = ""
    canon_roles_map: dict[str, str] = {}
    canon_aliases_map: dict[str, set[str]] = {}
    registered_names: set[str] = set()
    target_words: int | None = None
    if payload.story_id:
        story = db.query(Story).filter(Story.id == payload.story_id, Story.user_id == user.id, Story.deleted_at.is_(None)).first()
        if story and story.style_constraint:
            from app.services.style_constraint_schema import parse_constraint

            constraint = parse_constraint(story.style_constraint)
            style_text = format_style_for_prompt(constraint) if constraint else ""
        if story:
            try:
                from app.services import blueprint_service
                from app.services.canon_names import build_canon_snapshot
                from app.services.story_service import get_story_bible

                bp = blueprint_service.get_story_blueprint(db, story.id) or {}
                bible = get_story_bible(db, story.id) or {}
                if not isinstance(bible, dict):
                    bible = {}
                snapshot = build_canon_snapshot(bp, bible)
                canon_text = snapshot.prompt_block()
                canon_roles_map = dict(snapshot.roles)
                canon_aliases_map = {
                    name: set(values) for name, values in snapshot.aliases.items()
                }
                registered_names = set(snapshot.names)
            except Exception:
                canon_text = ""
            if action == "continue":
                from app.services.story_service import get_bible_word_count

                target_words = get_bible_word_count(db, story.id) or None

    async def gen():
        parts: list[str] = []
        async for delta in stream_ai_assist(
            action, text, context, cfg,
            style_constraint=style_text, canon_block=canon_text, target_words=target_words,
        ):
            if delta:
                parts.append(delta)
            yield sse_event("delta", delta)
        if canon_roles_map:
            from app.services.canon_names import role_name_mismatches

            findings = role_name_mismatches(
                "".join(parts), canon_roles_map, registered_names, canon_aliases_map,
            )
            if findings:
                # 零 LLM 的事后提醒：不改正文，只把「设定名 vs 正文名」交给作者。
                yield sse_event("canon_warning", json.dumps(
                    {"findings": findings[:5]}, ensure_ascii=False,
                ))
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/ai/gen-element ──────────────────────────
# 要素生成器矩阵（人名/地名/道具/事件素材生成）：起名废的救命稻草。
# 一个端点 + 每种要素一段短提示词，不新建管线，也不进写作链路。
_ELEMENT_SPECS: dict[str, dict] = {
    "book_title": {"label": "书名", "ask": "给这本小说起 8 个书名，两字到七字，要有记忆点和网文感，只列书名，每行一个"},
    "person_name": {"label": "人名", "ask": "起 12 个人名（分男女各 6），符合题材气质，只列名字，每行一个"},
    "place_name": {"label": "地名", "ask": "起 10 个地名（城市/街区/山头/建筑各若干），只列地名，每行一个"},
    "item_name": {"label": "道具", "ask": "设计 8 件关键道具/物品，每行写「名称 —— 一句话作用与来历」"},
    "faction": {"label": "势力", "ask": "设计 6 个势力/组织，每行写「名称 —— 立场、诉求、与主角的关系」"},
    "scene": {"label": "场景", "ask": "写 6 段可直接使用的场景描写（每段 80~120 字），有具体感官细节，不要空泛抒情"},
    "premise": {"label": "梗概", "ask": "写 5 个一句话故事梗概（30~50 字），每个含主角处境 + 冲突 + 钩子"},
    "power_system": {"label": "力量体系", "ask": "设计一套力量体系：等级名、升级条件、代价与限制、可视化表现，200 字以内，条目式"},
}


class GenElementIn(BaseModel):
    kind: str
    hint: str = ""          # 题材/风格/已有设定，可空
    count: int = 0          # 覆盖默认数量（0=用默认）


@router.post("/ai/gen-element")
def gen_element(
    payload: GenElementIn,
    cfg: TextModelConfig = Depends(get_plan_config),   # 快槽位：素材生成不该等模型
):
    """要素生成器：书名/人名/地名/道具/势力/场景/梗概/力量体系。

    返回纯文本（SSE 流式，与其它生成端点一致），前端直接展示并可一键插入正文。
    """
    spec = _ELEMENT_SPECS.get((payload.kind or "").strip())
    if spec is None:
        raise BadRequest(f"未知要素类型：{payload.kind}（可选：{'、'.join(_ELEMENT_SPECS)}）")
    ask = spec["ask"]
    if payload.count > 0:
        ask = ask.replace("8 个", f"{payload.count} 个").replace("12 个", f"{payload.count} 个").replace(
            "10 个", f"{payload.count} 个").replace("6 个", f"{payload.count} 个").replace(
            "5 个", f"{payload.count} 个")
    hint = payload.hint.strip()
    system = "你是网文策划，产出可直接使用的素材。只输出清单本身，不要解释、不要客套。"

    async def gen():
        async for delta in stream_with_system(
            [{"role": "user", "content": (f"【题材/设定】{hint}\n\n" if hint else "") + f"任务：{ask}"}],
            cfg, system_prompt=system, max_tokens=1200, disable_reasoning=True,
        ):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


@router.get("/ai/gen-element/kinds")
def gen_element_kinds():
    """可用的要素类型（前端工具箱据此渲染按钮）。"""
    return {"kinds": [{"key": k, "label": v["label"]} for k, v in _ELEMENT_SPECS.items()]}


# ─── /api/ai/inline-complete ──────────────────────
@router.post("/ai/inline-complete")
def ai_inline_complete(payload: AIInlineCompleteIn, cfg: TextModelConfig = Depends(get_text_config)):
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
def ai_chat(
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
        story = db.query(Story).filter(Story.id == payload.story_id, Story.user_id == user.id, Story.deleted_at.is_(None)).first()
        if story and story.style_constraint:
            from app.services.style_constraint_schema import parse_constraint

            constraint = parse_constraint(story.style_constraint)
            style_text = format_style_for_prompt(constraint) if constraint else ""
            if style_text:
                context_parts.append(style_text)

    system_prompt = _CHAT_SYSTEM_PROMPT
    if context_parts:
        system_prompt = system_prompt + "\n\n" + "\n\n".join(context_parts)

    # 对话历史（user/assistant）
    history = [{"role": m.role, "content": m.content} for m in payload.messages]

    async def gen():
        # 用 stream_with_system 而非 chat_stream：后者会强加 NOVEL_SYSTEM_PROMPT
        # （那是「写小说」导向的，要求 4000-6000 字，不适合问答对话）
        from app.services import llm_gateway

        chat_profile = llm_gateway.profile("chat")
        async for delta in stream_with_system(
            history,
            cfg,
            system_prompt=system_prompt,
            max_tokens=chat_profile["max_tokens"],
            disable_reasoning=chat_profile["disable_reasoning"],
            first_token_timeout=chat_profile["first_token_timeout"],
        ):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/chapters/{id}/chat ──────────────────────
@router.post("/chapters/{chapter_id}/chat")
def chat(
    body: ChatMessageIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if chapter.content_source == "import":
        raise Conflict("This chapter was imported and cannot use AI chat")

    # 成本可视化：对话里的 LLM 调用归属到当前章节，用途记「助手」（不是写正文的钱）
    from app.services.usage_tracker import UsageScope, usage_scope_ctx

    usage_scope_ctx.set(
        UsageScope(
            story_id=chapter.story_id,
            chapter_number=chapter.chapter_number,
            purpose="assist",
        )
    )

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

    # 直接查 ChatMessage（join 章节过滤），不加载章节正文，也没有 ch.messages N+1
    all_messages = (
        db.query(ChatMessage)
        .join(Chapter, ChatMessage.chapter_id == Chapter.id)
        .filter(
            Chapter.story_id == story_id,
            Chapter.chapter_number <= chapter_num,
        )
        .order_by(ChatMessage.id)
        .all()
    )
    raw_history: list[dict] = [
        {"role": m.role, "content": m.content} for m in all_messages
    ]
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


def _load_chapter_history(chapter_id: int) -> list[dict[str, str]]:
    """该章对话历史（按 created_at）。同步函数，只在 to_thread 里调用。

    与 `Chapter.messages` 关系同序；对话可能攒到几十轮，别在事件循环里读。
    """
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.chapter_id == chapter_id)
            .order_by(ChatMessage.created_at)
            .all()
        )
        return [{"role": m.role, "content": m.content} for m in rows]
    finally:
        db.close()


def _persist_generated_novel(chapter_id: int, user_id: int, novel_content: str) -> None:
    """落库生成的正文 + 留一条 assistant 对话。同步函数，只在 to_thread 里调用。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        chapter = db.get(Chapter, chapter_id)
        if chapter is None:
            return
        from app.services.chapter_text import snapshot_chapter_revision

        # 旧内容先入历史：这条入口原先直接覆盖，作者上一版无法恢复。
        snapshot_chapter_revision(db, chapter, chapter.novel_content, throttle=False)
        chapter.novel_content = novel_content
        chapter.content_source = "chat"
        db.add(
            ChatMessage(
                user_id=user_id,
                chapter_id=chapter_id,
                role="assistant",
                content=novel_content,
            )
        )
        db.commit()
    finally:
        db.close()


@router.post("/chapters/{chapter_id}/generate-novel")
async def generate_novel_endpoint(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if chapter.content_source == "import":
        raise Conflict("Imported chapters cannot generate AI novel text")

    history = await asyncio.to_thread(_load_chapter_history, chapter.id)
    if not history:
        raise BadRequest("No chat history to generate novel from")

    novel_content = await generate_novel(history, cfg)
    await asyncio.to_thread(_persist_generated_novel, chapter.id, user.id, novel_content)
    # 正文可能到几万字：落库走线程，这里只把请求 session 里的对象刷新成落库后的版本
    db.refresh(chapter)
    # 卷末自动续卷：写完卷末章则后台补生成下一卷节拍表（不阻塞响应）
    try:
        from app.services.volume_roll import schedule_next_volume_beats
        from shared.models.story import Story as _Story

        await schedule_next_volume_beats(
            db, cfg,
            story=db.get(_Story, chapter.story_id),
            chapter_number=chapter.chapter_number,
            user_id=user.id,
        )
    except Exception as exc:  # 续卷失败不影响写章成功
        logger.warning("卷末续卷排程失败: %s", exc)
    return chapter


@router.post("/chapters/{chapter_id}/import-novel")
def import_novel(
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
    from app.services.chapter_text import snapshot_chapter_revision

    # 导入覆盖同样留旧稿，避免一次误操作把已有正文冲掉且无法回退。
    snapshot_chapter_revision(db, chapter, chapter.novel_content, throttle=False)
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
    length: str = ""     # 短篇/中篇/长篇/短剧
    style: str = ""      # 文风（热血爽文/细腻文艺/…）
    protagonist: str = ""   # 主角极简信息（名字+当下处境+心情）
    opening: str = ""       # 开头场景+结尾落点（本片段确切剧情）
    title: str = ""         # 书名（用户指定时严格遵循）
    viewpoint: str = ""     # 第一人称/第三人称
    word_count: int = 0     # 每章字数
    adjust: str = ""        # 用户对上一版概要的调整意见
    previous_plan: dict | None = None
    platform: str = ""      # 目标平台/赛道：番茄/七猫/起点/掌阅/纯文学/征文
    golden_finger: str = ""  # 金手指机制/限制/代价（商业网文必问）
    reference_work: str = ""  # 参考作品（写法/气质参照）
    total_chapters: int = 0   # 总章数规格（长篇规划用，可选）
    # 建书向导选中的写作包。名称用于人类可读提示，id 用于取完整规则与参数。
    style_pack_id: str = ""
    platform_pack_id: str = ""
    # 建书访谈已确定的四项素材：规划必须遵循，不得改写。
    interview: dict[str, str] = Field(default_factory=dict)


_INTERVIEW_LABELS = {
    "protagonist": "主角",
    "protagonist_name": "主角名",
    "motivation": "动机",
    "core_conflict": "核心冲突",
    "opening_hook": "开场钩子",
    "cost": "代价",
    "theme": "主题",
    "pronoun": "主角人称",
}


def _interview_prompt_block(interview: dict[str, str]) -> str:
    lines = [
        f"- {_INTERVIEW_LABELS.get(key, key)}：{str(value).strip()}"
        for key, value in (interview or {}).items()
        if str(value or "").strip()
    ]
    if not lines:
        return ""
    return "访谈已确定（必须遵循，不得改写）：\n" + "\n".join(lines)


_GEN_OUTLINE_SYSTEM = """你是一位资深网文策划编辑。根据用户的创作需求，先产出作品策划案（故事圣经+大纲），不要写正文。

硬规则：如果用户给出「主角人称：他/她」，全文（概要、圣经、章纲）必须统一使用该人称，
不得把主角写成另一种性别，也不得自行改成中性称呼。

输出严格 JSON（无 markdown 标记），格式：
{
  "title": "作品标题（4-10字）",
  "style_note": "一句话说明本书文风（如：热血爽文，短句推进，打脸直接）",
  "premise": "一段100-150字的开篇概要：主角是谁、什么处境、开篇发生什么、落在哪个点（给用户确认用）",
  "bible": {
    "full_story": "完整故事总览：按起承转合讲清开局、主要推进、关键转折、代价和结局；短篇300-500字，中篇500-800字，长篇800-1200字。不是章节清单，也不是几句空泛主题。",
    "platform": "目标平台/赛道：番茄、七猫（免费快节奏）；起点、掌阅（付费订阅）；纯文学、征文（文学模式）",
    "core_experience": "读者持续期待的核心体验一句话",
    "value_tracks": [{"name":"轨道简称，首项为核心卖点","goal":"长期追求，不含结局真相","signals":["能表明变化的具体短语"],"setbacks":["倒退的具体短语"]}],
    "golden_finger": "金手指：机制、限制、代价（商业网文必填，30-60字；文学模式写无）",
    "protagonist": {
      "name": "主角名",
      "personality": "性格（20-40字，含一个致命弱点）",
      "motivation": "核心动机（20-40字）",
      "starting_state": "开篇处境（20-40字）",
      "arc": "成长弧线（起点→终点，20-40字）",
      "fear": "核心恐惧（10-30字）",
      "desire": "内心渴望（10-30字）",
      "drive": "行为驱动：恐惧与渴望如何驱动行为（20-40字）",
      "speech": "说话节奏与口头禅（10-30字）",
      "inner_conflict": "口头立场和行动的矛盾",
      "pain_point": "影响选择的经历或底线",
      "mannerism": "低频动作参考，非必演",
      "senses": "感知偏好，按情境选用，避免反复套用"
    },
    "core_conflict": "主线核心矛盾（谁vs谁、为什么、赌注是什么，30-60字）",
    "mainline": {
      "opening": "开局方向：前几章要达成的钩子（20-40字）",
      "midpoint": "中期转折：故事中段的大变化（20-40字）",
      "ending": "结局方向：主角最终要抵达哪里（20-40字）"
    },
    "world_rules": ["世界观关键规则1（必须是影响剧情的硬规则）", "规则2", "规则3"],
    "supporting_cast": [
      {"name": "关键配角名", "role": "身份/与主角关系（关系性质必须明确，如宿敌/暗恋对象/旧识，不得含糊）", "function": "在主线中的作用（20-40字）", "desire": "角色自己想要的（10-30字）", "fear": "角色最怕失去什么（10-30字）", "drive": "这个欲望和恐惧如何推动其行动（20-40字）", "speech": "说话节奏/口头禅（10-30字）", "mannerism": "标志性动作（10-30字）", "contempt": "轻蔑台词习惯（反派角色填写，如'就你？'）"}
    ],
    "emotion_agents": [
      {"name": "情绪代理人名", "feedback": "负责的反馈功能（震惊传播/迪化认可/后悔等）", "habit": "激动时的口头禅或动作"}
    ],
    "foreshadowing_plan": [
      {"seed": "伏笔内容（20-30字）", "scope": "story|volume|stage", "setup_chapter": 1, "echo_chapters": [3], "payoff": "回收方式（20-30字）", "payoff_chapter": 5, "owner": "主要关联角色名", "status": "planned"}
    ],
    "forbidden": ["禁止提前揭示的事项，1-3条（如：第8章前不得揭晓真凶身份）"]
  },
  "outline": [
    {"volume": "卷名（如：第一卷 废柴的逆袭）",
     "goal": "本卷目标（30-60字：本卷主冲突与爽点走向）",
     "opponents": "本卷主要对手",
     "cost": "主角在本卷付出的代价",
     "climax": "卷末爆点/大反转（20-40字）",
     "chapters": [
      {"name": "章节名（4-10字）", "summary": "本章阶段定位与推进目标（须非空；不编具体桥段，正文写前结合前文现场规划）",
       "cause": "前因", "goal": "当事人诉求", "choice": "选择方向", "cost": "代价", "effect": "处境变化", "complication": "新麻烦"}
    ]}
  ]
}

规则：
- 从核心体验提炼 2~4 条价值线，首项为主线。signals 和 setbacks 各用几个具体行动短语，不能用空泛的情绪标签。核对卷章是否给主线留下兑现机会。
- 用短语概括每章的前因、选择、后果。允许铺垫和倒退，未知的代价留空，不强迫每章升级或反转。
- 短篇：5-10章内完成单线故事；中篇：40-100章完成一条主线和2-3条可收束支线，
  本次首批**先出 20-30 章**（目标不超过30章时一次出完），不能只给10章当短篇；
  长篇：首批**只出 1-2 卷、合计 10-12 章**（至少覆盖前10章）。
  中篇/长篇的后续卷章由建书后的后台任务增量补全 —— 一次列满全书会拖慢建书，且没有前文时
  写出的后续剧情必然空洞重复。
- 用户指定总章数时，那是全书目标而不是本次 JSON 必须列满的章数；若目标不足10章，首批须覆盖全部目标章数；按第1章起连续编号
- 首批章节必须有非空章名及阶段摘要，不能用空占位凑数；摘要说明本章推动什么冲突，不提前锁死具体剧情
- 覆盖首批章节的每卷 goal 必须非空，写清这一卷的冲突推进方向；不能只列章名
- 大纲只定方向和节奏：章节名+阶段定位即可，禁止编造具体剧情细节（建书时还没有前文，
  拍脑袋写的剧情必然空洞重复；具体剧情由写作时结合前文现场规划）
- 每卷必须写清 goal/opponents/cost/climax：写手每章都要读「本卷目标」，缺了就会自己另起方向
- 故事圣经是全书的地基：主角卡（含恐惧/渴望/行为驱动/说话节奏/小动作/固定感知清单）、
  完整故事总览、核心冲突、主线三段式、世界观规则、配角、情绪代理人、伏笔计划必须具体、相互咬合，不得空泛套话
- `full_story` 必须先让作者看懂“这本书从头到尾到底发生什么”，不能只写主题、卖点或一句主线；
  人物和设定是在完整故事之后展开的辅助信息。
- 人物数量按建书形态预算决定，不固定为 3 人：短篇只写真正参与主线的人；中篇写主线和支线需要的人；
  长篇可给核心阵容和后续会进入主线的关键人物，但不要一次生成一百个空名字。
- 人名只在这里定一次：圣经里出现过的角色名就是全书唯一写法，大纲与后续章节不得另起名字
- 商业网文（番茄/七猫/起点/掌阅）必须指定 1-2 名有名有姓的情绪代理人；反派配角必须写明轻蔑台词习惯
- 世界观规则只写「影响剧情的硬规则」，不写无关摆设
- 伏笔计划按建书形态预算决定，不能所有篇幅都固定 3-5 条：短篇少而闭环，中篇按阶段回收，
  长篇首批给主线伏笔和当前阶段伏笔，并明确 scope（story/volume/stage）、owner 和 echo_chapters；
  setup/payoff 章节号必须在大纲范围内。后续卷章新增伏笔由增量规划补齐，不能假装一次列出千章全部伏笔。
- 章节名和剧情要具体（谁做了什么、发生了什么），不要空泛
- 首章必须是黄金开局（冲突/钩子直接给足）
- 角色出场纪律：大纲各章只安排该章场景实际出场的人物；关键配角/大反派必须安排
  到合理的登场章（如中后期），前几章剧情不得提前出现未登场角色的名字或暗示身份
- 用户给了主角/开头场景/视角/字数信息时，必须严格遵循，不得自创
"""


@router.post("/ai/gen-outline")
def gen_outline(
    payload: GenOutlineIn,
    cfg: TextModelConfig = Depends(get_plan_config),
    user: User = Depends(get_current_user),
):
    """一句话+5要素 → 概要+大纲（SSE 流式返回 JSON）。"""
    prompt = payload.prompt.strip()
    if not prompt:
        raise BadRequest("需求不能为空")

    # 任务账本：关掉弹窗后任务在后台续跑，Feed 可见进度/结果（静默失败不影响生成）
    job_id = generation_job_service.start_job(
        GenerationJobKind.plan_novel, user.id,
        title=(payload.title.strip() or prompt)[:60],
    )
    job_chars = 0
    job_flushed = 0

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
    if payload.platform.strip():
        parts.append(
            f"目标平台/赛道：{payload.platform.strip()}"
            "（据此决定结构与节奏规则：番茄/七猫为免费阅读快节奏，起点/掌阅为付费订阅，纯文学/征文为文学模式）"
        )
    if payload.golden_finger.strip():
        parts.append(f"金手指机制/限制/代价（必须遵循）：{payload.golden_finger.strip()}")
    if payload.reference_work.strip():
        parts.append(f"参考作品（写法与气质参照，必须遵循）：{payload.reference_work.strip()}")
    if payload.total_chapters > 0:
        parts.append(f"全书目标章数：{payload.total_chapters}章（本次只产出首批卷章，不要一次列满；后续增量规划）")
    profile = resolve_creation_profile(payload.length)
    parts.append(profile_prompt_block(profile))
    from app.services.writing_packs import creation_pack_block

    pack_block = creation_pack_block(
        style_pack_id=payload.style_pack_id,
        style_label=payload.style,
        platform_pack_id=payload.platform_pack_id,
        platform_label=payload.platform,
    )
    if pack_block:
        parts.append(f"【建书时必须遵守的写作包】\n{pack_block}")
    if payload.previous_plan and payload.adjust.strip():
        parts.append("原方案（未要求修改的内容保持不变）：" + json.dumps(payload.previous_plan, ensure_ascii=False))
    if payload.adjust.strip():
        parts.append(f"用户调整意见（必须遵循）：{payload.adjust.strip()}")
    interview_block = _interview_prompt_block(payload.interview)
    if interview_block:
        parts.append(interview_block)
    user_content = "\n".join(parts)

    async def gen():
        nonlocal job_chars, job_flushed
        try:
            if job_id is not None:
                yield sse_event("job", str(job_id))
            from app.services import llm_gateway, staged_outline

            if payload.previous_plan and payload.adjust.strip():
                yield sse_event("stage", "outline")
                edited = await staged_outline.adjust_existing_plan(payload.previous_plan, payload.adjust, cfg)
                raw_json = json.dumps(edited, ensure_ascii=False)
                job_chars = len(raw_json)
                yield sse_event("delta", raw_json)
            elif staged_outline.outline_engine_name() == "staged":
                stage_queue: asyncio.Queue[dict] = asyncio.Queue()
                staged_req = staged_outline.StagedBuildRequest(
                    prompt=prompt,
                    genre=payload.genre,
                    audience=payload.audience,
                    length=payload.length,
                    title=payload.title,
                    style=payload.style,
                    platform=payload.platform,
                    viewpoint=payload.viewpoint or "第三人称",
                    protagonist=payload.protagonist,
                    opening=payload.opening,
                    golden_finger=payload.golden_finger,
                    reference_work=payload.reference_work,
                    pack_block=pack_block,
                    interview_block=interview_block,
                    profile_block=profile_prompt_block(profile),
                    word_count=payload.word_count or 2000,
                    total_chapters=payload.total_chapters or 0,
                    adjust=payload.adjust,
                )

                def _on_stage(name: str) -> None:
                    stage_queue.put_nowait(sse_event("stage", name))
                    generation_job_service.update_job(job_id, chars=job_chars)

                def _on_preview(part: dict) -> None:
                    stage_queue.put_nowait(sse_event("plan_preview", part))

                outline_thinking = (
                    os.getenv("LAZILY_OUTLINE_THINKING")
                    or getattr(cfg, "reasoning_effort", None)
                    or "hybrid"
                ).strip().lower()
                task = asyncio.create_task(
                    staged_outline.generate_staged_outline(
                        staged_req,
                        cfg,
                        on_stage=_on_stage,
                        on_preview=_on_preview,
                        thinking_mode=outline_thinking,
                    )
                )
                try:
                    while not task.done():
                        try:
                            yield await asyncio.wait_for(stage_queue.get(), timeout=1.0)
                        except TimeoutError:
                            continue
                    while not stage_queue.empty():
                        yield stage_queue.get_nowait()
                    plan_data, report = await task
                except (asyncio.CancelledError, GeneratorExit):
                    task.cancel()
                    raise
                if report.audit_notes or report.warnings:
                    logger.info(
                        "staged_outline 完成 audits=%d warnings=%d",
                        len(report.audit_notes),
                        len(report.warnings),
                    )
                    yield sse_event(
                        "audit",
                        json.dumps(
                            {"audit_notes": report.audit_notes, "warnings": report.warnings},
                            ensure_ascii=False,
                        ),
                    )
                yield sse_event("stage", "saving")
                raw_json = json.dumps(plan_data, ensure_ascii=False)
                job_chars += len(raw_json)
                generation_job_service.update_job(job_id, chars=job_chars)
                yield sse_event("delta", raw_json)
            else:
                plan_profile = llm_gateway.profile(
                    "plan.skeleton" if profile["id"] in ("short", "medium") else "plan.full"
                )
                async for delta in stream_with_system(
                    [{"role": "user", "content": user_content}],
                    cfg,
                    system_prompt=_GEN_OUTLINE_SYSTEM,
                    max_tokens=plan_profile["max_tokens"],
                    disable_reasoning=plan_profile["disable_reasoning"],
                    first_token_timeout=plan_profile["first_token_timeout"],
                ):
                    job_chars += len(delta)
                    if job_chars - job_flushed >= 2000:
                        job_flushed = job_chars
                        generation_job_service.update_job(job_id, chars=job_chars)
                    yield sse_event("delta", delta)
            generation_job_service.finish_job(
                job_id, GenerationJobStatus.succeeded, chars=job_chars,
            )
        except (GeneratorExit, asyncio.CancelledError):
            # 用户取消（关弹窗/断开）：任务账本标记取消，生成器正常关闭
            generation_job_service.finish_job(
                job_id, GenerationJobStatus.cancelled, chars=job_chars,
            )
            raise
        except Exception as exc:
            generation_job_service.finish_job(
                job_id, GenerationJobStatus.failed, chars=job_chars, error=str(exc),
            )
            raise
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
def gen_chapter(
    payload: GenChapterIn,
    cfg: TextModelConfig = Depends(get_write_config),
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
def gen_revise(
    payload: GenReviseIn,
    cfg: TextModelConfig = Depends(get_revise_config),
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
        from app.services import llm_gateway

        revise_profile = llm_gateway.profile("plan.full")
        async for delta in stream_with_system(
            messages,
            cfg,
            system_prompt=_GEN_REVISE_SYSTEM,
            max_tokens=revise_profile["max_tokens"],
            disable_reasoning=revise_profile["disable_reasoning"],
            first_token_timeout=revise_profile["first_token_timeout"],
        ):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/ai/gen-materials ───────────────────────
class GenMaterialsIn(BaseModel):
    title: str = ""
    bible: dict = {}
    outline: list[dict] = []
    style: str = ""
    platform: str = ""
    style_pack_id: str = ""
    platform_pack_id: str = ""


class GenMaterialsOut(BaseModel):
    dna: str = ""
    beats: str = ""


@router.post("/ai/gen-materials")
async def gen_materials(
    payload: GenMaterialsIn,
    cfg: TextModelConfig = Depends(get_plan_config),
):
    """从圣经+大纲生成创作材料（角色DNA档案+情绪节拍表），SSE 流式返回。

    事件：progress（done/total/label，每完成一份材料推进一次）→ done（{dna, beats}）。
    与 apply-outline 分离：向导里先看、可重新生成，确认后把材料原文随
    apply-outline 一起提交，避免双重生成。
    """
    import asyncio

    from app.services.craft_material_generator import (
        _BEATS_SYSTEM,
        _DNA_SYSTEM,
        _outline_text,
    )
    from app.services.text_model import complete_chat
    from app.services.writing_packs import creation_pack_block

    pack_block = creation_pack_block(
        style_pack_id=payload.style_pack_id,
        style_label=payload.style,
        platform_pack_id=payload.platform_pack_id,
        platform_label=payload.platform,
    )

    base = (
        f"书名：《{payload.title}》\n\n"
        f"故事圣经：\n{str(payload.bible)[:3000]}\n\n"
        f"大纲：\n{_outline_text(payload.outline)}"
    )
    if pack_block:
        base += f"\n\n【本书写作包（创作材料必须与之相容）】\n{pack_block}"

    async def gen():
        queue: asyncio.Queue = asyncio.Queue()

        async def _gen(system: str, label: str) -> str:
            try:
                raw = await complete_chat(
                    [
                        {"role": "system", "content": system},
                        {"role": "user", "content": base},
                    ],
                    cfg,
                    timeout=600,
                    max_tokens=4000,
                )
                await queue.put(("progress", {"done": 1, "total": 2, "label": f"{label}已生成"}))
                return (raw or "").strip()
            except Exception as exc:
                logger.warning("gen-materials %s 失败: %s", label, exc)
                return ""

        async def _runner():
            dna, beats = await asyncio.gather(
                _gen(_DNA_SYSTEM, "角色DNA"),
                _gen(_BEATS_SYSTEM, "情绪节拍表"),
            )
            await queue.put((
                "done",
                {"dna": dna if len(dna) > 100 else "", "beats": beats if len(beats) > 100 else ""},
            ))
            await queue.put(None)

        task = asyncio.create_task(_runner())
        yield sse_event("progress", {"done": 0, "total": 2, "label": "开始生成创作材料"})
        while True:
            item = await queue.get()
            if item is None:
                break
            kind, data = item
            yield sse_event(kind, data)
        await task

    return sse_response(gen())


# ─── /api/ai/parse-outline ────────────────────────
class ParseOutlineIn(BaseModel):
    raw_text: str = Field(min_length=1, max_length=50_000)


@router.post("/ai/parse-outline")
async def parse_outline(
    payload: ParseOutlineIn,
    cfg: TextModelConfig = Depends(get_plan_config),
):
    """把任意格式的大纲文本解析成卷章结构（LLM 结构化，无正则猜格式）。

    返回 {volumes: [{volume, chapters: [{name, summary}]}]}，供导入落库或预览。
    """
    from app.services.outline_service import parse_outline_text

    volumes = await parse_outline_text(payload.raw_text, cfg)
    return {
        "volumes": volumes,
        "volume_count": len(volumes),
        "chapter_count": sum(len(v.get("chapters") or []) for v in volumes),
    }


# ─── /api/ai/parse-bible ─────────────────────────
class ParseBibleIn(BaseModel):
    raw_text: str = Field(min_length=1, max_length=50_000)


@router.post("/ai/parse-bible")
async def parse_bible(
    payload: ParseBibleIn,
    cfg: TextModelConfig = Depends(get_plan_config),
):
    """把任意格式的设定材料（宪章/角色/伏笔/世界观）整理成故事圣经 JSON。"""
    from app.services.outline_service import parse_bible_text

    bible = await parse_bible_text(payload.raw_text, cfg)
    return {
        "bible": bible,
        "protagonist": bool(bible.get("protagonist")),
        "world_rules_count": len(bible.get("world_rules") or []),
        "cast_count": len(bible.get("supporting_cast") or []),
        "foreshadowing_count": len(bible.get("foreshadowing_plan") or []),
    }


# ─── /api/ai/parse-blueprint ─────────────────────
class ParseBlueprintIn(BaseModel):
    materials: dict[str, str] = Field(default_factory=dict)
    length_type: str = "long"


@router.post("/ai/parse-blueprint")
async def parse_blueprint(
    payload: ParseBlueprintIn,
    cfg: TextModelConfig = Depends(get_plan_config),
):
    """把多份创作材料（总体结构/卷章大纲/节拍表/角色DNA/进度汇总）解析为完整蓝图 JSON。

    materials 键名自定义（如「总体结构」「第一卷50章大纲」），值粘贴对应材料；
    返回 {blueprint, stats}，前端预览后 PUT /api/stories/{id}/blueprint 落库。
    """
    from app.services.blueprint_service import parse_blueprint_materials

    blueprint = await parse_blueprint_materials(
        payload.materials or {}, cfg, payload.length_type
    )
    return {
        "blueprint": blueprint,
        "stats": {
            "acts": len(blueprint.get("acts") or []),
            "beats": len(blueprint.get("beats") or []),
            "foreshadowing": len(blueprint.get("foreshadowing") or []),
            "characters": len(blueprint.get("characters_state") or []),
            "rules": len(blueprint.get("rules") or []),
            "discipline": len(blueprint.get("discipline") or []),
        },
    }


# ─── /api/ai/apply-outline ────────────────────────
class ApplyOutlineIn(BaseModel):
    title: str = Field(default="", max_length=120)
    style_note: str = ""
    # 文风/平台包 id（app/data/writing_packs 下 styles/、platforms/ 的 id）。
    # 传了就落成 story.style_constraint 的可核对参数；只传中文 style_note 时由
    # writing_packs.find_style_by_label 反查包，历史客户端不会因此失效。
    style_pack_id: str = ""
    platform_pack_id: str = ""
    # 叙事视角：第一人称 / 第三人称（或 first / third）。此前只进规划 prompt，
    # 建书后 Story.perspective 恒为 third，章契约的 pov 检查形同虚设。
    perspective: str = ""
    premise: str = ""
    genre: str = ""
    audience: str = ""
    length: str = ""
    outline: list[dict] = []  # [{volume, chapters:[{name, summary}]}]
    bible: dict = {}  # 故事圣经（主角卡/核心冲突/世界观规则/配角/伏笔计划）
    # 规划参数兜底：前端已在 bible 里固化，但脚本/第三方直连也应把目标章数与
    # 每章字数带进建书；否则后台补全会把「首批 16 章」误当成全书目标。
    total_chapters: int = 0
    word_count: int = 0
    dna: str = ""    # 向导已生成的角色DNA档案（原文）；空则服务端生成
    beats: str = ""  # 向导已生成的情绪节拍表（原文）；空则服务端生成
    author_prompt: str = Field(default="", max_length=50_000)
    # 建书来源的创作快照 id（向导/扫榜各自的云端草稿）。
    # 传了就由**本端点在建书成功后同事务标记为 created** —— 不依赖前端
    # 二次 PATCH，因为那条路要靠 localStorage 记住 draftId，一旦丢失
    # （清缓存/换标签页/刷新）快照就永远卡在 pending（2026-09-12 实测 12 条全 pending）。
    draft_id: int | None = None
    auto_write_chapters: int = Field(default=0, ge=0, le=5)
    custom_style_constraint: dict | None = None


def _matching_wizard_prompt(payload: ApplyOutlineIn, draft: object | None) -> str | None:
    """只有完整匹配本次策划案的一句话草稿可用于建书幂等。"""
    if draft is not None and getattr(draft, "kind", None) == "gen_wizard":
        import json

        try:
            saved = json.loads(draft.payload)
            saved_outline = saved.get("outline") or {}
            if (
                isinstance(saved_outline, dict)
                and saved_outline.get("title") == payload.title
                and saved_outline.get("outline") == payload.outline
                and isinstance(saved.get("prompt"), str)
            ):
                return saved["prompt"]
        except (TypeError, ValueError, AttributeError):
            pass
    return None


def _author_prompt_for_apply(payload: ApplyOutlineIn, draft: object | None) -> str:
    """保留原提示词契约：匹配的服务端草稿优先，否则用本次请求。"""
    matched = _matching_wizard_prompt(payload, draft)
    return matched if matched is not None else payload.author_prompt


def _maybe_spawn_batch_write(
    *,
    user: User,
    db: Session,
    story: Story,
    planning_status: str,
    planning_task_id: str | None,
    count: int,
) -> str | None:
    if count <= 0 or planning_status == "failed":
        return None
    try:
        from app.deps import build_task_config_map, get_text_config_for_task
        from app.models.task_model import TASK_AGENT
        from app.services.batch_write import spawn_batch_write_chapters

        cfg = get_text_config_for_task(user, db, task=TASK_AGENT, endpoint_id=None)
        cfg_map = build_task_config_map(user, db)
        wait_id = planning_task_id if planning_status in ("pending", "processing") else None
        return spawn_batch_write_chapters(
            story_id=story.id,
            user_id=str(user.id),
            title=story.title,
            count=count,
            cfg=cfg,
            cfg_map=cfg_map,
            wait_task_id=wait_id,
        )
    except Exception as exc:  # noqa: BLE001 建书本身已落库，自动连写派生失败不阻断返回
        logger.warning("apply_outline(%s) 派生后台连写失败: %s", story.id, exc)
        return None


@router.post("/ai/apply-outline")
async def apply_outline(
    payload: ApplyOutlineIn,
    cfg: TextModelConfig = Depends(get_plan_config),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """向导确认后：按大纲创建真实作品（Story+卷+章+圣经+创作材料），返回 story_id。

    2026-09 统一管线：落库与后台补全收敛到 story_bootstrap 服务（与市场建书共用），
    本路由只负责参数校验与响应组装。
    """
    if not payload.outline:
        raise BadRequest("大纲不能为空")
    if payload.total_chapters > 0 or payload.word_count > 0:
        payload.bible = dict(payload.bible or {})
        if payload.total_chapters > 0:
            payload.bible["total_chapters"] = payload.total_chapters
        if payload.word_count > 0:
            payload.bible["word_count"] = payload.word_count
    profile = resolve_creation_profile(payload.length)
    if payload.length.strip() and profile["length_type"] in ("short", "medium", "long"):
        planned = [ch for vol in payload.outline if isinstance(vol, dict)
                   for ch in (vol.get("chapters") or [])]
        if not planned:
            raise BadRequest(f"{profile['label']}大纲还没有章节，请让 AI 补齐后再建书")
        # 首批不足 10 章不再拒建：规划模型偶尔只给 6 章，但建书后的
        # complete_missing_chapters 会按 total_chapters 继续补。拒建只会逼作者
        # 重新花钱生成；这里只校验已给章节本身是否可用。
        for index, chapter in enumerate(planned, 1):
            if not isinstance(chapter, dict) or not str(chapter.get("name") or "").strip() or not str(chapter.get("summary") or "").strip():
                raise BadRequest(f"第{index}章缺少章名或阶段摘要，请补齐后再建书")
        if profile["length_type"] == "long":
            covered = 0
            for volume in payload.outline:
                if not isinstance(volume, dict):
                    continue
                chapters = volume.get("chapters") or []
                if chapters and not str(volume.get("goal") or "").strip():
                    raise BadRequest(f"覆盖第{covered + 1}章的卷缺少卷目标，请补齐后再建书")
                covered += len(chapters)

    from app.services.story_bootstrap import create_story_from_outline, spawn_post_bootstrap

    def queue_bootstrap(story: Story, bp_volumes: list[dict]) -> tuple[str, str | None]:
        try:
            task_id = spawn_post_bootstrap(
                story.id, user.id, cfg, bible=payload.bible or None,
                bp_volumes=bp_volumes, length_type=story.length_type or "long",
            )
            return "pending", task_id
        except Exception as exc:  # noqa: BLE001 已提交的作品不能伪装成建书失败
            logger.warning("作品 %s 已建成，但规划任务登记失败: %s", story.id, exc, exc_info=True)
            return "failed", None

    draft = None
    if payload.draft_id:
        from app.models.story_draft import StoryDraft

        draft = (
            db.query(StoryDraft)
            .filter(StoryDraft.id == payload.draft_id, StoryDraft.user_id == user.id)
            .populate_existing()
            .with_for_update()
            .first()
        )
    wizard_prompt = _matching_wizard_prompt(payload, draft)
    wizard_draft = draft if wizard_prompt is not None else None
    if wizard_draft is not None:
        if draft.status == "created" and draft.story_id:
            existing = db.query(Story).filter(Story.id == draft.story_id, Story.user_id == user.id, Story.deleted_at.is_(None)).first()
            if existing is None:
                raise Conflict("创作快照已标记建书，但对应作品不存在，请检查书架")
            from app.services.story_service import get_story_bible

            expected_bible = dict(payload.bible or {})
            if wizard_prompt.strip():
                expected_bible["author_prompt"] = wizard_prompt.strip()
            if payload.style_note.strip() and not expected_bible.get("style_notes"):
                expected_bible["style_notes"] = payload.style_note.strip()
            existing_bible = get_story_bible(db, existing.id) or {}
            # 建书会补写 creation_spec/style_notes/platform 等服务端派生字段；
            # 幂等重试只核对“本次 payload 要求的内容”是否仍在，不做全对象相等。
            bible_changed = any(
                existing_bible.get(key) != value
                for key, value in expected_bible.items()
            )
            if (
                existing.title != (payload.title or "未命名故事").strip()
                or existing.description != payload.premise.strip()[:500]
                or bible_changed
            ):
                raise Conflict("这份创作快照已建书，但本次规划与原作品不同；请打开原作品或生成新快照")
            from app.services.task_manager import TaskManager, TaskStatus

            tasks = TaskManager().list_tasks("story_bootstrap", limit=1000, user_id=str(user.id))
            latest = next((task for task in tasks if task.metadata.get("story_id") == existing.id), None)
            if latest is None or latest.status == TaskStatus.FAILED:
                planning_status, planning_task_id = queue_bootstrap(existing, [])
            elif latest.status == TaskStatus.COMPLETED:
                planning_status, planning_task_id = "completed", latest.task_id
            else:
                planning_status, planning_task_id = "pending", latest.task_id
            batch_write_task_id = _maybe_spawn_batch_write(
                user=user,
                db=db,
                story=existing,
                planning_status=planning_status,
                planning_task_id=planning_task_id,
                count=payload.auto_write_chapters,
            )
            res_existing = {
                "story_id": existing.id, "chapter_count": 1,
                "planning_status": planning_status, "planning_task_id": planning_task_id,
            }
            if batch_write_task_id is not None:
                res_existing["batch_write_task_id"] = batch_write_task_id
            return res_existing
        if draft.status != "pending":
            raise Conflict("这份创作快照不能再次建书")

    story, bp_volumes = await create_story_from_outline(
        db,
        user,
        title=payload.title,
        premise=payload.premise,
        genre=payload.genre,
        audience_raw=payload.audience,
        length_raw=payload.length,
        style_note=payload.style_note,
        style_pack_id=payload.style_pack_id,
        platform_pack_id=payload.platform_pack_id,
        perspective=payload.perspective,
        outline_vols=payload.outline,
        bible=payload.bible or None,
        dna=payload.dna,
        beats=payload.beats,
        author_prompt=wizard_prompt if wizard_prompt is not None else payload.author_prompt,
        source_draft=wizard_draft,
        custom_style_constraint=payload.custom_style_constraint,
    )
    # 后台补全失败不能把已提交的作品伪装成“建书失败”。
    planning_status, planning_task_id = queue_bootstrap(story, bp_volumes)

    # 一句话草稿与作品已由 create_story_from_outline 同事务落库；市场候选旧快照
    # 可能代表一组候选，不能当作单本书的幂等键，这里仅保留它原有的状态标记。
    #
    # 为什么放服务端而不是让前端再发一次 PATCH：前端那条路依赖 localStorage
    # 记住 draftId（App.tsx 读 LS_KEYS.genWizardDraftId / MarketFlow 用 draftId），
    # 一旦 localStorage 丢失（清缓存/换标签页/刷新），建书照常成功但快照永远卡在
    # pending —— 首页「创作动态」会持续堆积"未完成"记录，用户以为什么都没建成。
    # 2026-09-12 实测：/api/story-drafts 12 条全部 pending，含同一本书的 3 条重复草稿。
    if payload.draft_id and wizard_draft is None and draft is not None and draft.kind != "gen_wizard":
        try:
            if draft is not None:
                draft.status = "created"
                draft.story_id = story.id
                db.commit()
                logger.info("创作快照 %s 已标记 created → story %s", draft.id, story.id)
            else:
                logger.warning("创作快照不存在或不属于当前用户: draft_id=%s", payload.draft_id)
        except Exception:  # noqa: BLE001 — 标记失败不得影响建书本身
            db.rollback()
            logger.warning("标记创作快照失败（不影响建书）: draft_id=%s", payload.draft_id, exc_info=True)

    # chapter_count：实际落库章数（规划与实体分离——只建第 1 章，规划在大纲/蓝图）
    from shared.models.chapter import Chapter as ChapterModelCount

    actual_chapters = (
        db.query(ChapterModelCount).filter(ChapterModelCount.story_id == story.id).count()
    )
    batch_write_task_id = _maybe_spawn_batch_write(
        user=user,
        db=db,
        story=story,
        planning_status=planning_status,
        planning_task_id=planning_task_id,
        count=payload.auto_write_chapters,
    )
    res_created = {
        "story_id": story.id, "chapter_count": actual_chapters,
        "planning_status": planning_status, "planning_task_id": planning_task_id,
    }
    if batch_write_task_id is not None:
        res_created["batch_write_task_id"] = batch_write_task_id
    return res_created


class BeatsPreviewIn(BaseModel):
    guidance: str = ""


def _summarize_beats_three_lines(beats: str, fallback_summary: str) -> tuple[str, str, str]:
    """把长节拍卡提炼成写前 3 行戏眼，供作者 5 秒核对/微调。"""
    lines = [line.strip() for line in (beats or "").splitlines() if line.strip()]
    cast_lines = [
        line.replace("人物·", "", 1)
        for line in lines
        if line.startswith("人物·")
    ][:3]
    conflict_lines = [
        line
        for line in lines
        if line.startswith(("对话场景·", "价值转折：", "必须的选择与代价：", "信息变化："))
    ][:3]
    hook_line = next(
        (line.replace("章末钩子：", "", 1) for line in lines if line.startswith("章末钩子：")),
        "",
    )
    cast_boundary = "；".join(cast_lines) or "主角与当前场景出场人物按前文已知信息交互"
    conflict_turn = "；".join(conflict_lines) or (fallback_summary or "推进本章核心冲突与人物抉择")
    ending_hook = hook_line or "收在具体动作、对话或新的悬念线索上"
    return cast_boundary, conflict_turn, ending_hook


@router.post("/ai/stories/{story_id}/chapters/{chapter_number}/beats-preview")
async def preview_chapter_beats(
    story_id: int,
    chapter_number: int,
    payload: BeatsPreviewIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """非破坏性生成/读取写前 3 行戏眼（会写入同输入缓存，开写时可直接复用不重复花钱）。"""
    from types import SimpleNamespace
    from app.deps import build_task_config_map, get_text_config_for_task
    from app.models.task_model import TASK_WRITE
    from app.services.conversation_tools.deps import _ConvDeps
    from app.services.conversation_tools.writing._beats import _get_or_generate_beats
    from app.services.conversation_tools.writing._context import _load_chapter_context

    if chapter_number < 1:
        raise BadRequest("章号须从 1 开始")
    story = (
        db.query(Story)
        .filter(Story.id == story_id, Story.user_id == user.id, Story.deleted_at.is_(None))
        .first()
    )
    if story is None:
        raise NotFound("作品不存在")

    cfg = get_text_config_for_task(user, db, task=TASK_WRITE, endpoint_id=None)
    if cfg is None:
        raise BadRequest("请先配置写作模型后再预览戏眼")
    cfg_map = build_task_config_map(user, db)
    ctx = SimpleNamespace(
        deps=_ConvDeps(
            story_id=story.id,
            user_id=user.id,
            cfg=cfg,
            cfg_map=cfg_map,
        )
    )
    info = await _load_chapter_context(ctx, chapter_number)
    beats = await _get_or_generate_beats(
        ctx,
        cfg,
        chapter_number=chapter_number,
        info=info,
        guidance=(payload.guidance or "").strip(),
    )
    cast_boundary, conflict_turn, ending_hook = _summarize_beats_three_lines(
        beats, info.get("summary", ""),
    )
    return {
        "ok": True,
        "chapter_number": chapter_number,
        "chapter_title": info.get("title") or f"第{chapter_number}章",
        "cast_boundary": cast_boundary,
        "conflict_turn": conflict_turn,
        "ending_hook": ending_hook,
        "raw_beats": beats,
    }
