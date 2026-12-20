#!/usr/bin/env python
"""事件循环阻塞审计：找出「跑在 async 路由体里的同步 IO / 重 CPU 工作」。

规则（见 docs/reports/EVENT_LOOP_AUDIT_2026-09-23.md）：
- 目标只有 `async def` 路由——同步 `def` 路由由 FastAPI 丢线程池，天然安全；
- 函数体里已经出现 `to_thread` / `run_in_threadpool` 的，视为已治理；
- 命中两类：① 关键字（同步网络 / 本地文件与归档 / PIL / 压缩）；② AST 属性读
  「随内容增长」的 ORM 字段（`*.novel_content`、`*.messages` 等）。

它不是「有命中就失败」的门禁：LLM / httpx 的 await 调用不会命中，
有界的正则与字符串处理也不会命中。它用来**周期性复查**，挡住
「新写的 async 路由里又直接读整章正文」这类回归。

用法：
    python scripts/check_event_loop_blocking.py            # 默认扫 app/routers
    python scripts/check_event_loop_blocking.py app/       # 指定目录，命中即退出码 1
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

# ① 关键字 → 说明。刻意收窄：命中即「需要人看一眼」，不是一律要改。
PATTERNS: dict[str, tuple[str, ...]] = {
    "同步网络调用": ("requests.", "httpx.Client(", "urlopen("),
    "本地文件/归档读写": ("read_text(", "read_bytes(", "zipfile.ZipFile", "tarfile."),
    "图像处理": ("Image.open", "Image.new", ".thumbnail("),
}

# ② 随内容增长的 ORM 字段：读它们 = 把正文/长对话拉过事件循环。
#    只算「读」（Load），赋值目标不算——写正文由保存路由处理，不在这一层判定。
CONTENT_ATTRS: dict[str, str] = {
    "novel_content": "整章正文",
    "messages": "章节对话历史（可能几十轮）",
    "plot_blocks": "章节内容块",
}


def _is_assignment_target(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """`x.attr = v` / `del x.attr` 里的 Attribute 不算读。"""
    parent = parents.get(node)
    if isinstance(parent, ast.Assign | ast.AnnAssign | ast.AugAssign):
        return getattr(parent, "target", None) is node or node in getattr(parent, "targets", [])
    return isinstance(getattr(node, "ctx", None), ast.Store | ast.Del)


def _content_attr_reads(node: ast.AsyncFunctionDef) -> list[str]:
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(node):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    hits: list[str] = []
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Attribute) or sub.attr not in CONTENT_ATTRS:
            continue
        if _is_assignment_target(sub, parents):
            continue
        label = f"{CONTENT_ATTRS[sub.attr]}(.{sub.attr})"
        if label not in hits:
            hits.append(label)
    return hits


def scan(path: Path) -> list[tuple[Path, int, str, list[str]]]:
    """返回 [(文件, 行号, 函数名, 命中类别)]。"""
    src = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []

    found: list[tuple[Path, int, str, list[str]]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        body = ast.get_source_segment(src, node) or ""
        if "to_thread" in body or "run_in_threadpool" in body:
            continue  # 已治理
        hits = [label for label, keys in PATTERNS.items() if any(k in body for k in keys)]
        hits += _content_attr_reads(node)
        if hits:
            found.append((path, node.lineno, node.name, hits))
    return found


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv[1:]] or [Path("app/routers")]
    files = [p for root in roots for p in sorted(root.rglob("*.py")) if "__pycache__" not in p.parts]

    hits = [row for f in files for row in scan(f)]
    if not hits:
        print(f"✅ 未发现 async 路由里的同步阻塞工作（扫描 {len(files)} 个文件）")
        return 0

    print(f"⚠️  {len(hits)} 处 async 路由里疑似同步阻塞，逐条确认是否需要 to_thread：")
    for path, lineno, name, labels in hits:
        print(f"  {path}:{lineno} async {name} → {'、'.join(labels)}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
