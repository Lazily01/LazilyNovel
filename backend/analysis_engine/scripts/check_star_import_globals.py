"""检测 `from ._context import *` 包的「漏搬 import」缺陷。

背景：`world_structure_agent` / `spatial_completion_agent` 都是从单文件拆成
「mixin + _context.py」的包，每个 mixin 写 `from ._context import *` 假设
_context 提供了全部公共依赖。拆分时漏搬的 import 不会在 import 期报错，只在
**运行到那一行**时抛 NameError（生产日志已实证两例）。

为什么不能靠现有工具：
- ruff 的 F821 **抓不到**：`import *` 让 ruff 假设该名字可能来自 star import，
  于是放弃判定（已实测：最小复现里明显未定义的名字，ruff 仍报 All checks passed）。
- mypy 在这种布局下也不可靠：没能解析相对 star import，把 _context 提供的名字
  一并报成未定义（连 `logging`、`Counter` 都报）。

做法：AST 而非 symtable —— 收集模块内**任意深度**绑定的名字（赋值 / 循环目标 /
推导式目标 / with-as / except-as / 参数 / def / class / import），再从
Load 上下文的 Name 里减掉。剩下的必须在 _context（或兄弟模块）里存在。
"""
from __future__ import annotations

import ast
import builtins
import pathlib
import sys

BUILTINS = set(dir(builtins)) | {
    "__name__", "__file__", "__doc__", "__package__", "__builtins__", "__all__",
}


def collect_bound(tree: ast.AST) -> set[str]:
    """模块内任意深度绑定的名字。"""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            out.add(node.id)
        elif isinstance(node, ast.arg):
            out.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                out.add((a.asname or a.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name != "*":
                    out.add(a.asname or a.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            out.add(node.name)
        elif isinstance(node, ast.Global) or isinstance(node, ast.Nonlocal):
            out.update(node.names)

    # match 语句的绑定（MatchAs / MatchStar）只在 3.10+ 存在
    match_as = getattr(ast, "MatchAs", None)
    match_star = getattr(ast, "MatchStar", None)
    if match_as or match_star:
        for node in ast.walk(tree):
            if match_as and isinstance(node, match_as) and node.name:
                out.add(node.name)
            if match_star and isinstance(node, match_star) and node.name:
                out.add(node.name)
    return out


def collect_loaded(tree: ast.AST) -> set[str]:
    """所有 Load（被引用）的名字。"""
    return {
        n.id for n in ast.walk(tree)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
    }


def parse(path: pathlib.Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def check_package(pkg: pathlib.Path) -> list[tuple[str, str]]:
    ctx = pkg / "_context.py"
    if not ctx.exists():
        return []

    provided = collect_bound(parse(ctx))
    # `__init__.py` 与兄弟 mixin 也可能提供公共名字（不递归，避免误判）
    siblings = [
        p for p in sorted(pkg.glob("*.py"))
        if p.name not in ("__init__.py",)
    ]
    for sib in siblings:
        provided |= collect_bound(parse(sib))

    problems: list[tuple[str, str]] = []
    for sib in siblings:
        tree = parse(sib)
        missing = collect_loaded(tree) - BUILTINS - provided
        for name in sorted(missing):
            problems.append((sib.name, name))
    return problems


def main() -> int:
    roots = [pathlib.Path(a) for a in sys.argv[1:]]
    if not roots:
        print("用法: check_star_import_globals.py <dir_or_package> [...]")
        return 2

    total = 0
    for root in roots:
        if (root / "_context.py").exists():
            pkgs = [root]
        else:
            pkgs = sorted(
                p for p in root.iterdir() if p.is_dir() and (p / "_context.py").exists()
            )
        for pkg in pkgs:
            problems = check_package(pkg)
            if not problems:
                print(f"✓ {pkg.as_posix()}：无漏搬的 import")
                continue
            total += len(problems)
            print(f"✗ {pkg.as_posix()}：{len(problems)} 个名字在 _context 里找不到")
            for fname, name in problems:
                print(f"    {fname}  →  {name}")
    print(f"\n合计疑似问题：{total}")
    return 1 if total else 0


if __name__ == "__main__":
    raise SystemExit(main())
