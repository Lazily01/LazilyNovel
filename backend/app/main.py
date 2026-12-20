"""
FastAPI 应用入口。
- lifespan：启动时清理脏 job、创建初始 admin、确保目录存在
- CORS：从 settings 读
- 全局异常处理器：AppError → 统一响应；其他 → 500
- 静态文件挂载：/static/manga
"""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import settings
from app.core.logging import get_logger, request_id_ctx, setup_logging
from app.core.ratelimit import RateLimitMiddleware
from app.core.storage import storage
from app.exceptions import AppError
from app.routers import ALL_ROUTERS

setup_logging()
logger = get_logger("main")


# ─── lifespan ──────────────────────────────────────
def _validate_prod_settings() -> None:
    """prod 环境硬性校验：默认值/弱配置直接拒启动。"""
    if not settings.is_prod:
        return
    errors: list[str] = []
    if "dev-secret-key" in settings.secret_key.get_secret_value():
        errors.append("SECRET_KEY 必须从 env 提供，不能用默认值（用于加密 LLM API key）")
    if settings.database_url.startswith("sqlite"):
        errors.append("prod 环境禁止使用 SQLite，请配置 PostgreSQL DATABASE_URL")
    if "*" in settings.cors_origins_list:
        errors.append("prod 环境禁止 CORS 通配 *")
    if errors:
        raise RuntimeError("prod 配置校验失败:\n  - " + "\n  - ".join(errors))


@contextlib.contextmanager
def _single_backend_instance():
    """Keep the current in-process task runners exclusive to one backend instance."""
    if settings.app_env == "test" or settings.is_sqlite:
        yield
        return

    from app.core.database import engine

    # ponytail: 当前任务循环/暂停信号驻留在进程内；多实例需先改成分布式租约与写入隔离。
    lock_args = {"namespace": 1279348300, "instance": 1}
    connection = engine.connect()
    acquired = False
    try:
        acquired = bool(connection.execute(
            text("SELECT pg_try_advisory_lock(:namespace, :instance)"), lock_args,
        ).scalar_one())
        connection.commit()  # 会话级锁在事务结束后仍保留，直到显式解锁/连接断开。
        if not acquired:
            raise RuntimeError(
                "同一数据库已有后端实例在运行；当前分析任务只支持单实例。"
                "请先停止旧实例，再启动新实例。"
            )
        yield
    finally:
        if acquired:
            try:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:namespace, :instance)"), lock_args,
                )
                connection.commit()
            except SQLAlchemyError:
                logger.warning("后端实例锁释放失败，数据库连接关闭后将自动释放", exc_info=True)
        connection.close()


