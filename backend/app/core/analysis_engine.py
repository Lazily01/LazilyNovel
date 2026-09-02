"""analysis_engine（src.*）导入路径的唯一入口。

分析引擎与主应用同进程运行，引擎代码在 backend/analysis_engine/src，
以 `import src.*` 形式使用（与引擎侧 src.db.main_app_bridge 反向 import app.*
对称）。所有调用点统一走 ensure_analysis_engine_importable()，不再各自
手写 Path 拼接 + sys.path 插入。
"""
from __future__ import annotations

import sys
from pathlib import Path

_ENGINE_ROOT = Path(__file__).resolve().parent.parent.parent / "analysis_engine"


def ensure_analysis_engine_importable() -> Path:
    """确保 `import src.*` 可用，返回引擎根目录。幂等，进程内全局生效。"""
    if str(_ENGINE_ROOT) not in sys.path:
        sys.path.insert(0, str(_ENGINE_ROOT))
    return _ENGINE_ROOT
