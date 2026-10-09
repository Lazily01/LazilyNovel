"""Compatibility export for the shared setting-time expression check."""
from shared.memory_time import is_time_expression

# 本模块存在的意义就是转出这个名字：writing_context 与测试都从这里导入。
# 没有 __all__ 时 ruff F401 会把它判成「未使用的 import」。
__all__ = ["is_time_expression"]
