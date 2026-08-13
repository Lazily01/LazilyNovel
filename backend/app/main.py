"""
FastAPI 应用入口。
- lifespan：启动时清理脏 job、创建初始 admin、确保目录存在
- CORS：从 settings 读
- 全局异常处理器：AppError → 统一响应；其他 → 500
- 静态文件挂载：/static/manga
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncGenerator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError

from app.core.config import settings, BACKEND_DIR
from app.core.logging import get_logger, request_id_ctx, setup_logging
from app.core.ratelimit import RateLimitMiddleware
from app.core.storage import storage
from app.exceptions import AppError
from app.routers import ALL_ROUTERS
from app.services.manga_jobs import cleanup_stale_jobs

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
    if settings.graphiti_enabled and settings.neo4j_password == "lazilynovel2024":
        errors.append("NEO4J_PASSWORD 必须从 env 提供，不能用本机默认值")
    if errors:
        raise RuntimeError("prod 配置校验失败:\n  - " + "\n  - ".join(errors))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("starting up env=%s db=%s", settings.app_env, settings.database_url.split("@")[-1])

    _validate_prod_settings()

    # 确保 storage 目录存在
    storage.root.mkdir(parents=True, exist_ok=True)

    # 清理脏 job（上次进程崩溃留下的）
    try:
        cleanup_stale_jobs()
    except SQLAlchemyError as exc:
        # 数据库还没迁移过（首次启动）时，会因为表不存在跳过
        logger.warning("cleanup_stale_jobs skipped: %s", exc)

    # 初始 admin 由 Alembic 迁移期间创建（见 scripts/init_admin.py）

    # 自动启动 Neo4j Docker 容器（如果 Docker 可用且容器未运行）
    if settings.graphiti_enabled:
        try:
            import subprocess
            result = subprocess.run(
                ["docker", "compose", "-f", str(BACKEND_DIR.parent / "docker-compose.yml"), "ps", "-q", "neo4j"],
                capture_output=True, text=True, timeout=10,
            )
            if not result.stdout.strip():
                logger.info("Neo4j 容器未运行，自动启动...")
                subprocess.run(
                    ["docker", "compose", "-f", str(BACKEND_DIR.parent / "docker-compose.yml"), "up", "-d", "neo4j"],
                    capture_output=True, text=True, timeout=60,
                )
                logger.info("Neo4j 容器已启动")
            else:
                logger.info("Neo4j 容器已在运行")
        except FileNotFoundError:
            logger.info("Docker 未安装，跳过 Neo4j 自动启动")
        except Exception as exc:
            logger.warning("Neo4j 自动启动失败（图谱功能将不可用）: %s", exc)

    # 初始化作品分析引擎子应用（独立 SQLite + Chroma，不影响 LazilyNovel 数据）
    try:
        import sys as _sys
        from pathlib import Path as _P

        _reader_root = _P(__file__).resolve().parent.parent / "analysis_engine"
        if str(_reader_root) not in _sys.path:
            _sys.path.insert(0, str(_reader_root))

        from src.db.sqlite_db import init_db as reader_init_db
        await reader_init_db()
        # 恢复持久化 LLM 设置（豆包 key 等）
        from src.api.main import _restore_persisted_settings as reader_restore
        await reader_restore()
        try:
            from src.api.main import _detect_context_window as reader_detect
            await reader_detect()
        except Exception:
            pass
        logger.info("作品分析引擎初始化完成")
    except Exception as exc:
        logger.warning("作品分析引擎初始化失败（分析功能不可用）: %s", exc)

    yield
    # 关闭 Graphiti 连接
    try:
        from app.services.novel_graph_service import close_graphiti
        await close_graphiti()
    except Exception as exc:
        logger.warning("close_graphiti failed: %s", exc)
    logger.info("shutting down")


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
async def app_error_handler(request: Request, exc: AppError):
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
async def integrity_error_handler(request: Request, exc: IntegrityError):
    logger.warning("IntegrityError: %s", exc)
    return JSONResponse(
        status_code=409,
        content={"error": {"code": "DB_CONSTRAINT", "message": "数据冲突，请刷新后重试"}},
    )


@app.exception_handler(OperationalError)
async def operational_error_handler(request: Request, exc: OperationalError):
    logger.exception("DB OperationalError")
    return JSONResponse(
        status_code=503,
        content={"error": {"code": "DB_UNAVAILABLE", "message": "数据库暂时不可用"}},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception")
    # prod 环境绝不暴露堆栈
    msg = "Internal server error" if settings.is_prod else f"{type(exc).__name__}: {exc}"
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "INTERNAL_ERROR", "message": msg}},
    )


# ─── 静态资源 ─────────────────────────────────────
app.mount(
    "/static/manga",
    StaticFiles(directory=str(storage.root)),
    name="manga",
)


# ─── 注册所有 router ─────────────────────────────
for router in ALL_ROUTERS:
    app.include_router(router)


# ─── 挂载作品分析引擎子应用 ─────────────────────
# 作品分析引擎提供提取/关系图/地图/时间线/百科/问答，作为独立 FastAPI app
# 挂载到 /analyzer 前缀（自带 SQLite+Chroma，数据隔离）。
try:
    import sys as _sys
    from pathlib import Path as _P

    _reader_root = _P(__file__).resolve().parent.parent / "analysis_engine"
    if str(_reader_root) not in _sys.path:
        _sys.path.insert(0, str(_reader_root))

    from src.api.main import app as ai_reader_app
    app.mount("/analyzer", ai_reader_app)
    logger.info("作品分析引擎已挂载到 /analyzer")
except Exception as exc:
    logger.warning("作品分析引擎挂载失败: %s", exc)


# 健康检查（无鉴权，给负载均衡探活用）
@app.get("/healthz", include_in_schema=False)
def healthz():
    """liveness：进程存活即返回 200。"""
    return {"ok": True, "env": settings.app_env}


@app.get("/readyz", include_in_schema=False)
def readyz():
    """readiness：数据库可访问 + storage 目录可写时才认为就绪。"""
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

    return JSONResponse(status_code=200 if overall else 503, content={"ok": overall, "checks": checks})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
    )
