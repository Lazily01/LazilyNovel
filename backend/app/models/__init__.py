"""app/models —— 主应用侧 ORM 模型聚合入口。

分工（见 docs/adr/ADR-0001-decouple-analysis-engine.md）：
    - 正文域与分析域的共用模型物理位于 shared/models（引擎也要消费，
      引擎不得反向 import app）
    - 本包持有主应用独有的功能域模型，并继续作为「全量模型注册」的入口：
      alembic autogenerate、create_all 等只 import 本包即可看到全部表
"""
from shared.database import Base  # noqa: F401

# ── 共用模型（物理在 shared/models，此处 re-export 保持聚合语义）──
from shared.models.user import User  # noqa: F401
from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind  # noqa: F401
from shared.models.story import Story, Volume, StoryAssetGroup  # noqa: F401
from shared.models.chapter import Chapter, ChatMessage  # noqa: F401
from shared.models.analyzer import (  # noqa: F401  分析引擎表（analyzer_*）
    AnalyzerNovel,
    AnalyzerChapter,
    AnalyzerChapterFact,
    AnalyzerConversation,
    AnalyzerMessage,
    AnalyzerUserState,
    AnalyzerBookmark,
    AnalyzerAnalysisTask,
    AnalyzerMapLayout,
    AnalyzerMapUserOverride,
    AnalyzerWorldStructure,
    AnalyzerLayerLayout,
    AnalyzerEntityOverride,
    AnalyzerEntityDictionary,
    AnalyzerAppSetting,
    AnalyzerUsageEvent,
    AnalyzerBenchmarkRecord,
    AnalyzerHierarchySnapshot,
    AnalyzerChapterEmbedding,
    AnalyzerEntityEmbedding,
)

# ── 主应用独有模型 ──
from app.models.manga import MangaImage, MangaJob, MangaJobStatus  # noqa: F401
from app.models.usage import UsageLog, UsageKind  # noqa: F401
from app.models.general_draft import GeneralDraft  # noqa: F401
from app.models.craft_doc import CraftDoc  # noqa: F401
from app.models.writing_log import WritingLog  # noqa: F401
from app.models.writing_goal import WritingGoal  # noqa: F401
from app.models.story_draft import StoryDraft  # noqa: F401
from app.models.chapter_revision import ChapterRevision  # noqa: F401
from app.models.ai_conversation import AiConversation, AiMessage  # noqa: F401
from app.models.conversation_turn import ConversationTurn  # noqa: F401
from app.models.analysis_result import AnalysisResult  # noqa: F401
from app.models.script_outline import ScriptOutline  # noqa: F401
from app.models.prompt_template import PromptTemplate, PromptTemplateFavorite  # noqa: F401
from app.models.task_model import UserTaskModel  # noqa: F401
from app.models.generation_job import GenerationJob, GenerationJobKind, GenerationJobStatus  # noqa: F401
from app.models.chapter_run import ChapterRun  # noqa: F401

__all__ = [
    "Base",
    "User",
    "LLMEndpoint",
    "LLMEndpointKind",
    "Story",
    "Volume",
    "StoryAssetGroup",
    "Chapter",
    "ChatMessage",
    "MangaImage",
    "MangaJob",
    "MangaJobStatus",
    "CraftDoc",
    "UsageLog",
    "UsageKind",
    "GeneralDraft",
    "WritingLog",
    "WritingGoal",
    "ChapterRevision",
    "AiConversation",
    "AiMessage",
    "ConversationTurn",
    "AnalysisResult",
    "ScriptOutline",
    "PromptTemplate",
    "PromptTemplateFavorite",
    "UserTaskModel",
    "GenerationJob",
    "GenerationJobStatus",
    "GenerationJobKind",
    "ChapterRun",
]
