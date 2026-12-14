#!/usr/bin/env python3
"""架构边界门禁：把分层约定变成可执行的检查（不依赖第三方库）。

检查项：
1. shared/ 不得反向 import app.* / src.*（共享层必须保持无业务依赖）。
2. analysis_engine/src/ 不得 import app.*（ADR-0001）；仅保留 3 个有说明的历史桥接点。
3. app/routers/ 不得直接 import 引擎 src.*；仅保留迁移中的历史路由，新路由必须走服务层。
4. HTML 去标签唯一实现是 shared/plain_text.py；app 与引擎里禁止再写 re.sub 版实现。

新增违规会直接让 CI 失败；修复完的 allowlist 条目也请一并删除。
"""
from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]

# ADR-0001 残留桥接：只允许这三个已知文件，禁止扩散。
ENGINE_APP_ALLOWLIST = {
    "analysis_engine/src/db/main_app_bridge.py",   # 引擎读取主应用 Story/Chapter/Blueprint 的既有桥
    "analysis_engine/src/db/chapter_fact_store.py",  # 锁主应用 story_bible 行，防事实与正文版本错位
    "analysis_engine/src/infra/llm_client.py",     # 可选接入主应用用量账本（ImportError 时独立运行）
}

# 迁移中的历史路由直连引擎；新路由必须经服务层封装，不得再加。
ROUTER_ENGINE_ALLOWLIST = {
    "app/routers/analysis.py",
    "app/routers/graph.py",
    "app/routers/llm_endpoints.py",
    "app/routers/memory_corrections.py",
    "app/routers/system.py",
}

_HTML_STRIP_NAMES = {"_strip_html", "_html_to_text", "strip_html_tags"}


@dataclass(frozen=True)
class Violation:
    rule: str
    file: str
    line: int
    detail: str

    def __str__(self) -> str:
        return f"[{self.rule}] {self.file}:{self.line} {self.detail}"


def _iter_py(root: Path):
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts or "node_modules" in path.parts:
            continue
        yield path


def _parse(path: Path) -> ast.AST | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError):
        return None


def _imported_modules(tree: ast.AST) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                out.append((node.lineno, alias.name))
    return out


def _calls_re_sub(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for child in ast.walk(node):
        if (
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and child.func.attr == "sub"
            and isinstance(child.func.value, ast.Name)
            and child.func.value.id == "re"
        ):
            return True
    return False


def collect(backend_dir: Path | None = None) -> list[Violation]:
    root = backend_dir or BACKEND_DIR
    violations: list[Violation] = []

    shared_dir = root / "shared"
    for path in _iter_py(shared_dir):
        tree = _parse(path)
        if tree is None:
            continue
        rel = path.relative_to(root).as_posix()
        for lineno, module in _imported_modules(tree):
            if module == "app" or module.startswith("app.") or module == "src" or module.startswith("src."):
                violations.append(Violation("shared-boundary", rel, lineno, f"shared 不应 import {module}"))

    for path in _iter_py(root / "analysis_engine" / "src"):
        tree = _parse(path)
        if tree is None:
            continue
        rel = path.relative_to(root).as_posix()
        for lineno, module in _imported_modules(tree):
            if (module == "app" or module.startswith("app.")) and rel not in ENGINE_APP_ALLOWLIST:
                violations.append(
                    Violation("engine-reverse-import", rel, lineno, f"引擎不应 import {module}（见 ADR-0001）")
                )

    for path in _iter_py(root / "app" / "routers"):
        tree = _parse(path)
        if tree is None:
            continue
        rel = path.relative_to(root).as_posix()
        for lineno, module in _imported_modules(tree):
            is_engine = (
                module.startswith("src.")
                or module.startswith("analysis_engine")
                or module == "src"
            )
            if is_engine and rel not in ROUTER_ENGINE_ALLOWLIST:
                violations.append(
                    Violation("router-engine-import", rel, lineno, f"路由不应直接 import 引擎模块 {module}")
                )

    for base in (root / "app", root / "analysis_engine" / "src"):
        for path in _iter_py(base):
            tree = _parse(path)
            if tree is None:
                continue
            rel = path.relative_to(root).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _HTML_STRIP_NAMES:
                    if _calls_re_sub(node):
                        violations.append(
                            Violation(
                                "single-text-source",
                                rel,
                                node.lineno,
                                f"{node.name} 又写了一份 HTML 去标签实现；请统一走 shared.plain_text.html_to_plain",
                            )
                        )
    return violations


def main() -> int:
    violations = collect()
    if violations:
        print("架构边界检查失败：")
        for violation in violations:
            print(f"  {violation}")
        return 1
    print("架构边界检查通过：shared / analysis_engine / routers / 文本口径无新增违规。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
