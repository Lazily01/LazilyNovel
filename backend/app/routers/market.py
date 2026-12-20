"""市场扫榜：榜单 → 标杆拆解 → 新书设定候选 → 一键建书。

数据流：
1. GET /rank    —— 七猫 / 番茄 / 起点榜单（node 脚本）
2. GET /book    —— 标杆书详情 + 前 3 章原文（同一脚本，归档于拆解）
3. POST /dissect     —— LLM 拆解爽感骨架（换皮不换骨）
4. POST /candidates  —— LLM 产出 3 个新书设定候选
5. POST /create-story —— 选定候选落库：Story + 第一卷 + 第 1 章 + 设定文档
"""
from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy.orm import Session

from app.core.background import spawn
from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_plan_config
from app.exceptions import BadRequest, UpstreamError
from shared.models.user import User
from app.services import market_service
from app.services.prompts import (
    MARKET_CANDIDATES_SYSTEM,
    MARKET_CANDIDATES_USER,
    MARKET_DISSECT_SYSTEM,
    MARKET_DISSECT_USER,
)
from app.services.story_service import serialize_story
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

logger = get_logger("routers.market")

router = APIRouter(prefix="/api/market", tags=["market"], dependencies=[Depends(get_current_user)])


# ─── 请求体 ────────────────────────────────────────────

class DissectIn(BaseModel):
    """标杆书数据（前端从 /book 拿到后原样传回，避免后端重复抓取）。"""
    title: str
    author: str = ""
    intro: str = ""
    chapters: list[dict] = Field(default_factory=list)  # [{n, title, text}]


class CandidatesIn(BaseModel):
    """拆解结果（前端从 /dissect 拿到后传回）。"""
    book_title: str
    book_author: str = ""
    book_intro: str = ""  # 标杆书 intro，用于展示级相似度兜底（可选）
    dissection: dict = Field(default_factory=dict)
    candidate_count: int = Field(default=3, ge=2, le=3)


class CreateStoryIn(BaseModel):
    """选定候选建书。outline = 设定文档 + 前 3 章大纲。"""
    title: str
    genre: str = ""
    description: str = ""
    outline: str = ""


_NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _DissectItem(BaseModel):
    key: _NonBlank
    label: _NonBlank
    passed: bool
    conclusion: _NonBlank
    detail: _NonBlank


class _Dissection(BaseModel):
    items: list[_DissectItem] = Field(min_length=6, max_length=6)
    skeleton: _NonBlank
    avoid: str


class _Candidate(BaseModel):
    genre: _NonBlank
    title: _NonBlank
    hook: _NonBlank
    hero: _NonBlank
    golden_finger: _NonBlank
    supporting: _NonBlank
    chapters: list[_NonBlank] = Field(min_length=3, max_length=3)


class _Candidates(BaseModel):
    candidates: list[_Candidate]
    reasoning: str = ""


# ─── LLM JSON 解析（容错管线：围栏 / 前后缀文字 / 截断 / 非法转义） ──

def _parse_llm_json(raw: str, label: str) -> Any:
    try:
        return parse_llm_json(raw)
    except LLMJSONParseError as exc:
        raise UpstreamError(f"{label} 返回的不是合法 JSON") from exc


def _parse_dissection(raw: str) -> dict[str, Any]:
    try:
        data = _Dissection.model_validate(_parse_llm_json(raw, "拆解"))
    except ValidationError as exc:
        raise UpstreamError("拆解结果缺少必要的六项批注，请重试") from exc
    if len(data.items) != 6 or len({item.key for item in data.items}) != 6:
        raise UpstreamError("拆解结果不是六项独立批注，请重试")
    return data.model_dump()


def _parse_candidates(raw: str, expected_count: int) -> dict[str, Any]:
    try:
        data = _Candidates.model_validate(_parse_llm_json(raw, "新书设定候选"))
    except ValidationError as exc:
        raise UpstreamError("新书候选缺少必要设定或前三章钩子，请重试") from exc
    if len(data.candidates) != expected_count:
        raise UpstreamError(f"模型只返回 {len(data.candidates)} 份候选，要求 {expected_count} 份，请重试")
    return data.model_dump()


def _chapter_block(chapters: list[dict]) -> str:
    blocks = []
    for c in chapters:
        blocks.append(f"【第{c.get('n', '?')}章 {c.get('title', '')}】\n{c.get('text', '')}")
    return "\n\n".join(blocks)


