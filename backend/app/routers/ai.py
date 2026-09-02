"""AI 写作路由：聊天 / 续写 / 内联补全 / 选区辅助 / 全文生成 / 导入。"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.background import spawn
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
def ai_assist(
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
            # 问答是短任务，推理思考纯属延迟（首字 90s+），直接禁用
            disable_reasoning=True,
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

    # 成本可视化：对话里的 LLM 调用归属到当前章节
    from app.services.usage_tracker import UsageScope, usage_scope_ctx

    usage_scope_ctx.set(
        UsageScope(story_id=chapter.story_id, chapter_number=chapter.chapter_number)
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
    platform: str = ""      # 目标平台/赛道：番茄/七猫/起点/掌阅/纯文学/征文
    golden_finger: str = ""  # 金手指机制/限制/代价（商业网文必问）
    reference_work: str = ""  # 参考作品（写法/气质参照）
    total_chapters: int = 0   # 总章数规格（长篇规划用，可选）


_GEN_OUTLINE_SYSTEM = """你是一位资深网文策划编辑。根据用户的创作需求，先产出作品策划案（故事圣经+大纲），不要写正文。

输出严格 JSON（无 markdown 标记），格式：
{
  "title": "作品标题（4-10字）",
  "style_note": "一句话说明本书文风（如：热血爽文，短句推进，打脸直接）",
  "premise": "一段100-150字的开篇概要：主角是谁、什么处境、开篇发生什么、落在哪个点（给用户确认用）",
  "bible": {
    "platform": "目标平台/赛道：番茄、七猫（免费快节奏）；起点、掌阅（付费订阅）；纯文学、征文（文学模式）",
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
      "mannerism": "标志性小动作：放松/紧绷/失控三种状态各一句话",
      "senses": "固定感知清单：紧张/饿/疼时的身体反应（2-3种，后续章节复用不重造）"
    },
    "core_conflict": "主线核心矛盾（谁vs谁、为什么、赌注是什么，30-60字）",
    "mainline": {
      "opening": "开局方向：前几章要达成的钩子（20-40字）",
      "midpoint": "中期转折：故事中段的大变化（20-40字）",
      "ending": "结局方向：主角最终要抵达哪里（20-40字）"
    },
    "world_rules": ["世界观关键规则1（必须是影响剧情的硬规则）", "规则2", "规则3"],
    "supporting_cast": [
      {"name": "关键配角名", "role": "身份/与主角关系（关系性质必须明确，如宿敌/暗恋对象/旧识，不得含糊）", "function": "在主线中的作用（20-40字）", "contempt": "轻蔑台词习惯（反派角色填写，如'就你？'）"}
    ],
    "emotion_agents": [
      {"name": "情绪代理人名", "feedback": "负责的反馈功能（震惊传播/迪化认可/后悔等）", "habit": "激动时的口头禅或动作"}
    ],
    "foreshadowing_plan": [
      {"seed": "伏笔内容（20-30字）", "setup_chapter": 1, "payoff": "回收方式（20-30字）", "payoff_chapter": 5}
    ]
  },
  "outline": [
    {"volume": "卷名（如：第一卷 废柴的逆袭）", "chapters": [
      {"name": "章节名（4-10字）", "summary": "本章阶段定位（如：铺垫/冲突爆发/高潮/反转），可为空；不要编具体剧情——具体剧情写每章前结合前文现场规划"}
    ]}
  ]
}

规则：
- 短篇：1卷3-6章；长篇：2-4卷，每卷4-8章
- 大纲只定方向和节奏：章节名+阶段定位即可，禁止编造具体剧情细节（建书时还没有前文，
  拍脑袋写的剧情必然空洞重复；具体剧情由写作时结合前文现场规划）
- 故事圣经是全书的地基：主角卡（含恐惧/渴望/行为驱动/说话节奏/小动作/固定感知清单）、
  核心冲突、主线三段式、世界观规则、配角、情绪代理人、伏笔计划必须具体、相互咬合，不得空泛套话
