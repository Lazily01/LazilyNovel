"""所有路由入口。

注册顺序的真实约束（经 AST 同形分析验证，其余顺序调整不影响匹配）：
- 静态字面量路径必须先于同形参数路径注册（FastAPI 按注册顺序匹配）。
  例如 /api/stories/import 必须先于 /api/stories/{story_id}。
- 因此所有 /api/stories 子资源 router（outlines/craft/style/analysis/
  chapters_story/volumes_story/graph/import_export
  等）一律排在 stories_router 之前；stories_router 恒放最后。
- 顺序断言见 tests/test_router_order.py。
"""
from app.routers.ai import router as ai_router
from app.routers.ai_conversations import router as ai_conversations_router
from app.routers.conversation_turns import router as conversation_turns_router
from app.routers.analysis import router as analysis_router, chapter_router as analysis_chapter_router
from app.routers.analysis_results import router as analysis_results_router
from app.routers.auth import router as auth_router
from app.routers.chapters import router as chapters_router, story_router as chapters_story_router
from app.routers.craft import router as craft_router
from app.routers.market import router as market_router
from app.routers.memory_corrections import router as memory_corrections_router
from app.routers.general_drafts import router as general_drafts_router
from app.routers.generation_jobs import router as generation_jobs_router
from app.routers.graph import router as graph_router
from app.routers.import_export import router as import_export_router
from app.routers.llm_services import router as llm_services_router
from app.routers.llm_endpoints import router as llm_endpoints_router
from app.routers.outlines import router as outlines_router
from app.routers.prompt_templates import router as prompt_templates_router
from app.routers.quality import router as quality_router
from app.routers.script_writing import router as script_writing_router
from app.routers.stories import router as stories_router
from app.routers.story_drafts import router as story_drafts_router
from app.routers.style import router as style_router
from app.routers.system import router as system_router
from app.routers.task_models import router as task_models_router
from app.routers.tasks import router as tasks_router
from app.routers.thumbnails import router as thumbnails_router
from app.routers.users import router as users_router
from app.routers.volumes import router as volumes_router, story_router as volumes_story_router
from app.routers.writing_packs import router as writing_packs_router

ALL_ROUTERS = [
    auth_router,
    llm_services_router,
    llm_endpoints_router,  # /api/users/me/llm-endpoints 必须先于 /api/users/* 通用路由
    task_models_router,    # /api/users/me/task-models 任务模型路由
    users_router,
    system_router,
    tasks_router,          # /api/tasks 独立路由
    general_drafts_router,  # /api/general-drafts 通用写作草稿
    generation_jobs_router,  # /api/generation-jobs 生成任务账本（顺序无关）
    story_drafts_router,    # /api/story-drafts 历史建书快照
    thumbnails_router,
    import_export_router,  # /api/stories/import 静态路径必须先于 /api/stories/{id}
    outlines_router,       # /api/stories/{id}/outline/*
    prompt_templates_router,  # /api/prompt-templates + /api/stories/{id}/style-template
    analysis_router,       # /api/stories/{id}/analysis/*
    analysis_results_router,  # /api/stories/{id}/analysis-results
    analysis_chapter_router,  # /api/chapters/{id}/consistency-check
    graph_router,             # /api/stories/{id}/build-graph 等
    memory_corrections_router,  # /api/stories/{id}/memory-facts + /memory-corrections
    ai_router,
    ai_conversations_router,  # /api/stories/{id}/conversations + /api/conversations/{id}
    conversation_turns_router,  # /api/conversations/{id}/turns + /api/conversation-turns/{id}
    market_router,           # /api/market 独立前缀，顺序无关
    craft_router,            # /api/stories/{id}/craft/*
    style_router,            # /api/stories/{id}/style-extract
    volumes_story_router,    # /api/stories/{id}/volumes
    volumes_router,          # /api/volumes/{id}
    chapters_story_router,   # /api/stories/{id}/chapters + search/replace/reorder
    chapters_router,         # /api/chapters/{id}/...
    script_writing_router,   # /api/scripts 剧本写作
    writing_packs_router,    # /api/writing-packs 文风/平台/工作流包（静态前缀）
    quality_router,          # /api/quality/score 正文质量体检（静态前缀）
    stories_router,          # /api/stories/{story_id} 参数路由——恒放最后
]
