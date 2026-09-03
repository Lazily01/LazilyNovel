"""数据底座 —— 物理实现已下沉 shared/database（见 docs/adr/ADR-0001）。

分析引擎需要同一份 engine / SessionLocal / Base 但不得 import app.*，
因此本模块用 sys.modules 别名与 shared.database 指向**同一模块对象**：
`import app.core.database` 拿到的就是 shared.database 本体，
测试对 database.engine / database.SessionLocal 的替换全局生效。
"""
import sys

from shared import database as _shared_database

sys.modules[__name__] = _shared_database
