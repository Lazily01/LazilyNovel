"""
结构化日志配置。
- dev: 人类可读
- prod: JSON 行格式（便于 ELK / Loki 采集）
- 所有第三方库（uvicorn / httpx / sqlalchemy）统一接管
"""
from __future__ import annotations

import json
import logging
import logging.config
import sys
from contextvars import ContextVar
from datetime import datetime, timezone

from app.core.config import settings

# 请求级上下文：让每条日志都自动带上 request_id / user_id
request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_ctx: ContextVar[int | None] = ContextVar("user_id", default=None)


class ContextFilter(logging.Filter):
    """把 contextvars 的值塞到 LogRecord 上，formatter 才能取到。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get() or "-"
        record.user_id = user_id_ctx.get() or "-"
        return True


class JsonFormatter(logging.Formatter):
    """生产环境用：每条日志一行 JSON。"""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
            "user_id": getattr(record, "user_id", "-"),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging() -> None:
    """应用启动时调一次。"""
    is_prod = settings.is_prod
    formatter = "json" if is_prod else "console"

    logging.config.dictConfig({
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {
            "context": {"()": ContextFilter},
        },
        "formatters": {
            "console": {
                "format": "%(asctime)s [%(levelname)s] %(name)s [req=%(request_id)s user=%(user_id)s] %(message)s",
                "datefmt": "%H:%M:%S",
            },
            "json": {"()": JsonFormatter},
        },
        "handlers": {
            "default": {
                "class": "logging.StreamHandler",
                "stream": sys.stdout,
                "formatter": formatter,
                "filters": ["context"],
            },
        },
        "loggers": {
            # 业务日志
            "app": {"level": settings.log_level, "handlers": ["default"], "propagate": False},
            # 第三方
            "uvicorn": {"level": "INFO", "handlers": ["default"], "propagate": False},
            "uvicorn.error": {"level": "INFO", "handlers": ["default"], "propagate": False},
            "uvicorn.access": {"level": "INFO", "handlers": ["default"], "propagate": False},
            "httpx": {"level": "WARNING", "handlers": ["default"], "propagate": False},
            "httpcore": {"level": "WARNING", "handlers": ["default"], "propagate": False},
            "sqlalchemy.engine": {"level": "WARNING", "handlers": ["default"], "propagate": False},
        },
        "root": {"level": settings.log_level, "handlers": ["default"]},
    })


def get_logger(name: str) -> logging.Logger:
    """业务代码统一入口：from app.core.logging import get_logger; logger = get_logger(__name__)"""
    return logging.getLogger(f"app.{name}" if not name.startswith("app.") else name)
