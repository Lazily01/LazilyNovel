"""
统一异常体系（数据底座层）。

历史：原本定义在 app/exceptions.py，但分析引擎 analysis_engine/** 禁止 import
app.*（架构红线，CI 有 grep 门禁），又需要抛同样的语义异常。因此把物理定义
下沉到本模块，app/exceptions.py 与 analysis_engine 都从这里取同一个类对象，
保证 app.main 的全局 handler 对引擎抛出的异常 isinstance 仍然成立。

- 业务层抛 AppError 子类，路由层不用每个都 try
- 全局 handler 把它们转成统一响应格式
- 响应格式：{"error": {"code": "STR", "message": "...", "detail": {...}}}
"""
from __future__ import annotations

from typing import Any


class AppError(Exception):
    """业务异常基类。"""

    code: str = "APP_ERROR"
    status_code: int = 500
    message: str = "Internal error"

    def __init__(
        self,
        message: str | None = None,
        *,
        detail: dict[str, Any] | None = None,
        status_code: int | None = None,
    ):
        super().__init__(message or self.message)
        if message:
            self.message = message
        if status_code is not None:
            self.status_code = status_code
        self.detail = detail or {}


# ─── 4xx ────────────────────────────────────────────────


class BadRequest(AppError):
    code = "BAD_REQUEST"
    status_code = 400
    message = "Bad request"


class Unauthorized(AppError):
    code = "UNAUTHORIZED"
    status_code = 401
    message = "Authentication required"


class Forbidden(AppError):
    code = "FORBIDDEN"
    status_code = 403
    message = "Permission denied"


class NotFound(AppError):
    code = "NOT_FOUND"
    status_code = 404
    message = "Resource not found"


class Conflict(AppError):
    code = "CONFLICT"
    status_code = 409
    message = "Resource conflict"


class PayloadTooLarge(AppError):
    code = "PAYLOAD_TOO_LARGE"
    status_code = 413
    message = "Payload too large"


class UnsupportedMediaType(AppError):
    code = "UNSUPPORTED_MEDIA_TYPE"
    status_code = 415
    message = "Unsupported media type"


class RateLimited(AppError):
    code = "RATE_LIMITED"
    status_code = 429
    message = "Too many requests"


class ValidationFailed(AppError):
    code = "VALIDATION_FAILED"
    status_code = 422
    message = "Validation failed"


# ─── 5xx 业务相关 ────────────────────────────────────────


class UpstreamError(AppError):
    """LLM / 图像生成 API 出错。"""

    code = "UPSTREAM_ERROR"
    status_code = 502
    message = "Upstream service failed"


class StorageError(AppError):
    code = "STORAGE_ERROR"
    status_code = 500
    message = "Storage failure"


# ─── 业务专用 ────────────────────────────────────────────


class MissingApiKey(BadRequest):
    code = "MISSING_API_KEY"

    def __init__(self, provider: str):
        super().__init__(f"Missing API key for {provider}", detail={"provider": provider})


class QuotaExceeded(AppError):
    code = "QUOTA_EXCEEDED"
    status_code = 429
    message = "Daily quota exceeded"


class ChapterContentLocked(Conflict):
    code = "CHAPTER_CONTENT_LOCKED"
    message = "Chapter content is locked for the current operation"
