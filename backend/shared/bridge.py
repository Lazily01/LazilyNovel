"""主应用 → 引擎的业务能力注入点（依赖倒置的唯一通道）。

背景（docs/adr/ADR-0001-decouple-analysis-engine.md）：
    引擎大部分依赖是数据层（shared/models 已解决），但有 3 处是真正的
    「业务能力」，不宜搬进 shared：API Key 解密（依赖 Fernet 与端点语义）、
    风格约束抽取、写作模型配置构造。引擎不得 import app.services.*，
    改由主应用在启动时把实现注册进来。

约定：
    - 主应用在 ensure_analysis_engine_importable()（app/core/analysis_engine.py）
      挂载引擎时调用 register_business_capabilities()，**一次性全量注册**
    - 未注册就调用 → LookupError（fail fast，绝不静默降级）
    - 引擎侧调用签名与原 app.services.* 完全一致，调用点只改 import 行
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable
from typing import Any, Callable

logger = logging.getLogger("shared.bridge")

# ── 能力槽位 ──
# decode_api_key(endpoint: LLMEndpoint) -> str                （同步）
# extract_style_constraint(text: str, cfg) -> dict            （async）
# build_text_config(...) -> TextModelConfig                   （同步，构造器风格）
_decode_api_key: Callable[[Any], str] | None = None
_extract_style_constraint: Callable[[str, Any], Awaitable[dict]] | None = None
_build_text_config: Callable[..., Any] | None = None

_REGISTERED = False


def register_business_capabilities(
    *,
    decode_api_key: Callable[[Any], str],
    extract_style_constraint: Callable[[str, Any], Awaitable[dict]],
    build_text_config: Callable[..., Any],
) -> None:
    """主应用启动时注入三个业务能力实现。重复注册以后到者为准。"""
    global _decode_api_key, _extract_style_constraint, _build_text_config, _REGISTERED
    _decode_api_key = decode_api_key
    _extract_style_constraint = extract_style_constraint
    _build_text_config = build_text_config
    _REGISTERED = True
    logger.info("shared.bridge: business capabilities registered")


def _require(name: str, impl: object) -> object:
    if impl is None:
        raise LookupError(
            f"shared.bridge: 能力「{name}」未注册 —— 引擎被独立启动？"
            f"主应用挂载引擎时必须调用 register_business_capabilities()"
        )
    return impl


def decode_api_key(endpoint: Any) -> str:
    """解密 LLM 端点的 api_key（原 app.services.llm_endpoint_service.decode_api_key）。"""
    return _require("decode_api_key", _decode_api_key)(endpoint)  # type: ignore[misc]


async def extract_style_constraint(text: str, cfg: Any) -> dict:
    """从样本抽取风格约束（原 app.services.style_service.extract_style_constraint）。"""
    return await _require("extract_style_constraint", _extract_style_constraint)(text, cfg)  # type: ignore[misc]


def build_text_config(*args: Any, **kwargs: Any) -> Any:
    """构造写作模型配置（原 app.services.text_model.build_text_config）。"""
    return _require("build_text_config", _build_text_config)(*args, **kwargs)