@contextlib.asynccontextmanager
async def _lifespan_body(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("starting up env=%s db=%s", settings.app_env, settings.database_url.split("@")[-1])
    app.state.analysis_initialized = False

    # 登记主事件循环：sync 路由（线程池）里的 spawn 跨线程提交到这里
    from app.core.background import register_main_loop

    register_main_loop(asyncio.get_running_loop())

    _validate_prod_settings()

    # 确保 storage 目录存在
    storage.root.mkdir(parents=True, exist_ok=True)

    from app.core.database import SessionLocal
    from app.deps import ensure_local_user

    with SessionLocal() as local_db:
        ensure_local_user(local_db)

    # 官方提示词模板 seed（幂等 upsert；读接口不再写库）
    try:
        from app.core.database import SessionLocal
        from app.services.prompt_presets import ensure_official_presets

        with SessionLocal() as _seed_db:
            ensure_official_presets(_seed_db)
            # 流程模板（docs/WORKFLOW_TEMPLATES.md → prompt_templates，带「流程模板」标签）
            from app.services.workflow_presets import ensure_workflow_presets

            ensure_workflow_presets(_seed_db)
    except SQLAlchemyError as exc:
        logger.warning("prompt preset seed skipped: %s", exc)

    # word_count 缓存列兜底：只补 NULL 行（正常一条也查不到）。非空但对不上的存量
    # 漂移要读正文才能发现，属于一次性脚本的事（scripts/backfill_word_count），
    # 不放启动路径。
    try:
        from app.core.database import SessionLocal
        from app.services.word_count_backfill import backfill_word_count

        with SessionLocal() as _wc_db:
            _wc_report = backfill_word_count(_wc_db, only_missing=True)
        if _wc_report.total_fixed:
            logger.warning("启动回填 word_count：%s", _wc_report)
    except SQLAlchemyError as exc:
        logger.warning("word_count 回填跳过: %s", exc)

    # 生成任务账本回收：进程被 kill（部署/重启）时 SSE 生成器的收尾不会执行，
    # running 行会永久留在表里，Feed 里的「全书规划生成中」挂几天。现网实测卡了 34 小时。
    # 静默超过 REAP_AFTER_SECONDS 的 running 一律改判 failed（幂等条件 UPDATE）。
    try:
        from app.services.generation_job_service import reap_stale_jobs

        reap_stale_jobs()
    except Exception as exc:  # noqa: BLE001 回收失败不得阻塞启动
        logger.warning("生成任务回收跳过: %s", exc)

    # 短剧骨架同类回收：骨架生成也挂在进程里，重启后 pending 行永远停在低进度，
    # 前端轮询永远转圈（generation_jobs 回收覆盖不到 script_outlines 表）。
    try:
        from app.services.script_service import reap_stale_script_outlines

        reaped_scripts = reap_stale_script_outlines()
        if reaped_scripts:
            logger.warning("短剧骨架僵尸回收：%s 行改判 failed", reaped_scripts)
    except Exception as exc:  # noqa: BLE001 回收失败不得阻塞启动
        logger.warning("短剧骨架回收跳过: %s", exc)

    # 对话轮次在服务端运行，进程崩溃后不能自动重放可能已落库的写章动作。
    # 仅将过期心跳标为中断；仍活着的其它 worker 心跳不受影响。
    turn_reaper: asyncio.Task[None] | None = None
    try:
        from app.services.conversation_turns import reap_stale_turns

        reap_stale_turns()

        async def _reap_conversation_turns_periodically() -> None:
            # 崩溃后立即重启时，上一进程的心跳尚未超时；只在启动时查一次会
            # 留下永久 running，既误导界面也挡住新一轮提交。
            while True:
                await asyncio.sleep(10)
                try:
                    await asyncio.to_thread(reap_stale_turns)
                except Exception as exc:  # noqa: BLE001 定期巡检不能影响主服务
                    logger.warning("对话任务定期回收失败: %s", exc)

        turn_reaper = asyncio.create_task(_reap_conversation_turns_periodically())
    except Exception as exc:  # noqa: BLE001 回收失败不阻塞启动
        logger.warning("对话任务回收跳过: %s", exc)

    # 任务面板（.tasks/*.json）里的僵尸：任务协程活在进程内的 asyncio loop 里，
    # 新进程里没有一个还活着，所以任何非终态都要改判失败。现网 35 个任务文件里
    # 16 个是死的（最老 109 天），而 _gc_tasks 不清理非终态 → 既不回收也不删除。
    try:
        from app.services.task_manager import TaskManager

        TaskManager().recover_stale_tasks()
    except Exception as exc:  # noqa: BLE001 回收失败不得阻塞启动
        logger.warning("任务面板回收跳过: %s", exc)

    # 建书补全的协程同样活在旧进程里：上面只把任务改判失败，蓝图/材料并不会
    # 自己补齐。这里只重排「刚被启动回收」的那批（RECOVER_ERROR），各步骤幂等。
    if settings.app_env != "test":
        try:
            from app.services.story_bootstrap import resume_interrupted_bootstrap

            resumed = resume_interrupted_bootstrap()
            if resumed:
                logger.warning("建书补全重启重排：%s", resumed)
        except Exception as exc:  # noqa: BLE001 重排失败不阻塞启动
            logger.warning("建书补全重排跳过: %s", exc)

    # 初始化作品分析引擎子应用（结构化数据在主应用 Postgres 的 analyzer_* 表,
    # 由 Alembic 管理;向量在 Postgres pgvector,不再有独立向量库）
    try:
        from app.core.analysis_engine import ensure_analysis_engine_importable

        ensure_analysis_engine_importable()

        # 单元测试使用 SQLite 主库和不可连的 analyzer 占位 URL；
        # 启动恢复只属于运行环境，测试期间连占位 Postgres 会留下
        # asyncpg 取消协程并污染后续用例。
        if settings.app_env != "test":
            # LLM 模型统一读主应用 LLMEndpoint 激活端点（文本/embedding），
            # analyzer 不再有独立 LLM 配置域。
            try:
                from src.infra.context_budget import detect_and_update_context_window

                await detect_and_update_context_window()
            except Exception as exc:
                logger.warning("启动探测分析模型上下文窗口失败（保留默认值）: %s", exc)
            # 恢复上次进程遗留的 running 状态分析任务
            # 序列自检（2026-09-22）：显式 id 插入（导入/克隆/测试脚本）不会推进
            # PostgreSQL 序列，下一次自动分配就撞已有主键 —— 实测表现为「建书 409
            # 数据冲突，请刷新后重试」，用户完全无法排查。启动时校准一次，根治。
            try:
                from sqlalchemy import text as _sql

                with SessionLocal() as _db:
                    fixed: list[str] = []
                    for _t, _seq in (
                        ("stories", "stories_id_seq"),
                        ("chapters", "chapters_id_seq"),
                        ("volumes", "volumes_id_seq"),
                        ("ai_conversations", "ai_conversations_id_seq"),
                    ):
                        _mx = _db.execute(_sql(f"SELECT MAX(id) FROM {_t}")).scalar() or 1
                        _lv = _db.execute(_sql(f"SELECT last_value FROM {_seq}")).scalar()
                        if _lv is not None and _lv < _mx:
                            _db.execute(_sql(f"SELECT setval('{_seq}', :m)"), {"m": _mx})
                            fixed.append(f"{_seq}: {_lv}→{_mx}")
                    if fixed:
                        _db.commit()
                        logger.warning("启动序列校准：%s", "；".join(fixed))
            except Exception as exc:  # noqa: BLE001 自检失败不阻塞启动
                logger.debug("序列自检跳过: %s", exc)

            from src.db.analysis_task_store import recover_stale_tasks

            stale_task_ids = await recover_stale_tasks()
            try:
                from app.services.memory_facts import recover_interrupted_fact_syncs

                pending_count = await recover_interrupted_fact_syncs()
                if pending_count:
                    logger.warning("启动检查到待恢复章节事实：%s 章", pending_count)
            except Exception as exc:  # noqa: BLE001 恢复失败不阻塞写作入口
                logger.warning("章节事实恢复跳过: %s", exc)
            # 旧事实清理必须先于续跑：否则恢复的任务可能刚写入新事实，就被清理扫描删掉。
            if stale_task_ids:
                from app.services.memory_facts import resume_fact_extraction

                for task_id in stale_task_ids:
                    try:
                        if not await resume_fact_extraction(task_id):
                            logger.warning("中断分析任务未能自动恢复 task=%s", task_id)
                    except Exception as exc:  # noqa: BLE001 逐任务恢复，不让一个失败挡住其它任务
                        logger.warning("中断分析任务恢复失败 task=%s: %s", task_id, exc)
        app.state.analysis_initialized = True
        logger.info("作品分析引擎初始化完成")
    except Exception as exc:
        logger.warning("作品分析引擎初始化失败（分析功能不可用）: %s", exc)

    # ── 启动自检（独立于引擎初始化结果，无条件执行）────────────────
    # 让"静态存在但运行不通"当场暴露：漏接线 / 漏搬 import / 路由挂载被吞。
    # 不阻断启动（开发期太严格会逼人绕过），但失败会打醒目汇总。
    # 关闭方式：环境变量 SELFCHECK_ENABLED=0
    import os as _os

    if _os.getenv("SELFCHECK_ENABLED", "1") not in ("0", "false", "False"):
        try:
            from app.core.startup_selfcheck import run_startup_selfcheck

            # ⚠️ 不要用 app.routes —— 本项目路由经自定义机制挂载，
            # app.routes 里是 57 个**没有 path 属性**的 _IncludedRouter 对象，
            # 只有 app.openapi() 能枚举出全部 236 个实际路径。
            _routes = set(app.openapi().get("paths", {}).keys())
            run_startup_selfcheck(_routes)
        except Exception as exc:  # noqa: BLE001 — 自检自身故障不得影响启动
            logger.warning("启动自检执行失败（不影响启动）: %s", exc)

    try:
        yield
    finally:
        if turn_reaper is not None:
            turn_reaper.cancel()
            await asyncio.gather(turn_reaper, return_exceptions=True)
        from app.core.background import drain_background_tasks

        await drain_background_tasks()
        logger.info("shutting down")


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    with _single_backend_instance():
        async with _lifespan_body(app):
            yield


app = FastAPI(
    title=settings.app_name,
    lifespan=lifespan,
    docs_url="/api/docs" if not settings.is_prod else None,
    redoc_url="/api/redoc" if not settings.is_prod else None,
    openapi_url="/api/openapi.json" if not settings.is_prod else None,
)


# 限流中间件（PR3）—— settings.rate_limit_enabled = false 时 no-op
app.add_middleware(RateLimitMiddleware)


# ─── CORS ──────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Request-ID",
    ],
)


