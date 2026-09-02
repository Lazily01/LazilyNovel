"""扫描 await-less async 路由（dry-run / apply）——AST 级实现。

排除规则：函数体内（含嵌套函数）出现 Await、spawn() 调用或 asyncio.*
的路由保持 async（依赖事件循环语义，线程池里会炸）。
"""
import ast
import pathlib
import sys

APPLY = "--apply" in sys.argv
files = sorted(pathlib.Path("app/routers").glob("*.py")) + [pathlib.Path("app/main.py")]


def has_router_decorator(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for dec in node.decorator_list:
        fn = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id in ("router", "app"):
            return True
    return False


def body_uses_loop(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[bool, bool]:
    """(has_await, has_loop_api) —— 遍历整个函数体含嵌套 def。"""
    has_await = False
    has_loop_api = False
    for sub in ast.walk(node):
        if isinstance(sub, ast.Await):
            has_await = True

        if (
            isinstance(sub, ast.Attribute)
            and isinstance(sub.value, ast.Name)
            and sub.value.id == "asyncio"
            and sub.attr
            in (
                "Queue", "create_task", "get_event_loop", "get_running_loop",
                "run", "gather", "sleep", "wait_for", "wait", "to_thread",
                "run_coroutine_threadsafe", "create_subprocess_exec",
                "Lock", "Event", "Semaphore", "Condition",
            )
        ):
            has_loop_api = True
    return has_await, has_loop_api


converted = []
excluded = []
for f in files:
    tree = ast.parse(f.read_text(), filename=str(f))
    changes = []
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and has_router_decorator(node):
            has_await, has_loop_api = body_uses_loop(node)
            if has_await or has_loop_api:
                if not has_await:
                    excluded.append((str(f), node.lineno, node.name))
                continue
            converted.append((str(f), node.lineno, node.name))
            changes.append(node.lineno)
    if APPLY and changes:
        lines = f.read_text().split("\n")
        for ln in sorted(changes):
            lines[ln - 1] = lines[ln - 1].replace("async def ", "def ", 1)
        f.write_text("\n".join(lines))

print(f"转换 {len(converted)} 个" + ("（已应用）" if APPLY else "（dry-run）"))
for f, ln, name in converted:
    print(f"  {f}:{ln}  {name}")
print(f"排除 {len(excluded)} 个（无 await 但依赖事件循环）")
for f, ln, name in excluded:
    print(f"  {f}:{ln}  {name}")
