"""市场扫榜：榜单 → 标杆拆解 → 新书设定候选 → 一键建书。

数据流：
1. GET /rank    —— 七猫榜单（node 脚本，纯 HTTP）
2. GET /book    —— 标杆书详情 + 前 3 章原文（同一脚本，归档于拆解）
3. POST /dissect     —— LLM 拆解爽感骨架（换皮不换骨）
4. POST /candidates  —— LLM 产出 3 个新书设定候选
5. POST /create-story —— 选定候选落库：Story + 第一卷 + 第 1 章 + 设定文档
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_text_config
from app.exceptions import BadRequest, UpstreamError
from app.models.chapter import Chapter
from app.models.story import Story, Volume
from app.models.user import User
from app.services import market_service
from app.services.prompts import (
    MARKET_CANDIDATES_SYSTEM,
    MARKET_CANDIDATES_USER,
    MARKET_DISSECT_SYSTEM,
    MARKET_DISSECT_USER,
)
from app.services.story_service import serialize_story
from app.services.text_model import TextModelConfig, _loads_json_lenient, complete_chat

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


# ─── LLM JSON 解析（兼容代码块包裹 / 前后缀文字） ──────

def _parse_llm_json(raw: str, label: str) -> Any:
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if start >= 0 and end >= start:
            try:
                return _loads_json_lenient(text[start : end + 1])
            except json.JSONDecodeError as exc:
                raise UpstreamError(f"{label} 返回的不是合法 JSON") from exc
    raise UpstreamError(f"{label} 响应中未找到 JSON")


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
):
    if not body.chapters:
        raise BadRequest("缺少章节原文，请先抓取标杆书")
    user_prompt = MARKET_DISSECT_USER.format(
        count=len(body.chapters),
        title=body.title,
        author=body.author,
        intro=body.intro or "（无）",
        chapters=_chapter_block(body.chapters),
    )
    raw = await complete_chat(
        [{"role": "system", "content": MARKET_DISSECT_SYSTEM},
         {"role": "user", "content": user_prompt}],
        cfg,
        max_tokens=4096,
    )
    return _parse_llm_json(raw, "拆解")


@router.post("/candidates")
async def generate_candidates(
    body: CandidatesIn,
    cfg: TextModelConfig = Depends(get_text_config),
):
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
    raw = await complete_chat(
        [{"role": "system", "content": system_prompt},
         {"role": "user", "content": user_prompt}],
        cfg,
        max_tokens=4096,
    )
    return _parse_llm_json(raw, "新书设定候选")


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
    _schedule_candidate_seed(str(story.id), title, body.description or "", genre, body.outline or "")

    return serialize_story(story)


def _schedule_candidate_seed(
    novel_id: str, title: str, description: str, genre: str, outline_text: str
) -> None:
    """后台线程跑图谱种子（sync 端点内不能用 asyncio.create_task）。"""

    def _run() -> None:
        try:
            import sys
            from pathlib import Path

            root = Path(__file__).resolve().parent.parent.parent / "analysis_engine"
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
            from src.services.graph_seed import seed_candidate_to_graph

            asyncio.run(
                seed_candidate_to_graph(
                    novel_id,
                    title=title,
                    description=description,
                    genre=genre,
                    outline_text=outline_text,
                )
            )
        except Exception as exc:
            logger.warning("扫榜建书图谱种子失败 story=%s: %s", novel_id, exc)

    threading.Thread(target=_run, daemon=True).start()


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
