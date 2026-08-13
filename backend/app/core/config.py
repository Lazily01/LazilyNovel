"""
集中式配置 —— 所有 env 在这里读一次，业务代码用 settings 实例。
- 强类型（pydantic-settings 自动校验）
- 单例（lru_cache）
- 启动期失败：env 不合法立刻 raise，避免运行中半挂
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent  # backend/


class Settings(BaseSettings):
    """业务配置。所有字段名小写，自动从 env 读取（大小写不敏感）。"""

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ─── 运行环境 ──────────────────────────────────────────
    app_env: Literal["dev", "test", "prod"] = "dev"
    app_name: str = "LazilyNovel"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # ─── 服务监听 ──────────────────────────────────────────
    host: str = "127.0.0.1"
    port: int = 8000
    reload: bool = True
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # ─── 数据库 ────────────────────────────────────────────
    database_url: str = "postgresql://postgres:postgres@localhost:5432/lazilynovel"
    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_recycle: int = 3600
    db_pool_pre_ping: bool = True

    # ─── 安全 ─────────────────────────────────────────────
    # 用于 Fernet 加密存储 LLM API key，必须修改为随机值
    secret_key: SecretStr = Field(
        default=SecretStr("dev-secret-key-change-me-in-production-please"),
        description="Fernet 加密密钥，用于加密存储 LLM API key，部署前必须改为随机值",
    )

    # ─── 上传 / 限制 ──────────────────────────────────────
    max_upload_bytes: int = 10 * 1024 * 1024  # 10MB
    max_character_profile_chars: int = 20000
    max_imported_novel_chars: int = 5_000_000  # 500万字，长篇小说也装得下
    max_import_zip_bytes: int = 500 * 1024 * 1024  # 500MB
    max_import_file_bytes: int = 500 * 1024 * 1024  # 电子书文件导入上限（txt/epub/mobi/azw3）
    max_ref_images_per_level: int = 4

    # ─── 文本/图像模型 fallback ─────────────────────────
    # 已废弃 —— PR3 之后所有 LLM 端点都从 llm_endpoints 表读用户激活的端点。
    # 仅保留 image_model / image_size / image_quality / image_api_base_url 作为
    # 默认值常量，给 image_model.build_image_config 在 size/quality 缺省时兜底用。
    image_api_base_url: str = "https://api.duojie.games/v1"
    image_model: str = "gpt-image-2"
    image_size: str = "1024x1536"
    image_quality: Literal["low", "medium", "high", "auto"] = "medium"

    # ─── 图像生成可调参数（之前是魔法数字） ─────────────
    image_max_retries: int = 3
    image_retry_delay_seconds: int = 5
    image_max_ref_side: int = 1024
    image_request_timeout: int = 600
    image_heartbeat_interval: int = 30

    # ─── 缩略图 ───────────────────────────────────────────
    thumbnail_widths: str = "320,480,720,960,1280"
    thumbnail_quality: int = 76

    # ─── 限流 ─────────────────────────────────────────────
    rate_limit_enabled: bool = False
    rate_limit_default: str = "60/minute"
    rate_limit_ai_text: str = "20/minute"
    rate_limit_ai_image: str = "10/minute"
    redis_url: str = ""  # 留空则使用进程内存 storage

    # ─── 知识图谱（Neo4j + Graphiti）──────────────────────
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    # 本机默认值仅供首次启动；prod 启动校验会强制要求修改（见 main.py 的 _validate_prod_secrets）
    neo4j_password: str = "lazilynovel2024"
    graphiti_enabled: bool = True
    # 图谱构建并行度：1 保证前后章节上下文完全连续（质量最优，最慢）；
    # 4 是速度与质量的平衡点——同批章节看不到彼此刚抽取的实体，
    # 但跨批上下文仍链接，中小篇幅几乎无损，大部头提速明显。
    graph_parallel_batch: int = 4

    # ─── Embedding（图谱向量化）──────────────────────────
    # provider: "ollama"=Ollama 本地 bge-m3, "local"=sentence-transformers BGE-M3, "api"=远程端点
    embedding_provider: Literal["ollama", "local", "api"] = "ollama"
    # Ollama 模型名（provider=ollama 时生效）
    embedding_ollama_model: str = "bge-m3"
    # 本地模型（provider=local 时生效，首次用会自动下载 ~2GB）
    embedding_local_model: str = "BAAI/bge-m3"
    # 远程 API（provider=api 时生效）
    embedding_api_base_url: str = ""
    embedding_api_key: str = ""
    embedding_api_model: str = "text-embedding-3-small"
    # 向量维度（bge-m3=1024，OpenAI small=1536）
    embedding_dim: int = 1024

    # ─── 文件存储 ─────────────────────────────────────────
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_root: Path = BACKEND_DIR / "manga_outputs"
    # S3 字段保留：未来切换不改业务代码
    s3_bucket: str = ""
    s3_region: str = ""
    s3_endpoint_url: str = ""
    s3_access_key: str = ""
    s3_secret_key: SecretStr | None = None

    # ─── deprecated（PR2 之前用的全局共享 token） ─────────
    api_token: str = ""

    # ─── TTS / 有声书 ────────────────────────────────
    tts_default_engine: str = "edge"  # "edge" | "minimax"
    minimax_api_key: str = ""
    minimax_base_url: str = "https://api.minimax.chat"
    audio_output_dir: str = "data/audio"

    # ─── 派生属性 / 校验 ──────────────────────────────────
    @field_validator("cors_origins", mode="before")
    @classmethod
    def _strip_cors(cls, v: str) -> str:
        return v.strip() if isinstance(v, str) else v

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def thumbnail_widths_tuple(self) -> tuple[int, ...]:
        return tuple(int(w) for w in self.thumbnail_widths.split(",") if w.strip())

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_prod(self) -> bool:
        return self.app_env == "prod"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# 便捷导出（业务代码 from app.core.config import settings 即可）
settings = get_settings()
