"""所有路由入口。"""
from app.routers.ai import router as ai_router
from app.routers.ai_conversations import router as ai_conversations_router
from app.routers.analysis import router as analysis_router, chapter_router as analysis_chapter_router
from app.routers.analysis_results import router as analysis_results_router
from app.routers.audio import router as audio_router
from app.routers.auth import router as auth_router
from app.routers.chapters import router as chapters_router
from app.routers.craft import router as craft_router
from app.routers.market import router as market_router
from app.routers.memory_corrections import router as memory_corrections_router
from app.routers.general_drafts import router as general_drafts_router
from app.routers.graph import router as graph_router
from app.routers.import_export import router as import_export_router
from app.routers.llm_endpoints import router as llm_endpoints_router
from app.routers.manga import router as manga_router
from app.routers.outlines import router as outlines_router
from app.routers.refs import router as refs_router
from app.routers.script import chapter_router as script_chapter_router, story_router as script_story_router
from app.routers.script_writing import router as script_writing_router
from app.routers.stories import router as stories_router
from app.routers.style import router as style_router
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
    general_drafts_router, # /api/general-drafts 通用写作草稿
    thumbnails_router,
    import_export_router,  # /api/stories/import 必须先于 /api/stories/{id}
    refs_router,
    manga_router,
    outlines_router,       # /api/stories/{id}/outline/* 先于 /api/stories/{id}
    analysis_router,       # /api/stories/{id}/analysis/* 先于 /api/stories/{id}
    analysis_results_router,  # /api/stories/{id}/analysis-results
    analysis_chapter_router,  # /api/chapters/{id}/consistency-check（一致性检查）
    script_story_router,      # /api/stories/{id}/convert-script
    script_chapter_router,    # /api/chapters/{id}/storyboard-script
    audio_router,              # /api/tts + /api/audio + /api/stories/{id}/audiobook
    graph_router,
    memory_corrections_router,  # /api/stories/{id}/memory-facts + /memory-corrections（记忆勘误）
    ai_router,
    ai_conversations_router,  # /api/stories/{id}/conversations + /api/conversations/{id}
    market_router,           # /api/market 扫榜 / 拆解 / 新书设定（独立前缀，顺序无关）
    craft_router,            # /api/stories/{id}/craft/* 五阶段创作材料（先于 /api/stories/{id}）
    style_router,            # /api/stories/{id}/style-extract 文风样章提取（先于 /api/stories/{id}）
    volumes_router,
    chapters_router,
    script_writing_router,   # /api/scripts 剧本写作（新建/大纲/逐集流式）
    stories_router,
]
