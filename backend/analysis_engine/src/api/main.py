from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.db.analysis_task_store import recover_stale_tasks
from src.api.routes import (
    novels,
    chapters,
    entities,
    entity_overrides,
    graph,
    map,
    timeline,
    factions,
    chat,
    analysis,
    settings,
    encyclopedia,
    world_structure,
    prescan,
    conflicts,
    scenes,
    usage,
    foreshadowing,
)
from src.api.websocket import analysis_ws, chat_ws


async def _detect_context_window() -> None:
    """Detect context window from the active endpoint (main app's text endpoint)."""
    try:
        from src.infra.context_budget import detect_and_update_context_window
        await detect_and_update_context_window()
    except Exception:
        pass  # Don't block startup on detection failure


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 表结构由主应用 Alembic 管理(analyzer_* 表),无需在此建表
    await _detect_context_window()
    # Recover tasks left in 'running' state from a previous server session
    await recover_stale_tasks()
    yield


app = FastAPI(title="作品分析引擎", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(https?|tauri)://((tauri\.)?localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# REST routes
app.include_router(novels.router)
app.include_router(chapters.router)
app.include_router(chapters.bookmark_router)
app.include_router(entities.router)
app.include_router(entity_overrides.router)
app.include_router(graph.router)
app.include_router(map.router)
app.include_router(timeline.router)
app.include_router(factions.router)
app.include_router(chat.router)
app.include_router(analysis.router)
app.include_router(settings.router)
app.include_router(encyclopedia.router)
app.include_router(world_structure.router)
app.include_router(prescan.router)
app.include_router(conflicts.router)
app.include_router(scenes.router)
app.include_router(usage.router)
app.include_router(foreshadowing.router)

# WebSocket routes
app.include_router(analysis_ws.router)
app.include_router(chat_ws.router)


@app.get("/health")
async def health():
    from src.db import main_app_bridge
    from src.infra.config import CONTEXT_WINDOW_SIZE

    ep = main_app_bridge.fetch_active_text_endpoint_sync()
    return {
        "status": "ok",
        "llm_provider": (ep or {}).get("protocol", "openai") if ep else "none",
        "llm_model": ep.get("model") if ep else None,
        "context_window": CONTEXT_WINDOW_SIZE,
    }

# 方向 A：analyzer 前端已并入主应用（frontend/src/analysis + components/analysis），
# 不再有独立 SPA 构建产物，也不再从 /analyzer 托管静态页面。