# ─── 请求 ID 中间件（结构化日志用） ─────────────
import uuid


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    token = request_id_ctx.set(rid)
    try:
        response = await call_next(request)
        response.headers["x-request-id"] = rid
        return response
    finally:
        request_id_ctx.reset(token)


# ─── 异常处理器 ────────────────────────────────────
@app.exception_handler(AppError)
def app_error_handler(request: Request, exc: AppError):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "detail": exc.detail,
            }
        },
    )


@app.exception_handler(IntegrityError)
def integrity_error_handler(request: Request, exc: IntegrityError):
    """数据库约束冲突 → 说人话 + 可行动（2026-09-22）。

    此前一律返回「数据冲突，请刷新后重试」——用户无法排查，出事只能找人
    （实测：序列错位导致的建书 409，真实原因只写在后端日志里）。
    现在按已知模式给出具体原因与下一步动作。
    """
    detail = str(getattr(exc, "orig", exc))
    logger.warning("IntegrityError: %s", detail)
    if "stories_pkey" in detail:
        msg = ("书籍编号冲突（多为导入/克隆遗留的序列错位，服务重启会自动修复）。"
               "请再点一次「创建」；若仍失败，重启一次后端即可。")
        code = "STORY_ID_CONFLICT"
    elif "unique" in detail.lower() or "duplicate key" in detail.lower():
        msg = ("这条数据已经存在（唯一约束冲突）。若是重复创建，请刷新列表查看已有条目；"
               "若是修改，请刷新后重试一次。")
        code = "DUPLICATE"
    elif "foreign key" in detail.lower():
        msg = "引用的数据不存在（可能刚被删除）。请刷新页面后重试。"
        code = "MISSING_REFERENCE"
    else:
        msg = "数据写入冲突。请刷新后重试；若反复出现，请把这次操作告诉我。"
        code = "DB_CONSTRAINT"
    return JSONResponse(status_code=409, content={"error": {"code": code, "message": msg}})


