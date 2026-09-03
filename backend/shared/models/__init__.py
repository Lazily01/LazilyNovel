"""shared.models —— 主应用与分析引擎共用的 ORM 模型。

归属标准：分析引擎直接消费的表（正文域 users/stories/chapters/llm_endpoints
+ 分析域 analyzer_* 21 张）物理放在这里，与主应用共享同一 Base.metadata，
Alembic 迁移链不受影响（alembic/env.py 经 app.models 聚合注册，链路不变）。

主应用独有的功能域模型（manga / manga_jobs / craft_doc / script_outline /
ai_conversation / story_draft / ...）留在 app/models —— 它们 FK 指向本包的表
（app → shared 单向），relationship 用注册表字符串解析，跨包无碍。
"""
from shared.models.user import User, UserRole, UserStatus  # noqa: F401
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