# ─── 榜单 / 抓书 ───────────────────────────────────────

@router.get("/rank")
async def get_rank(
    platform: str = "qimao",
    sex: str = "boy",
    type: str = "new",
    time: str = "date",
    top: int = 20,
    category: str = "",
    force: bool = False,
):
    if platform not in ("qimao", "fanqie", "qidian"):
        raise BadRequest("platform 仅支持 qimao / fanqie / qidian")
    if sex not in ("boy", "girl"):
        raise BadRequest("sex 仅支持 boy / girl")
    if type not in ("new", "hot"):
        raise BadRequest("type 仅支持 new / hot")
    if time not in ("date", "month"):
        raise BadRequest("time 仅支持 date / month")
    if not 5 <= top <= 50:
        raise BadRequest("top 取值范围 5~50")
    if category and (len(category) > 60 or not re.fullmatch(r"[\w\u4e00-\u9fff-]+", category)):
        raise BadRequest("category 格式不正确")
    return await market_service.fetch_rank(
        platform=platform, sex=sex, type_=type, time_=time, top=top,
        category=category, force=force,
    )


@router.get("/book/{book_id}")
async def get_book(
    book_id: str,
    platform: str = "qimao",
    chapters: int = 3,
    force: bool = False,
):
    # 七猫/起点是 8~10 位，番茄的 book_id 已增长到 19 位。
    if not re.fullmatch(r"\d{4,20}", book_id):
        raise BadRequest("book_id 格式不正确")
    if platform not in ("qimao", "fanqie", "qidian"):
        raise BadRequest("platform 仅支持 qimao / fanqie / qidian")
    if not 3 <= chapters <= 10:
        raise BadRequest("chapters 取值范围 3~10")
    return await market_service.fetch_book(
        book_id, platform=platform, chapters=chapters, force=force,
    )


# ─── LLM 拆解 / 候选 ───────────────────────────────────

@router.post("/dissect")
async def dissect_book(
    body: DissectIn,
    cfg: TextModelConfig = Depends(get_plan_config),
    user: User = Depends(get_current_user),
):
    """拆解标杆书（后台任务）：立即返回 task_id，完成后任务 result.dissection。"""
    if not body.chapters or any(not isinstance(c.get("text"), str) or not c["text"].strip() for c in body.chapters):
        raise BadRequest("章节原文不完整，请重新抓取标杆书后再拆解")
    from app.services.task_manager import TaskManager, TaskStatus

    tm = TaskManager()
    # 章节原文不入任务 metadata（避免用户文本持久化膨胀）；run 闭包直接持有 body
    task_id = tm.create_task(
        "market_dissect",
        metadata={
            "title": body.title,
            "author": body.author,
            "intro": body.intro or "",
            "chapter_count": len(body.chapters),
        },
        user_id=str(user.id),
    )

    async def run() -> None:
        try:
            user_prompt = MARKET_DISSECT_USER.format(
                count=len(body.chapters),
                title=body.title,
                author=body.author,
                intro=body.intro or "（无）",
                chapters=_chapter_block(body.chapters),
            )
            tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=25, message="正在拆解爽感骨架…")
            raw = await complete_chat(
                [{"role": "system", "content": MARKET_DISSECT_SYSTEM},
                 {"role": "user", "content": user_prompt}],
                cfg,
                max_tokens=4096,
                disable_reasoning=True,
            )
            data = _parse_dissection(raw)
            tm.complete_task(task_id, result={"dissection": data})
        except Exception as exc:
            logger.warning("market dissect failed: %s", exc)
            tm.fail_task(task_id, str(exc))

    spawn(run(), name=f"market_dissect_{task_id}")
    return {"task_id": task_id, "status": "processing"}


