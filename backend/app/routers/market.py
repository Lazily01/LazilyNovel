"""市场扫榜：榜单 → 标杆拆解 → 新书设定候选 → 一键建书。

数据流：
1. GET /rank    —— 七猫榜单（node 脚本，纯 HTTP）
2. GET /book    —— 标杆书详情 + 前 3 章原文（同一脚本，归档于拆解）
3. POST /dissect     —— LLM 拆解爽感骨架（换皮不换骨）
4. POST /candidates  —— LLM 产出 3 个新书设定候选
5. POST /create-story —— 选定候选落库：Story + 第一卷 + 第 1 章 + 设定文档
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.background import spawn
from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_text_config
from app.exceptions import BadRequest, UpstreamError
from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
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
    dissection: dict = Field(default_factory=dict)
    candidate_count: int = Field(default=3, ge=2, le=3)


class CreateStoryIn(BaseModel):
    """选定候选建书。outline = 设定文档 + 前 3 章大纲。"""
    title: str
    genre: str = ""
    description: str = ""
    outline: str = ""


# ─── LLM JSON 解析（容错管线：围栏 / 前后缀文字 / 截断 / 非法转义） ──

def _parse_llm_json(raw: str, label: str) -> Any:
    try:
        return parse_llm_json(raw)
    except LLMJSONParseError as exc:
        raise UpstreamError(f"{label} 返回的不是合法 JSON") from exc


def _chapter_block(chapters: list[dict]) -> str:
    blocks = []
    for c in chapters:
        blocks.append(f"【第{c.get('n', '?')}章 {c.get('title', '')}】\n{c.get('text', '')}")
    return "\n\n".join(blocks)


# ─── 榜单 / 抓书 ───────────────────────────────────────

@router.get("/rank")
async def get_rank(
    sex: str = "boy",
    type: str = "new",
    time: str = "date",
    top: int = 20,
    force: bool = False,
):
    if sex not in ("boy", "girl"):
        raise BadRequest("sex 仅支持 boy / girl")
    if type not in ("new", "hot"):
        raise BadRequest("type 仅支持 new / hot")
    if time not in ("date", "month"):
        raise BadRequest("time 仅支持 date / month")
    if not 5 <= top <= 50:
        raise BadRequest("top 取值范围 5~50")
    return await market_service.fetch_rank(sex=sex, type_=type, time_=time, top=top, force=force)


@router.get("/book/{book_id}")
async def get_book(book_id: str, chapters: int = 3, force: bool = False):
    if not re.fullmatch(r"\d{4,12}", book_id):
        raise BadRequest("book_id 格式不正确")
    if not 3 <= chapters <= 10:
        raise BadRequest("chapters 取值范围 3~10")
    return await market_service.fetch_book(book_id, chapters=chapters, force=force)


# ─── LLM 拆解 / 候选 ───────────────────────────────────

@router.post("/dissect")
async def dissect_book(
    body: DissectIn,
    cfg: TextModelConfig = Depends(get_text_config),
    user: User = Depends(get_current_user),
):
    """拆解标杆书（后台任务）：立即返回 task_id，完成后任务 result.dissection。"""
    if not body.chapters:
        raise BadRequest("缺少章节原文，请先抓取标杆书")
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
            data = _parse_llm_json(raw, "拆解")
            tm.complete_task(task_id, result={"dissection": data})
        except Exception as exc:
            logger.warning("market dissect failed: %s", exc)
            tm.fail_task(task_id, str(exc))

    spawn(run(), name=f"market_dissect_{task_id}")
    return {"task_id": task_id, "status": "processing"}


@router.post("/candidates")
async def generate_candidates(
    body: CandidatesIn,
    cfg: TextModelConfig = Depends(get_text_config),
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
                f"- {i.get('label', '?')}：{'通过' if i.get('passed') else '未通过'}，{i.get('conclusion', '')}"
                for i in items
            ) or "（无拆解数据）"
            skeleton = (body.dissection or {}).get("skeleton") or "（无）"
            user_prompt = MARKET_CANDIDATES_USER.format(
                count=body.candidate_count,
                title=body.book_title,
                author=body.book_author,
                items_summary=items_summary,
                skeleton=skeleton,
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
            data = _parse_llm_json(raw, "新书设定候选")
            tm.complete_task(task_id, result={"candidates": data})
        except Exception as exc:
            logger.warning("market candidates failed: %s", exc)
            tm.fail_task(task_id, str(exc))

    spawn(run(), name=f"market_candidates_{task_id}")
    return {"task_id": task_id, "status": "processing"}


# ─── 一键建书 ──────────────────────────────────────────

@router.post("/create-story")
def create_story_from_candidate(
    body: CreateStoryIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    title = body.title.strip()
    if not title:
        raise BadRequest("书名不能为空")
    if len(title) > 255:
        raise BadRequest("书名过长")
    genre = (body.genre or "").strip()[:40]  # Story.genre 为 varchar(40)，超长截断

    # 大纲落库：复用 Story.plots 的 OutlineNode 结构，写作页大纲树直接可读
    outline_nodes = _build_outline_nodes(body.outline)

    story = Story(
        user_id=user.id,
        title=title,
        description=body.description,
        length_type="long",
        perspective="third",
        audience="all",
        genre=genre,
        plots=outline_nodes,
    )
    db.add(story)
    db.flush()
    volume = Volume(user_id=user.id, story_id=story.id, volume_number=1, title="第一卷")
    db.add(volume)
    db.flush()
    db.add(Chapter(user_id=user.id, story_id=story.id, volume_id=volume.id, chapter_number=1))
    db.commit()
    db.refresh(story)
    logger.info("market: created story %s (id=%s) for user %s", title, story.id, user.id)

    # 图谱种子（世界观闭环）：扫榜书的简介/题材/大纲设定种入图谱，
    # 世界观从一开始就有内容；人物/伏笔等写章后抽取追加。
    spawn(_schedule_candidate_seed(str(story.id), title, body.description or "", genre, body.outline or ""), name=f"candidate-seed-{story.id}")
    # 全套规划补全（后台LLM，失败静默）：圣经+蓝图+创作材料——
    # 与主建书流程(apply-outline)对齐，写章锚点(圣经20%/蓝图主菜/材料15%)不再为空。
    spawn(_spawn_full_plan(story.id, user.id, title, body.description or "", genre, body.outline or ""), name=f"candidate-plan-{story.id}")

    return serialize_story(story)


async def _spawn_full_plan(story_id: int, user_id: int, title: str, description: str, genre: str, outline_text: str) -> None:
    """市场建书后台补全：圣经(LLM整理) → 蓝图(骨架+完整化) → 创作材料(DNA/节拍表)。

    复用主建书流程组件，与 apply-outline 对齐；任一步失败静默降级
    (已有大纲树+图谱种子兜底，写章不缺上下文)。"""
    from app.core.background import spawn as _spawn
    from app.core.database import SessionLocal
    from app.deps import get_text_config_for_task

    try:
        with SessionLocal() as db:
            user = db.get(User, user_id)
            if user is None:
                return
            cfg = get_text_config_for_task(user, db)

        # 1) 圣经：简介+题材+大纲文本 → 结构化 story_bible(AnalysisResult)
        bible: dict = {}
        try:
            from app.services.outline_service import parse_bible_text
            from app.services.story_service import save_story_bible

            raw = f"题材：{genre}\n简介：{description}\n大纲：\n{outline_text}"
            bible = await parse_bible_text(raw, cfg)
            with SessionLocal() as db:
                save_story_bible(db, story_id, bible)
                db.commit()
        except Exception as exc:
            logger.warning("market 圣经补全失败 story=%s: %s", story_id, exc)

        # 2) 蓝图：骨架(零LLM) + 后台完整化, 与 apply-outline 同构
        try:
            from app.services.blueprint_service import (
                blueprint_from_materials, get_story_blueprint, save_story_blueprint,
            )
            from app.services import blueprint_service as _bp_svc
            from app.services.outline_service import parse_outline

            nodes = _build_outline_nodes(outline_text)
            bp = blueprint_from_materials(bible or None, [{"volume": "第一卷", "chapters": []}], [], length_type="long")
            bp["spec"]["total_chapters"] = len(nodes)
            bp["progress"]["written_chapters"] = 0
            bp["progress"]["next_entry"] = "第1章"
            with SessionLocal() as db:
                save_story_blueprint(db, story_id, bp)
                db.commit()
            # 完整蓝图(LLM)后台生成, 失败保留骨架
            try:
                from app.services.blueprint_service import parse_blueprint_materials
                from app.services.blueprint_service_addon import complete_missing_chapters

                mats = {"总体结构": title, "题材": genre}
                if description:
                    mats["简介"] = description
                if outline_text:
                    mats["卷章大纲"] = outline_text
                if bible:
                    mats["故事圣经"] = str(bible)[:4000]
                full = await parse_blueprint_materials(mats, cfg, "long")
                with SessionLocal() as db:
                    save_story_blueprint(db, story_id, full)
                    db.commit()
                with SessionLocal() as db:
                    await complete_missing_chapters(db, story_id, cfg)
            except Exception as exc:
                logger.warning("market 完整蓝图补全失败 story=%s: %s", story_id, exc)
        except Exception as exc:
            logger.warning("market 蓝图骨架失败 story=%s: %s", story_id, exc)

        # 3) 创作材料 DNA/节拍表 → CraftDoc
        try:
            from app.models.craft_doc import CraftDoc
            from app.services.craft_material_generator import (
                build_confirmation_doc, generate_craft_materials,
            )

            if bible:
                gen = await generate_craft_materials(cfg, title=title, bible=bible, outline=[])
                with SessionLocal() as db:
                    for kind, t, c in (
                        ("dna", "角色DNA档案", gen.get("dna", "")),
                        ("beats", "情绪节拍表", gen.get("beats", "")),
                    ):
                        if c:
                            db.add(CraftDoc(user_id=user_id, story_id=story_id, kind=kind, title=t, content=c))
                    db.add(CraftDoc(
                        user_id=user_id, story_id=story_id, kind="confirmation",
                        title="故事规划确认表",
                        content=build_confirmation_doc(title=title, bible=bible, word_count=0),
                    ))
                    db.commit()
        except Exception as exc:
            logger.warning("market 创作材料失败 story=%s: %s", story_id, exc)
    except Exception as exc:
        logger.warning("market 全套规划补全失败 story=%s: %s", story_id, exc)


async def _schedule_candidate_seed(
    novel_id: str, title: str, description: str, genre: str, outline_text: str
) -> None:
    """后台图谱种子（主事件循环 spawn，与 apply-outline 的 seed 同 loop，避免 asyncpg 跨 loop 冲突）。"""
    try:
        from app.core.analysis_engine import ensure_analysis_engine_importable

        ensure_analysis_engine_importable()
        from src.services.graph_seed import seed_candidate_to_graph

        await seed_candidate_to_graph(
            novel_id,
            title=title,
            description=description,
            genre=genre,
            outline_text=outline_text,
        )
    except Exception as exc:
        logger.warning("扫榜建书图谱种子失败 story=%s: %s", novel_id, exc)


def _build_outline_nodes(outline: str) -> str:
    """把候选设定文本转成大纲节点 JSON（写入 Story.plots）。

    空文本返回 '[]'；'第N章：…' 行挂根节点下，其余行作为独立节点；
    纯标题行（如「前 3 章大纲：」）跳过。
    """
    from app.services.outline_service import serialize_outline

    lines = [line.strip() for line in (outline or "").splitlines() if line.strip()]
    nodes: list[dict] = [
        {"id": "n0", "text": "新书设定（市场扫榜生成）", "order": 0, "parentId": None}
    ]
    order = 1
    chapter_re = re.compile(r"^第([一二三四五六七八九十\d]+)章[:：]\s*(.+)$")
    heading_re = re.compile(r"^前\s*\d+\s*章大纲[:：]?$")
    for line in lines:
        if heading_re.match(line):
            continue
        m = chapter_re.match(line)
        if m:
            nodes.append({
                "id": f"n{order}",
                "text": f"第{m.group(1)}章：{m.group(2)}",
                "order": order,
                "parentId": "n0",
            })
        else:
            nodes.append({"id": f"n{order}", "text": line, "order": order, "parentId": None})
        order += 1
    return serialize_outline(nodes)
