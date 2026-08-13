"""系统级路由：首页统计 / 公告 / 图谱诊断。

旧的 /api/test-connection/* 已废弃（被 /api/users/me/llm-endpoints/{id}/test 取代）。
"""
from __future__ import annotations

import datetime
import logging
import time
from dataclasses import dataclass, field, asdict

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.models.chapter import Chapter
from app.models.story import Story
from app.models.user import User
from app.models.writing_log import WritingLog
from app.models.writing_goal import WritingGoal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["system"], dependencies=[Depends(get_current_user)])


# ─── 首页统计 ────────────────────────────────────
@router.get("/stats/dashboard")
def get_dashboard_stats(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    chapters_q = db.query(Chapter)
    stories_q = db.query(Story)
    if not user.is_admin:
        chapters_q = chapters_q.filter(Chapter.user_id == user.id)
        stories_q = stories_q.filter(Story.user_id == user.id)
    chapters = chapters_q.all()
    total_chars = sum(len((c.novel_content or "").strip()) for c in chapters)

    today = datetime.date.today()

    # 从 writing_logs 查询真实数据
    logs_q = db.query(WritingLog).filter(WritingLog.user_id == user.id)

    # 今日字数
    today_log = logs_q.filter(WritingLog.date == today).first()
    today_chars = today_log.chars_written if today_log else 0

    # 连续写作天数（从今天往前连续有记录的天数）
    streak_days = 0
    check_date = today
    # 一次性拿出最近 90 天的日志做内存计算
    recent_logs = {
        log.date: log.chars_written
        for log in logs_q.filter(WritingLog.date >= today - datetime.timedelta(days=90)).all()
    }
    while check_date in recent_logs and recent_logs[check_date] > 0:
        streak_days += 1
        check_date -= datetime.timedelta(days=1)

    # 最近 7 天趋势
    weekly_trend = []
    for offset in range(6, -1, -1):
        d = today - datetime.timedelta(days=offset)
        weekly_trend.append({"date": d.isoformat(), "chars": recent_logs.get(d, 0)})

    # 最近 90 天热力图
    heatmap = []
    for offset in range(89, -1, -1):
        d = today - datetime.timedelta(days=offset)
        heatmap.append({"date": d.isoformat(), "chars": recent_logs.get(d, 0)})

    # 写作目标进度
    goal = db.query(WritingGoal).filter(WritingGoal.user_id == user.id).first()
    daily_goal = goal.daily_chars_target if goal and goal.enabled else 0
    goal_progress = round(today_chars / daily_goal, 4) if daily_goal > 0 else 0.0

    return {
        "total_chars": total_chars,
        "today_chars": today_chars,
        "streak_days": streak_days,
        "story_count": stories_q.count(),
        "chapter_count": len(chapters),
        "weekly_trend": weekly_trend,
        "heatmap": heatmap,
        "daily_goal": daily_goal,
        "goal_progress": goal_progress,
    }


# ─── 写作目标 ────────────────────────────────────
from pydantic import BaseModel as _BaseModel


class GoalOut(_BaseModel):
    daily_chars_target: int = 1000
    enabled: bool = True


class GoalIn(_BaseModel):
    daily_chars_target: int = 1000
    enabled: bool = True


@router.get("/goals", response_model=GoalOut)
def get_goals(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    goal = db.query(WritingGoal).filter(WritingGoal.user_id == user.id).first()
    if not goal:
        return GoalOut()
    return GoalOut(daily_chars_target=goal.daily_chars_target, enabled=goal.enabled)


@router.put("/goals", response_model=GoalOut)
def set_goals(
    body: GoalIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    goal = db.query(WritingGoal).filter(WritingGoal.user_id == user.id).first()
    if not goal:
        goal = WritingGoal(user_id=user.id)
        db.add(goal)
    goal.daily_chars_target = max(100, body.daily_chars_target)
    goal.enabled = body.enabled
    db.commit()
    db.refresh(goal)
    return GoalOut(daily_chars_target=goal.daily_chars_target, enabled=goal.enabled)


@router.get("/announcements")
def list_announcements():
    return {
        "notices": [
            {
                "id": 6,
                "title": "✨ 一致性检查上线",
                "summary": "写完一章就能立刻检查：角色设定、伏笔与正文的冲突会被自动标出，按严重程度分组，还能一键定位原文。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 5,
                "title": "📖 作品记忆自动整理",
                "summary": "导入长篇后，系统会自动整理角色、关系、地点与伏笔。每写完一章，记忆自动更新——写下一章时不再翻旧稿。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 4,
                "title": "🎨 漫画工坊与编辑器融合",
                "summary": "分镜、生成与正文编辑在同一页面完成，右侧栏一键切换，写作与漫改互不打断。",
                "date": "2026-06-19",
                "tag": "更新",
            },
            {
                "id": 3,
                "title": "🛠️ AI 工具集上线",
                "summary": "名字工坊、灵感种子、小说拆书、走向预测、角色推演、角色访谈——六个独立工具，随取随用。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 2,
                "title": "📝 通用写作模板",
                "summary": "散文、短篇、短剧脚本、剧本、公众号、小红书六种模板，独立稿件与长篇写作分开管理。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 1,
                "title": "🎉 欢迎使用 LazilyNovel",
                "summary": "为长篇作者打造的写作助手：导入你的手稿，从角色、伏笔到时间线，帮你把故事记忆整理得明明白白。",
                "date": "2026-05-19",
                "tag": "公告",
            },
        ],
        "tips": [
            {"id": 1, "title": "用对话开篇，AI 会接得更顺", "date": "2026-05-12"},
            {"id": 2, "title": "每章先列分镜，再补正文，效率翻倍", "date": "2026-05-08"},
        ],
        "changelog": [
            {"id": 1, "title": "v0.3 · 首页改版,加入数据看板", "date": "2026-05-19"},
            {"id": 2, "title": "v0.2 · 漫画工坊接入 Image2 高清模式", "date": "2026-05-10"},
        ],
    }


# ─── 图谱诊断 ────────────────────────────────────

@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    latency_ms: float = 0.0


@dataclass
class DiagnosticsResult:
    text_llm: CheckResult = field(default_factory=lambda: CheckResult(name="文本LLM", ok=False))
    embedding: CheckResult = field(default_factory=lambda: CheckResult(name="Embedding", ok=False))
    neo4j: CheckResult = field(default_factory=lambda: CheckResult(name="Neo4j图数据库", ok=False))
    mini_extraction: CheckResult = field(default_factory=lambda: CheckResult(name="实体提取测试", ok=False))
    overall_ok: bool = False

    def to_dict(self):
        return {
            "checks": [asdict(self.text_llm), asdict(self.embedding), asdict(self.neo4j), asdict(self.mini_extraction)],
            "overall_ok": self.overall_ok,
        }


SAMPLE_TEXT = """秦朝从面试公司里出来，一脸沮丧。他母亲难产去世，父亲在他五岁时离奇失踪。
他靠着爷爷捡垃圾的微薄收入长大。回到家，房东张大爷骂道："再不交房租，把你的铺盖卷丢出去！" """


@router.post("/diagnostics", response_model=dict)
async def run_diagnostics(user: User = Depends(get_current_user)):
    """运行知识图谱全链路诊断：文本LLM → Embedding → Neo4j → 实体提取。"""
    result = DiagnosticsResult()

    # 1. 文本 LLM 连通性
    t0 = time.monotonic()
    result.text_llm = await _check_text_llm()
    result.text_llm.latency_ms = round((time.monotonic() - t0) * 1000)

    # 2. Embedding 连通性
    t0 = time.monotonic()
    result.embedding = await _check_embedding()
    result.embedding.latency_ms = round((time.monotonic() - t0) * 1000)

    # 3. Neo4j 连通性
    t0 = time.monotonic()
    result.neo4j = await _check_neo4j()
    result.neo4j.latency_ms = round((time.monotonic() - t0) * 1000)

    # 4. 迷你提取测试（仅当前三步都通过时执行）
    if result.text_llm.ok and result.embedding.ok and result.neo4j.ok:
        t0 = time.monotonic()
        result.mini_extraction = await _check_extraction()
        result.mini_extraction.latency_ms = round((time.monotonic() - t0) * 1000)
    else:
        result.mini_extraction = CheckResult(
            name="实体提取测试", ok=False,
            detail="前置检查未通过，跳过提取测试",
        )

    result.overall_ok = all([
        result.text_llm.ok, result.embedding.ok,
        result.neo4j.ok, result.mini_extraction.ok,
    ])
    return result.to_dict()


async def _check_text_llm() -> CheckResult:
    """用闲聊请求测试文本 LLM 连通性。"""
    from app.core.database import SessionLocal
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
    from app.services import llm_endpoint_service

    db = SessionLocal()
    try:
        ep = db.query(LLMEndpoint).filter(
            LLMEndpoint.is_active == True,  # noqa: E712
            LLMEndpoint.kind == LLMEndpointKind.text,
        ).first()
        if not ep:
            return CheckResult(name="文本LLM", ok=False, detail="未找到激活的文本端点")
        api_key = llm_endpoint_service.decode_api_key(ep)
    finally:
        db.close()

    from openai import AsyncOpenAI
    from app.utils.retry import call_with_retry

    # trust_env=False：不走系统代理（国内端点经代理会超时，见 graphiti_compat 同款处理）
    client = AsyncOpenAI(
        api_key=api_key,
        base_url=ep.base_url,
        http_client=httpx.AsyncClient(trust_env=False),
    )
    try:
        resp = await call_with_retry(
            lambda: client.chat.completions.create(
                model=ep.model, messages=[{"role": "user", "content": "请回复一个词：测试成功"}], max_tokens=20,
            ),
            max_retries=1,
        )
        content = (resp.choices[0].message.content or "").strip()
        if content:
            return CheckResult(name="文本LLM", ok=True, detail=f"模型 {ep.model} 响应正常")
        return CheckResult(name="文本LLM", ok=False, detail=f"模型 {ep.model} 返回空内容")
    except Exception as e:
        return CheckResult(name="文本LLM", ok=False, detail=f"{type(e).__name__}: {e}")


async def _check_embedding() -> CheckResult:
    """测试 embedding 连通性：优先 UI 端点，其次 build_embedder_auto。"""
    from app.core.database import SessionLocal
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
    from app.services import llm_endpoint_service, embedding_service

    db = SessionLocal()
    try:
        emb_ep = db.query(LLMEndpoint).filter(
            LLMEndpoint.is_active == True,  # noqa: E712
            LLMEndpoint.kind == LLMEndpointKind.embedding,
        ).first()
        if emb_ep:
            api_key = llm_endpoint_service.decode_api_key(emb_ep)
            embedder = embedding_service.build_embedder_from_endpoint(
                base_url=emb_ep.base_url, api_key=api_key, model=emb_ep.model,
            )
        else:
            embedder = embedding_service.build_embedder_auto()
    finally:
        db.close()

    if embedder is None:
        return CheckResult(name="Embedding", ok=False, detail="无法创建 embedding 实例")

    try:
        vec = await embedder.create(["ping"])
        # OllamaEmbedder 返回 list[float]；其他返回 list[list[float]]
        dim = len(vec[0]) if vec and isinstance(vec[0], list) else (len(vec) if vec else 0)
        return CheckResult(name="Embedding", ok=dim > 0, detail=f"向量维度 {dim}")
    except Exception as e:
        return CheckResult(name="Embedding", ok=False, detail=f"{type(e).__name__}: {e}")


async def _check_neo4j() -> CheckResult:
    """测试 Neo4j 连通性。"""
    from neo4j import GraphDatabase
    from app.core.config import settings

    try:
        driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password))
        try:
            with driver.session() as session:
                result = session.run("RETURN 1 AS n")
                record = result.single()
                if record and record["n"] == 1:
                    return CheckResult(name="Neo4j图数据库", ok=True, detail="连接正常")
                return CheckResult(name="Neo4j图数据库", ok=False, detail="查询返回异常")
        finally:
            driver.close()  # M10：driver 含连接池，必须 close，否则每次诊断泄漏
    except Exception as e:
        return CheckResult(name="Neo4j图数据库", ok=False, detail=f"{type(e).__name__}: {e}")


async def _check_extraction() -> CheckResult:
    """用示例文本做一次完整的实体提取，验证 Graphiti 全链路。"""
    import uuid
    from datetime import datetime, timezone

    from graphiti_core.nodes import EpisodeType

    from app.services.novel_graph_service import (
        NOVEL_EDGE_TYPE_MAP,
        NOVEL_EDGE_TYPES,
        NOVEL_ENTITY_TYPES,
        NOVEL_EXTRACTION_INSTRUCTIONS,
        get_graphiti,
    )

    graphiti = await get_graphiti()
    if graphiti is None:
        return CheckResult(name="实体提取测试", ok=False, detail="Graphiti 未初始化")

    try:
        result = await graphiti.add_episode(
            name=f"诊断测试-{uuid.uuid4().hex[:6]}",
            episode_body=SAMPLE_TEXT,
            source_description="系统诊断自动测试",
            reference_time=datetime.now(timezone.utc),
            source=EpisodeType.text,
            group_id="diagnostics-test",
            entity_types=NOVEL_ENTITY_TYPES,
            edge_types=NOVEL_EDGE_TYPES,
            edge_type_map=NOVEL_EDGE_TYPE_MAP,
            custom_extraction_instructions=NOVEL_EXTRACTION_INSTRUCTIONS,
            previous_episode_uuids=None,
        )
        n_nodes = len(result.nodes) if result.nodes else 0
        n_edges = len(result.edges) if result.edges else 0
        if n_nodes == 0 and n_edges == 0:
            # 可能是文本 LLM 不支持结构化输出
            return CheckResult(
                name="实体提取测试", ok=False,
                detail="提取到 0 个实体 & 0 条关系，文本 LLM 可能不支持 json_schema 结构化输出",
            )
        nodes_preview = ", ".join(n.name for n in (result.nodes or [])[:5])
        return CheckResult(
            name="实体提取测试", ok=True,
            detail=f"提取 {n_nodes} 实体, {n_edges} 关系: {nodes_preview}",
        )
    except Exception as e:
        return CheckResult(name="实体提取测试", ok=False, detail=f"{type(e).__name__}: {e}")