- 商业网文（番茄/七猫/起点/掌阅）必须指定 1-2 名有名有姓的情绪代理人；反派配角必须写明轻蔑台词习惯
- 世界观规则只写「影响剧情的硬规则」，不写无关摆设
- 伏笔计划 3-5 条，setup/payoff 章节号必须在大纲范围内
- 章节名和剧情要具体（谁做了什么、发生了什么），不要空泛
- 首章必须是黄金开局（冲突/钩子直接给足）
- 角色出场纪律：大纲各章只安排该章场景实际出场的人物；关键配角/大反派必须安排
  到合理的登场章（如中后期），前几章剧情不得提前出现未登场角色的名字或暗示身份
- 用户给了主角/开头场景/视角/字数信息时，必须严格遵循，不得自创
"""


@router.post("/ai/gen-outline")
def gen_outline(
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
        parts.append(f"总章数规格：约{payload.total_chapters}章（大纲的卷章数必须与此对齐）")
    if payload.adjust.strip():
        parts.append(f"用户调整意见（必须遵循）：{payload.adjust.strip()}")
    user_content = "\n".join(parts)

    async def gen():
        async for delta in stream_with_system(
            [{"role": "user", "content": user_content}],
            cfg,
            system_prompt=_GEN_OUTLINE_SYSTEM,
            max_tokens=4096,
            # 全书规划是结构化 JSON 任务，禁用推理思考：
            # 推理模型思考阶段长达 90-150s 且不吐字，前端只能干等；禁用后首字秒出。
            disable_reasoning=True,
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
def gen_chapter(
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
def gen_revise(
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
            # 改稿是执行类任务，禁令已写清，无需推理思考
            disable_reasoning=True,
        ):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/ai/gen-materials ───────────────────────
class GenMaterialsIn(BaseModel):
    title: str = ""
    bible: dict = {}
    outline: list[dict] = []


class GenMaterialsOut(BaseModel):
    dna: str = ""
    beats: str = ""


@router.post("/ai/gen-materials")
async def gen_materials(
    payload: GenMaterialsIn,
    cfg: TextModelConfig = Depends(get_text_config),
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

    base = (
        f"书名：《{payload.title}》\n\n"
        f"故事圣经：\n{str(payload.bible)[:3000]}\n\n"
        f"大纲：\n{_outline_text(payload.outline)}"
    )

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
    cfg: TextModelConfig = Depends(get_text_config),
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
    cfg: TextModelConfig = Depends(get_text_config),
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
    cfg: TextModelConfig = Depends(get_text_config),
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
    title: str = ""
    style_note: str = ""
    premise: str = ""
    genre: str = ""
    audience: str = ""
    length: str = ""
    outline: list[dict] = []  # [{volume, chapters:[{name, summary}]}]
    bible: dict = {}  # 故事圣经（主角卡/核心冲突/世界观规则/配角/伏笔计划）
    dna: str = ""    # 向导已生成的角色DNA档案（原文）；空则服务端生成
    beats: str = ""  # 向导已生成的情绪节拍表（原文）；空则服务端生成


@router.post("/ai/apply-outline")
async def apply_outline(
    payload: ApplyOutlineIn,
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """向导确认后：按大纲创建真实作品（Story+卷+章+圣经+创作材料），返回 story_id。

    创作材料（角色DNA档案/情绪节拍表/确认表）按 novel-writer 规范生成存入
    craft_docs——一句话建书就得到完整规划文件，写章时由创作材料锚点注入。
    """
    if not payload.outline:
        raise BadRequest("大纲不能为空")

    from app.models.story import Volume as VolumeModel

    # 向导传中文枚举，归一化为标准枚举值（与 length_type 同策略）
    audience_raw = (payload.audience or "").strip()
    audience = {"男频": "male", "女频": "female", "全频": "all"}.get(audience_raw, audience_raw)

    story = Story(
        user_id=user.id,
        title=(payload.title or "未命名故事").strip(),
        description=(payload.premise or "").strip()[:500],
        genre=(payload.genre or "其他").strip(),
        audience=audience,
        # 向导传的是中文「长篇/短篇」，归一化为标准枚举值
        length_type=("short" if "短" in (payload.length or "") else "long"),
        style_constraint=(
            json.dumps({"tone": (payload.style_note or "").strip()}, ensure_ascii=False)
            if payload.style_note else None
        ),
    )
    db.add(story)
    db.flush()

    # 创建卷（组织结构全部保留），同时把大纲序列化为大纲树存入 story.plots，
    # 供 AI 对话的 get_story_outline 工具读取（撰写新章节前对齐情节计划）。
    # 规划与实体分离：大纲/蓝图是「计划」（完整保留），chapters 表只落库
    # 「真实出现的章」——仅第 1 章作为写作起点，其余章写完一章动态创建
    # （create_next_chapter 按大纲/蓝图取标题与概要），目录不再刷预建空章。
    from app.services.outline_service import serialize_outline
    outline_nodes: list[dict] = []
    node_order = 0
    chapter_index = 0
    bp_volumes: list[dict] = []
    first_chapter_created = False
    for vi, vol in enumerate(payload.outline, 1):
        volume_title = (vol.get("volume") or f"第{vi}卷").strip()
        v = VolumeModel(
            story_id=story.id,
            title=volume_title,
            volume_number=vi,
        )
        db.add(v)
        db.flush()
        vid = f"n_v{vi}"
        outline_nodes.append({"id": vid, "text": volume_title, "order": node_order, "parentId": None})
        node_order += 1
        bp_vol = {"volume": volume_title, "chapters": []}
        bp_volumes.append(bp_vol)
        for ch in vol.get("chapters", []):
            chapter_index += 1
            from app.models.chapter import Chapter as ChapterModel
            ch_name = (ch.get("name") or f"第{chapter_index}章").strip()
            ch_summary = (ch.get("summary") or "").strip()
            if not first_chapter_created:
                c = ChapterModel(
                    user_id=user.id,
                    story_id=story.id,
                    volume_id=v.id,
                    chapter_number=chapter_index,
                    title=ch_name,
                    novel_content="",
                    content_source="manual",
                )
                db.add(c)
                first_chapter_created = True
            outline_nodes.append({
                "id": f"n_v{vi}_c{chapter_index}",
                "text": f"{ch_name}：{ch_summary}" if ch_summary else ch_name,
                "order": node_order,
                "parentId": vid,
            })
            node_order += 1
            bp_vol["chapters"].append({"number": chapter_index, "name": ch_name, "summary": ch_summary})
    if outline_nodes:
        story.plots = serialize_outline(outline_nodes)

    # 故事圣经落库：AnalysisResult(story_bible)——写引擎每章写作时读取注入，
    # 是全书的设定地基（图谱事实层随章节累积，圣经保证起点质量）。
    if payload.bible:
        from app.models.analysis_result import AnalysisResult

        bible_text = json.dumps(payload.bible, ensure_ascii=False)
        summary = (payload.bible.get("core_conflict") or "故事设定")[:80]
        db.add(AnalysisResult(
            story_id=story.id,
            chapter_id=None,
            analysis_type="story_bible",
            summary=summary,
            payload=bible_text,
            findings_count=0,
        ))

    # 创作蓝图：向导素材（圣经+大纲）零 LLM 落库——一句话建书就有蓝图
    from app.services.blueprint_service import blueprint_from_materials
    from app.services import blueprint_service as _bp_svc

    _bp_wc = None
    if isinstance(payload.bible, dict):
        _wc = payload.bible.get("word_count")
        if isinstance(_wc, (int, float)) and _wc > 0:
            _bp_wc = int(_wc)
    _bp = blueprint_from_materials(
        payload.bible or None,
        bp_volumes,
        [],
        length_type=story.length_type or "long",
        target_words=_bp_wc,
    )
    _bp["spec"]["total_chapters"] = chapter_index
    _bp["progress"]["written_chapters"] = 0
    _bp["progress"]["next_entry"] = "第1章"
    if bp_volumes and bp_volumes[0]["chapters"]:
        _bp["progress"]["current_volume"] = bp_volumes[0]["volume"]
    _bp_svc.save_story_blueprint(db, story.id, _bp)

    # 一句话建书 → 完整蓝图：后台 AI 整理（圣经+大纲 → 10区块全量），失败静默保留骨架
    async def _spawn_full_blueprint():
        from app.core.database import SessionLocal as _SL
        from app.services.blueprint_service import parse_blueprint_materials

        try:
            bible_txt = json.dumps(payload.bible, ensure_ascii=False) if payload.bible else ""
            outline_txt = "\n\n".join(
                f"### {v.get('volume', '')}\n" + "\n".join(
                    f"- {c.get('name', '')}：{c.get('summary', '')}"
                    for c in (v.get("chapters") or []) if isinstance(c, dict)
                )
                for v in bp_volumes if isinstance(v, dict)
            )
            mats: dict[str, str] = {}
            if bible_txt:
                mats["总体结构"] = bible_txt
            if outline_txt:
                mats["卷章大纲"] = outline_txt
            if not mats:
                return
            full = await parse_blueprint_materials(mats, cfg, story.length_type or "long")
            with _SL() as _db:
                _bp_svc.save_story_blueprint(_db, story.id, full)
                _db.commit()
            logger.info("建书后完整蓝图已生成 story=%s", story.id)
        except Exception as _exc:  # noqa: BLE001 失败保留骨架，不阻塞建书
            logger.warning("建书完整蓝图生成失败 story=%s: %s", story.id, _exc)

    spawn(_spawn_full_blueprint(), name=f"blueprint-full-{story.id}")

    # 创作材料生成（novel-writer 规范）：角色DNA档案 + 情绪节拍表 + 确认表。
    # 失败静默降级（材料可之后在工作流页手动补），不阻断建书。
    from app.models.craft_doc import CraftDoc
    from app.services.craft_material_generator import (
        build_confirmation_doc,
        generate_craft_materials,
    )

    word_count = int(payload.bible.get("word_count") or 0)
    db.add(CraftDoc(
        user_id=user.id,
        story_id=story.id,
        kind="confirmation",
        title="故事规划确认表",
        content=build_confirmation_doc(
            title=story.title, bible=payload.bible, word_count=word_count
        ),
    ))
    materials = {
        "dna": payload.dna.strip(),
        "beats": payload.beats.strip(),
    }
    # 向导没传（旧流程/直接调用）：服务端生成
    if not materials["dna"] or not materials["beats"]:
        gen = await generate_craft_materials(
            cfg,
            title=story.title,
            bible=payload.bible,
            outline=payload.outline,
        )
        if not materials["dna"]:
            materials["dna"] = gen.get("dna", "")
        if not materials["beats"]:
            materials["beats"] = gen.get("beats", "")
    for kind, title in (("dna", "角色DNA档案"), ("beats", "情绪节拍表")):
        content = materials.get(kind)
        if content:
            db.add(CraftDoc(
                user_id=user.id,
                story_id=story.id,
                kind=kind,
                title=title,
                content=content,
            ))

    db.commit()

    # 图谱种子（世界观即圣经）：把故事圣经直接写入分析引擎图谱（第0章设定事实），
    # 世界观页立刻有内容，AI 写章从图谱读设定——单一事实源。
    # 失败静默降级（圣经仍落库可兜底），不阻断建书。
    if payload.bible:
        spawn(_seed_bible_to_graph(str(story.id), payload.bible), name="seed-bible-graph")

    # 卷纲/章纲补全：一句话建书的蓝图骨架卷级 goal/climax 为空——
    # 建书时同步补全一次（LLM），保证新书蓝图完整（卷纲+未写章纲）；失败静默降级。
    try:
        from app.services.blueprint_service_addon import complete_missing_chapters

        await complete_missing_chapters(db, story.id, cfg)
    except Exception as exc:  # noqa: BLE001 补全失败不阻断建书
        logger.warning("卷纲补全失败 story=%s: %s", story.id, exc)
        db.rollback()

    # chapter_count：实际落库章数（规划与实体分离——只建第 1 章，规划在大纲/蓝图）
    from app.models.chapter import Chapter as ChapterModelCount

    actual_chapters = (
        db.query(ChapterModelCount).filter(ChapterModelCount.story_id == story.id).count()
    )
    return {"story_id": story.id, "chapter_count": actual_chapters}


async def _seed_bible_to_graph(novel_id: str, bible: dict) -> None:
    """调用分析引擎的图谱种子（后台执行，不阻塞建书响应）。"""
    try:
        from app.core.analysis_engine import ensure_analysis_engine_importable

        ensure_analysis_engine_importable()
        from src.services.graph_seed import seed_bible_to_graph

        await seed_bible_to_graph(novel_id, bible)
    except Exception as exc:
        logger.warning("图谱种子执行失败 story=%s: %s", novel_id, exc)
