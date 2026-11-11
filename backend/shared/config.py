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

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from shared.env_sanitize import sanitize_no_proxy

# 进程启动即净化 NO_PROXY：见 shared/env_sanitize.py 的故障说明。
# 必须在任何 httpx client 构造之前执行 —— config 是全仓最早的导入点。
sanitize_no_proxy()

# backend/ 目录（本文件在 backend/shared/config.py，故上溯两级）。
#
# ⚠️ 2026-09-22 修正一处静默偏移：本模块原先物理在 `app/core/config.py`（上溯三级），
# 按 ADR-0001 下沉到 `shared/` 后少了一层，`parents[3]` 从此指向**仓库根**
# （LazilyNovel/）而不是 backend/ —— 三处后果全都不报错、只表现为「东西不见了」：
#   · storage_local_root 变成仓库根的 manga_outputs（空目录）→ 封面/出图全 404，
#     而真实的 6.6MB 图片一直躺在 backend/manga_outputs；新上传还会写进那个空目录；
#   · TASKS_DIR 变成仓库根的 .tasks → 任务账本按时间劈成两半（backend/.tasks 100 个
#     / 仓库根 .tasks 20 个，互不可见）；
#   · env_file 变成仓库根的 .env（不存在）→ backend/.env 从未被加载。
# 判据：BACKEND_DIR 必须满足 (BACKEND_DIR / "main.py").exists()，有测试守着
# （tests/test_config_paths.py）。
BACKEND_DIR = Path(__file__).resolve().parent.parent  # backend/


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
    app_name: str = "懒人写作"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # 扫榜脚本使用的 Node 绝对路径；留空时自动探测 PATH、Homebrew、nvm 等位置。
    lazily_node_bin: str = ""

    # ─── 服务监听 ──────────────────────────────────────────
    host: str = "127.0.0.1"
    port: int = 8000
    # 热重载开关：dev 默认开，prod 由 _validate_prod 强制关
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
    max_imported_novel_chars: int = 10_000_000  # 1000万字，超长网文也装得下
    # 长短篇软阈值（结构建议，不拦截写作）：短篇 ≤10万字 且 ≤50章
    short_story_max_chars: int = 100_000
    short_story_max_chapters: int = 50
    # 短篇升级长篇时的自动分卷大小（每卷章数）
    long_upgrade_volume_size: int = 50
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

    # ─── 文件存储 ─────────────────────────────────────────
    # 目前只有本地存储；S3 等对象存储待实际实现后再加字段（不预留空配置）
    storage_local_root: Path = BACKEND_DIR / "manga_outputs"
    tasks_local_root: Path = BACKEND_DIR / ".tasks"

    # ─── deprecated（PR2 之前用的全局共享 token） ─────────
    api_token: str = ""

    # ─── TTS / 有声书 ────────────────────────────────
    tts_default_engine: str = "edge"  # "edge" | "minimax"
    minimax_api_key: SecretStr = SecretStr("")
    minimax_base_url: str = "https://api.minimax.chat"
    audio_output_dir: str = "data/audio"

    # ─── 派生属性 / 校验 ──────────────────────────────────
    @field_validator("cors_origins", mode="before")
    @classmethod
    def _strip_cors(cls, v: str) -> str:
        return v.strip() if isinstance(v, str) else v

    # 生产环境硬约束：启动失败好过静默带病运行
    @model_validator(mode="after")
    def _validate_prod(self) -> "Settings":
        if self.app_env == "prod":
            if self.reload:
                raise ValueError(
                    "prod 环境不允许 reload=True：热重载会随日志写入死循环重启并杀死长任务，"
                    "请设置 RELOAD=false"
                )
            weak_key = self.secret_key.get_secret_value().strip().lower()
            if weak_key in {
                "dev-secret-key-change-me-in-production-please",
                "test-secret-key-do-not-use-in-real-deployments",
                "change-me",
                "changeme",
                "__change_me_before_deploy__",
            }:
                raise ValueError(
                    "prod 环境禁止使用默认/弱 SECRET_KEY：它是 Fernet 密钥，泄露即密钥泄露"
                )
        return self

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


# 便捷导出（业务代码 from shared.config import settings；
# app.core.config 为其 sys.modules 别名，二者同一模块对象）
settings = get_settings()
