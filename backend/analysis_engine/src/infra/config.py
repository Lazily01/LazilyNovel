from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DATA_DIR = Path(os.environ.get("AI_READER_DATA_DIR", Path.home() / ".ai-reader-v2"))
# ChromaDB 已退役（向量统一到主应用 Postgres pgvector，见 embedding_service）
GEONAMES_DIR = DATA_DIR / "geonames"

# ─── 本地 Ollama 环境 ────────────────────────────────
# 分析任务使用的文本/embedding 模型统一来自主应用「AI 模型设置」的激活端点
# （文本：src/infra/llm_client.get_llm_client；embedding：src/services/embedding_service）。
# 这里的 OLLAMA_* 只服务本地环境管理与 embedding 降级链。
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "BAAI/bge-base-zh-v1.5")

# 抽取单次输出 token 上限（防长输出截断浪费）
LLM_MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "16384"))

# VoT (Visualization-of-Thought) spatial reasoning guide injection.
# When True, a spatial reasoning guide is injected into the extraction prompt
# to improve spatial relationship extraction quality.
VOT_SPATIAL_ENABLED: bool = True

# LLM quality review for aggregated entity profiles (Phase 2).
# When True, a single LLM call reviews top entities after aggregation.
LLM_QUALITY_REVIEW: bool = False

# Context window size (tokens). Auto-detected at startup from the active
# endpoint (see context_budget.detect_and_update_context_window);
# 8192 = conservative default.
CONTEXT_WINDOW_SIZE: int = 8192


def update_context_window(size: int) -> None:
    """Update CONTEXT_WINDOW_SIZE at runtime (called after detection)."""
    global CONTEXT_WINDOW_SIZE  # noqa: PLW0603
    CONTEXT_WINDOW_SIZE = size


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    GEONAMES_DIR.mkdir(parents=True, exist_ok=True)
