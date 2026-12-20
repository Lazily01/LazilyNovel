"""应用配置 —— 物理实现已下沉 shared/config（见 docs/adr/ADR-0001）。

分析引擎需要同一份 settings 但不得 import app.*，因此配置类物理位于
shared/config.py。本模块用 sys.modules 别名与其指向**同一模块对象**：
任何 `import app.core.config` 拿到的就是 shared.config 本体，
对 settings 单例的修改（测试环境替换 database_url 等）全局一致。
"""
import sys

from shared import config as _shared_config

sys.modules[__name__] = _shared_config
