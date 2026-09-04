"""analysis_engine（src.*）导入路径的唯一入口。

分析引擎与主应用同进程运行，引擎代码在 backend/analysis_engine/src，
以 `import src.*` 形式使用。所有调用点统一走 ensure_analysis_engine_importable()，
不再各自手写 Path 拼接 + sys.path 插入。

依赖关系（docs/adr/ADR-0001-decouple-analysis-engine.md）：
    引擎 → shared（数据底座）单向；引擎不 import app.*。
    引擎需要的业务能力（API Key 解密 / 风格抽取 / 模型配置）由本模块在
    挂载时经 shared.bridge 注册注入。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_ENGINE_ROOT = Path(__file__).resolve().parent.parent.parent / "analysis_engine"


def ensure_analysis_engine_importable() -> Path:
    """确保 `import src.*` 可用并注入业务能力。幂等，进程内全局生效。

    双路径策略（温和版打包化改造，零破坏现有 import）：
      - 优先检测 `src` 是否已被解析为可导入包（开发者执行过
        `pip install -e ./analysis_engine` 后，setuptools 已通过 .pth/查找器
        把 analysis_engine/ 暴露到 sys.path）。若 find_spec("src") 命中，
        说明路径已就位，**直接跳过 sys.path 注入**。
      - 仅在 `src` 无法解析时，才走"未安装包时的开发兜底"：把
        analysis_engine/ 目录插入 sys.path，保持旧行为兼容。
    """
    if importlib.util.find_spec("src") is None:
        # 未安装为可导入包时的开发兜底：把引擎目录显式加入 sys.path。
        if str(_ENGINE_ROOT) not in sys.path:
            sys.path.insert(0, str(_ENGINE_ROOT))

    # 业务能力注入（依赖 app.services，故不能放到模块顶层——import 本模块
    # 的测试环境可能尚未初始化 Fernet SECRET_KEY；放函数内，挂载时执行）
    from shared import bridge
    from app.services.llm_endpoint_service import decode_api_key
    from app.services.style_service import extract_style_constraint
    from app.services.text_model import build_text_config

    if not getattr(bridge, "_REGISTERED", False):
        bridge.register_business_capabilities(
            decode_api_key=decode_api_key,
            extract_style_constraint=extract_style_constraint,
            build_text_config=build_text_config,
        )
    return _ENGINE_ROOT
