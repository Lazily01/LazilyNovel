"""所有路由入口。"""
from app.routers.ai import router as ai_router
from app.routers.analysis import router as analysis_router
from app.routers.auth import router as auth_router
from app.routers.chapters import router as chapters_router
from app.routers.character import router as character_router
from app.routers.graph import router as graph_router
from app.routers.import_export import router as import_export_router
from app.routers.llm_endpoints import router as llm_endpoints_router
from app.routers.manga import router as manga_router
from app.routers.outlines import router as outlines_router
from app.routers.prediction import router as prediction_router
from app.routers.refs import router as refs_router
from app.routers.reports import router as reports_router
from app.routers.stories import router as stories_router
from app.routers.system import router as system_router
from app.routers.tasks import router as tasks_router
from app.routers.thumbnails import router as thumbnails_router
from app.routers.users import router as users_router
from app.routers.volumes import router as volumes_router

# 注册顺序：更具体的路径先于更泛化的（防止参数冲突）
ALL_ROUTERS = [
    auth_router,
    llm_endpoints_router,  # /api/users/me/llm-endpoints 必须先于 /api/users/* 通用路由
    users_router,
    system_router,
    tasks_router,          # /api/tasks 独立路由
    thumbnails_router,
    import_export_router,  # /api/stories/import 必须先于 /api/stories/{id}
    refs_router,
    manga_router,
    outlines_router,       # /api/stories/{id}/outline/* 先于 /api/stories/{id}
    analysis_router,       # /api/stories/{id}/analysis/* 先于 /api/stories/{id}
    graph_router,          # /api/stories/{id}/build-graph, /entities, /graph-search, /foreshadowing, /insight-forge, /panorama-search, /reset-graph, /entity/{name}
    prediction_router,     # /api/stories/{id}/predict, /simulate, /interview, /agent-chat, /generate-ontology
    character_router,      # /api/stories/{id}/enrich-character, /batch-enrich-characters
    reports_router,        # /api/stories/{id}/analysis-report
    ai_router,
    volumes_router,
    chapters_router,
    stories_router,
]