@app.exception_handler(OperationalError)
def operational_error_handler(request: Request, exc: OperationalError):
    logger.exception("DB OperationalError")
    return JSONResponse(
        status_code=503,
        content={"error": {"code": "DB_UNAVAILABLE", "message": "数据库暂时不可用"}},
    )


def _sanitize_validation_errors(errors: list[dict]) -> list[dict]:
    """pydantic errors() 的 ctx 可能含 bytes/ValueError 等不可 JSON 序列化对象，统一转 str。"""
    clean: list[dict] = []
    for e in errors:
        item: dict = {}
        for key, value in e.items():
            if key == "ctx" and isinstance(value, dict):
                item[key] = {ck: str(cv) for ck, cv in value.items()}
            elif isinstance(value, (str, int, float, bool)) or value is None:
                item[key] = value
            else:
                item[key] = str(value)
        clean.append(item)
    return clean


@app.exception_handler(RequestValidationError)
def validation_error_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "请求参数校验失败",
                "detail": {"errors": _sanitize_validation_errors(exc.errors())},
            }
        },
    )


@app.exception_handler(StarletteHTTPException)
def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": f"HTTP_{exc.status_code}",
                "message": str(exc.detail) if exc.detail else "Request failed",
            }
        },
    )


@app.exception_handler(Exception)
def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception")
    # prod 环境绝不暴露堆栈
    msg = "Internal server error" if settings.is_prod else f"{type(exc).__name__}: {exc}"
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "INTERNAL_ERROR", "message": msg}},
    )


