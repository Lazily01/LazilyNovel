"""静态守卫：测试里不得 import 已经不存在的模块或名字。

为什么值得一条测试（2026-09-22 审计发现）：`tests/test_pg_stores_aux.py` 里
`from src.db import world_structure_override_store` 在层级覆写链归档（2026-09-20）
后没跟着清掉——那个 store 连同 `world_structure_store.load_with_overrides` 已被删除，
但测试还在引用。因为该文件的用例全部带 `@pytest.mark.integration`，本地不设
`TEST_POSTGRES_URL` 就整文件跳过、普通 pytest 收集不到，于是"本地全绿"给了假安全感，
而**后端 PG 集成 CI 从 9-20 起一直是红的**（9 个用例报错）。

与 `test_static_undefined_names.py` 互补：那条挡的是"用了没定义的名字"（ruff F821），
这条挡的是"import 了不存在的模块/属性"。两者都在不跑业务代码的前提下 0 秒出结果。

成本：只 import 被测试引用的 app/shared/src 模块，实测 <2 秒。
已反向验证：把那条过期 import 加回去，本测试变红（见提交说明）。
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_PREFIXES = ("app", "shared", "src")


def _iter_imports():
    """产出 (文件, 行号, 模块名, 引入的名字) —— 只挑项目内模块。"""
    for path in sorted(_TESTS_DIR.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if node.level:  # 相对 import（测试内互相引用）不检查
                    continue
                root = module.split(".")[0]
                if root not in _PREFIXES:
                    continue
                for alias in node.names:
                    yield path, node.lineno, module, alias.name
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in _PREFIXES:
                        yield path, node.lineno, alias.name, None


def _bad_imports() -> list[str]:
    problems: list[str] = []
    for path, lineno, module, name in _iter_imports():
        rel = path.name
        try:
            mod = importlib.import_module(module)
        except Exception as exc:  # noqa: BLE001 —— 模块本身不存在/导入即炸
            problems.append(f"{rel}:{lineno} 无法导入模块 {module!r}：{type(exc).__name__}: {exc}")
            continue
        if name is None or name == "*":
            continue
        if hasattr(mod, name):
            continue
        # `from X import y` 里 y 可以是 X 的子模块而未被 __init__ 再导出。
        try:
            importlib.import_module(f"{module}.{name}")
            continue
        except Exception:  # noqa: BLE001
            problems.append(
                f"{rel}:{lineno} `from {module} import {name}` —— {module} 里没有 {name!r}"
                "（模块/属性已被删除或改名？）"
            )
    return problems


def test_no_stale_imports_in_tests():
    """tests/ 下不得 import 项目内已不存在、或已被归档删除的模块/名字。"""
    problems = _bad_imports()
    assert not problems, (
        "测试引用了不存在的模块/名字（若相关功能已归档，请一并删掉测试）：\n  "
        + "\n  ".join(problems)
    )
