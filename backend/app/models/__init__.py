"""ORM 模型分文件入口。"""
from app.core.database import Base

from app.models.user import User  # noqa: F401
from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind  # noqa: F401
from app.models.story import Story, Volume, StoryAssetGroup  # noqa: F401
from app.models.chapter import Chapter, ChatMessage  # noqa: F401
from app.models.manga import MangaImage, MangaJob, MangaJobStatus  # noqa: F401
from app.models.usage import UsageLog, UsageKind  # noqa: F401
from app.models.foreshadowing import ForeshadowingTransition  # noqa: F401
from app.models.general_draft import GeneralDraft  # noqa: F401
from app.models.craft_doc import CraftDoc  # noqa: F401
from app.models.writing_log import WritingLog  # noqa: F401
from app.models.writing_goal import WritingGoal  # noqa: F401
from app.models.story_draft import StoryDraft  # noqa: F401
from app.models.chapter_revision import ChapterRevision  # noqa: F401
from app.models.ai_conversation import AiConversation, AiMessage  # noqa: F401
from app.models.analysis_result import AnalysisResult  # noqa: F401
from app.models.script_outline import ScriptOutline  # noqa: F401
from app.models.prompt_template import PromptTemplate, PromptTemplateFavorite  # noqa: F401
from app.models.task_model import UserTaskModel  # noqa: F401
from app.models.analyzer import (  # noqa: F401  分析引擎表（analyzer_*）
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
    AnalyzerWorldStructureOverride,
    AnalyzerEntityOverride,
    AnalyzerEntityDictionary,
    AnalyzerAppSetting,
    AnalyzerUsageEvent,
    AnalyzerBenchmarkRecord,
    AnalyzerHierarchySnapshot,
    AnalyzerChapterEmbedding,
    AnalyzerEntityEmbedding,
)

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
    "ForeshadowingTransition",
    "GeneralDraft",
    "WritingLog",
    "WritingGoal",
    "ChapterRevision",
    "AiConversation",
    "AiMessage",
    "AnalysisResult",
    "ScriptOutline",
    "PromptTemplate",
    "PromptTemplateFavorite",
    "UserTaskModel",
]

