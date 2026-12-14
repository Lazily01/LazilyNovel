"""架构边界门禁的回归测试：跑脚本本体，确保新增违规会让 CI 失败。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
_SCRIPT = _BACKEND / "scripts" / "check_architecture.py"


def test_architecture_boundaries_clean():
    result = subprocess.run(
        [sys.executable, str(_SCRIPT)],
        cwd=str(_BACKEND),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "架构边界检查通过" in result.stdout