@router.post("/candidates")
async def generate_candidates(
    body: CandidatesIn,
    cfg: TextModelConfig = Depends(get_plan_config),
    user: User = Depends(get_current_user),
):
    """生成新书设定候选（后台任务）：立即返回 task_id，完成后任务 result.candidates。"""
    from app.services.task_manager import TaskManager, TaskStatus

    tm = TaskManager()
    # dissection 大块不进任务 metadata；run 闭包直接持有 body
    task_id = tm.create_task(
        "market_candidates",
        metadata={
            "book_title": body.book_title,
            "book_author": body.book_author,
            "candidate_count": body.candidate_count,
        },
        user_id=str(user.id),
    )

    async def run() -> None:
        try:
            items = (body.dissection or {}).get("items") or []
            items_summary = "\n".join(
                f"- {i.get('label', '?')}：{'通过' if i.get('passed') else '未通过'}，"
                f"{i.get('conclusion', '')}（依据：{i.get('detail', '')}）"
                for i in items
            ) or "（无拆解数据）"
            skeleton = (body.dissection or {}).get("skeleton") or "（无）"
            avoid = (body.dissection or {}).get("avoid") or "（无）"
            user_prompt = MARKET_CANDIDATES_USER.format(
                count=body.candidate_count,
                title=body.book_title,
                author=body.book_author,
                items_summary=items_summary,
                skeleton=skeleton,
                avoid=avoid,
            )
            system_prompt = MARKET_CANDIDATES_SYSTEM.format(count=body.candidate_count)
            tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=20, message="正在生成新书候选…")
            raw = await complete_chat(
                [{"role": "system", "content": system_prompt},
                 {"role": "user", "content": user_prompt}],
                cfg,
                max_tokens=4096,
                disable_reasoning=True,
            )
            data = _parse_candidates(raw, body.candidate_count)

            # 展示级防抄袭相似度：候选 vs 标杆（不阻断；embedding 不可用降级为 null）
            try:
                from app.services.similarity_service import score_candidates_against_benchmark

                benchmark_text = "\n".join(
                    p
                    for p in [
                        (body.book_intro or "").strip(),
                        ((body.dissection or {}).get("skeleton") or "").strip(),
                    ]
                    if p
                )
                cands = (data or {}).get("candidates") or []
                cand_texts = [
                    "\n".join(
                        str(c.get(k) or "")
                        for k in ("title", "hook", "hero", "golden_finger")
                    )
                    for c in cands
                ]
                scores = await score_candidates_against_benchmark(benchmark_text, cand_texts)
                for c, sim in zip(cands, scores):
                    if sim is not None:
                        c["similarity"] = sim
            except Exception as exc:
                logger.warning("market candidates 相似度打分跳过: %s", exc)

            tm.complete_task(task_id, result={"candidates": data})
        except Exception as exc:
            logger.warning("market candidates failed: %s", exc)
            tm.fail_task(task_id, str(exc))

    spawn(run(), name=f"market_candidates_{task_id}")
    return {"task_id": task_id, "status": "processing"}


# ─── 一键建书（兼容入口：已统一走 story_bootstrap 管线） ──

@router.post("/create-story")
async def create_story_from_candidate(
    body: CreateStoryIn,
    cfg: TextModelConfig = Depends(get_plan_config),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """旧直建书入口（保留兼容）：候选文本 → 统一 story_bootstrap 管线落库。

    2026-09 起前端候选拍板改为预填一句话向导、走 /ai/apply-outline 统一规划；
    本端点供旧客户端/脚本兜底——落库与后台补全与向导完全同源（此前 market
    自带一份复制实现 _spawn_full_plan，已删除）。
    """
    title = body.title.strip()
    if not title:
        raise BadRequest("书名不能为空")
    if len(title) > 255:
        raise BadRequest("书名过长")
    genre = (body.genre or "").strip()[:40]  # Story.genre 为 varchar(40)，超长截断

    from app.services.story_bootstrap import (
        bible_from_candidate,
        create_story_from_outline,
        outline_volumes_from_text,
        spawn_post_bootstrap,
    )

    outline_vols = outline_volumes_from_text(body.outline)
    if not outline_vols:
        raise BadRequest("大纲不能为空（需包含「第N章：概要」行）")

    bible = bible_from_candidate(body.description or "")
    hook = next(
        (ln.strip() for ln in (body.description or "").splitlines() if ln.strip()), ""
    )

    story, bp_volumes = await create_story_from_outline(
        db,
        user,
        title=title,
        premise=hook,
        genre=genre,
        audience_raw="全频",
        length_raw="长篇",
        outline_vols=outline_vols,
        bible=bible,
    )
    logger.info("market: created story %s (id=%s) for user %s", title, story.id, user.id)

    # 后台补全（完整蓝图→卷章补全→图谱种子）：与向导同源，登记任务可观测
    spawn_post_bootstrap(
        story.id,
        user.id,
        cfg,
        bible=bible,
        bp_volumes=bp_volumes,
        length_type=story.length_type or "long",
    )

    return serialize_story(story)
