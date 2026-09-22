"""静态守卫：后端代码里不得出现「用了但没定义的名字」（ruff F821）。

为什么值得一条测试（2026-09-23 我自己踩的）：
改写 `modes.py` 的修订循环时，我把 `_REVISE_MAX_ROUNDS = 2` 的定义连同旧代码
一起删掉了，却仍在循环条件里用它 —— 结果是**写章直接失败**（两次调用都抛
`name '_REVISE_MAX_ROUNDS' is not defined`），而当时 458 条测试全绿：没有任何
测试真正跑到那条分支上。这类「重写一段、漏掉一个常量」的自我回归，本会话已经
出现第二次（上一次是 `make_condition_testbook.py` 的 `ch_num` UnboundLocalError）。

F821 能在不跑代码的前提下把它挡住，成本 <1 秒。已反向验证：把常量定义删掉后
这条测试变红（见提交说明）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_TARGETS = ("app", "shared")


def test_no_undefined_names():
    """app/ 与 shared/ 下不得有未定义名（F821）。"""
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", *_TARGETS, "--select", "F821",
         "--output-format", "concise"],
        cwd=_BACKEND_DIR,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        "存在未定义名（这类问题会让工具执行期才炸，测试往往覆盖不到）：\n"
        + (proc.stdout or proc.stderr).strip()
    )
