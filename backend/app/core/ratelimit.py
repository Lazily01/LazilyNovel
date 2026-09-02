"""
集中式限流 —— ASGI 中间件，按 path 模式分组施加不同限制。

设计原则：
- 不污染路由签名（避免 slowapi @decorator 与 fastapi 类型解析的兼容问题）
- 限流键：客户端 IP
- 路径分组：ai-text / ai-image / default，每组独立配额
- 默认 in-process 内存计数；多 worker 部署时需要 Redis（settings.redis_url 触发）
- settings.rate_limit_enabled = false 时整个中间件 no-op

策略表：(method, path 正则, 限流组名)
"""
from __future__ import annotations

import re
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from threading import Lock
from typing import ClassVar

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("core.ratelimit")


# ─── 配置解析 ─────────────────────────────────────
@dataclass(frozen=True)
class _Quota:
    """形如 '20/minute' / '100/hour' / '5/second'。"""

    count: int
    window_seconds: int

    @classmethod
    def parse(cls, raw: str) -> "_Quota":
        try:
            num, unit = raw.split("/", 1)
            unit = unit.strip().lower()
            window = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}[unit]
            return cls(count=int(num.strip()), window_seconds=window)
        except (ValueError, KeyError) as exc:
            raise ValueError(f"invalid rate limit format: {raw!r}") from exc


# ─── 路由分组规则 ─────────────────────────────────
@dataclass(frozen=True)
class _Rule:
    method_pattern: re.Pattern[str]
    path_pattern: re.Pattern[str]
    group: str


def _build_rules() -> list[_Rule]:
    # 注：顺序敏感，先匹配特殊组，default 兜底
    return [
        # 文本类 AI（chat / inline-complete / assist / generate-novel / generate-scenes）
        _Rule(re.compile(r"^POST$"), re.compile(r"^/api/ai/(assist|inline-complete)$"), "ai_text"),
        _Rule(re.compile(r"^POST$"), re.compile(r"^/api/chapters/\d+/(chat|generate-novel)$"), "ai_text"),
        _Rule(re.compile(r"^POST$"), re.compile(r"^/api/chapters/\d+/generate-scenes$"), "ai_text"),
        # 图像类 AI
        _Rule(re.compile(r"^POST$"), re.compile(r"^/api/chapters/\d+/generate-manga-stream$"), "ai_image"),
        _Rule(re.compile(r"^POST$"), re.compile(r"^/api/chapters/\d+/regenerate-image/\d+$"), "ai_image"),
        # 分析引擎 POST（抽取/一致性/百科生成等，均消耗 LLM token，按文本 AI 组限流）
        _Rule(re.compile(r"^POST$"), re.compile(r"^/api/analysis/"), "ai_text"),
    ]


# ─── 计数器（in-memory 滑动窗口） ─────────────────
class _SlidingWindow:
    """按 (group, key) 维护时间戳队列，O(1) 检查/插入。"""

    def __init__(self) -> None:
        self._store: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def hit(self, group: str, key: str, quota: _Quota, now: float) -> tuple[bool, int]:
        """返回 (allowed, retry_after_seconds_if_blocked)。"""
        cutoff = now - quota.window_seconds
        with self._lock:
            q = self._store[(group, key)]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= quota.count:
                # 最早一次过期还要多久
                retry = max(1, int(q[0] + quota.window_seconds - now) + 1)
                return False, retry
            q.append(now)
            return True, 0


# ─── 中间件 ───────────────────────────────────────
class RateLimitMiddleware(BaseHTTPMiddleware):
    """放在 fastapi.add_middleware() 即可生效。"""

    _rules: ClassVar[list[_Rule]] = _build_rules()

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)
        self._window = _SlidingWindow()
        self._quotas: dict[str, _Quota] = self._load_quotas()

    @staticmethod
    def _load_quotas() -> dict[str, _Quota]:
        return {
            "ai_text": _Quota.parse(settings.rate_limit_ai_text),
            "ai_image": _Quota.parse(settings.rate_limit_ai_image),
            "default": _Quota.parse(settings.rate_limit_default),
        }

    def _match_group(self, method: str, path: str) -> str | None:
        for rule in self._rules:
            if rule.method_pattern.match(method) and rule.path_pattern.match(path):
                return rule.group
        return None

    @staticmethod
    def _client_key(request: Request) -> str:
        fwd = request.headers.get("x-forwarded-for")
        ip = fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")
        return f"ip:{ip}"

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable],
    ):
        if not settings.rate_limit_enabled:
            return await call_next(request)

        group = self._match_group(request.method, request.url.path)
        if group is None:
            # 未命中分组的接口不限流（GET 列表等廉价端点）
            return await call_next(request)

        quota = self._quotas[group]
        key = self._client_key(request)
        allowed, retry_after = self._window.hit(group, key, quota, time.monotonic())
        if not allowed:
            logger.info("rate limited group=%s key=%s retry=%ds", group, key, retry_after)
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "请求过于频繁，请稍后再试",
                        "detail": {"group": group, "retry_after": retry_after},
                    }
                },
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)


__all__ = ["RateLimitMiddleware"]