# ─── 注册所有 router ─────────────────────────────
for router in ALL_ROUTERS:
    app.include_router(router)


# ─── 静态资源（放 router 之后：/static/manga/_thumb 动态缩略图优先于静态文件兜底） ──
app.mount(
    "/static/manga",
    StaticFiles(directory=str(storage.root)),
    name="manga",
)


# ─── 挂载作品分析引擎路由 ─────────────────────
# 方向 A：作品分析引擎（提取/关系图/地图/时间线/百科/问答/伏笔/一致性/场景）
# 已从独立子应用并入主应用路由，统一前缀 /api/analysis。
# 结构化数据在主应用 Postgres 的 analyzer_* 表，向量在 Postgres pgvector。
# 开发模式只监控 app/；修改 analysis_engine/ 后需在无运行任务时重启服务才能载入新代码。
ANALYSIS_ROUTES_READY = False
try:
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()

    from src.api.routes import (
        novels as _an_novels,
        chapters as _an_chapters,
        entities as _an_entities,
        entity_overrides as _an_entity_overrides,
        graph as _an_graph,
        map as _an_map,
        timeline as _an_timeline,
        factions as _an_factions,
        chat as _an_chat,
        analysis as _an_analysis,
        settings as _an_settings,
        encyclopedia as _an_encyclopedia,
        world_structure as _an_world_structure,
        prescan as _an_prescan,
        conflicts as _an_conflicts,
        scenes as _an_scenes,
        usage as _an_usage,
        foreshadowing as _an_foreshadowing,
        outline_routes as _an_outline,
    )
    from src.api.websocket import analysis_ws as _an_analysis_ws, chat_ws as _an_chat_ws

    for _r in (
        _an_novels.router,
        _an_chapters.router,
        _an_chapters.bookmark_router,
        _an_entities.router,
        _an_entity_overrides.router,
        _an_graph.router,
        _an_map.router,
        _an_timeline.router,
        _an_factions.router,
        _an_chat.router,
        _an_analysis.router,
        _an_settings.router,
        _an_encyclopedia.router,
        _an_world_structure.router,
        _an_prescan.router,
        _an_conflicts.router,
        _an_scenes.router,
        _an_usage.router,
        _an_foreshadowing.router,
        _an_outline.router,
        _an_analysis_ws.router,
        _an_chat_ws.router,
    ):
        # 分析引擎不实现自己的鉴权，统一走主应用 get_current_user（单用户模式下
        # 直接返回固定用户，无 token 也能通过；多用户化后此处自动生效）。
        from app.deps import get_current_user

        app.include_router(_r, prefix="/api/analysis", dependencies=[Depends(get_current_user)])
    ANALYSIS_ROUTES_READY = True
    logger.info("作品分析引擎路由已并入 /api/analysis")
except Exception as exc:
    logger.warning("作品分析引擎路由并入失败: %s", exc)


# 健康检查（无鉴权，给负载均衡探活用）
@app.get("/healthz", include_in_schema=False)
def healthz():
    """liveness：进程存活即返回 200。"""
    return {"ok": True, "env": settings.app_env}


@app.get("/readyz", include_in_schema=False)
def readyz():
    """readiness：数据库、存储和作品分析能力均可用才认为就绪。"""
    from sqlalchemy import text

    from app.core.database import SessionLocal

    checks: dict[str, bool] = {}
    overall = True

    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        checks["db"] = True
    except Exception as exc:  # noqa: BLE001 — 探活端点对所有错误都要兜底
        logger.warning("readyz db check failed: %s", exc)
        checks["db"] = False
        overall = False

    try:
        checks["storage"] = storage.root.exists() and storage.root.is_dir()
        if not checks["storage"]:
            overall = False
    except Exception:  # noqa: BLE001
        checks["storage"] = False
        overall = False

    checks["analysis"] = ANALYSIS_ROUTES_READY and bool(
        getattr(app.state, "analysis_initialized", False)
    )
    if not checks["analysis"]:
        overall = False

    return JSONResponse(status_code=200 if overall else 503, content={"ok": overall, "checks": checks})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
    )
