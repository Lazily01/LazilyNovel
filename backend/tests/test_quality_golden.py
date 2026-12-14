"""黄金样本离线基准回归：baseline 必须与当前指标一致，防止文本口径/规则无意漂移。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
_SCRIPT = _BACKEND / "scripts" / "quality_golden.py"


def test_quality_golden_matches_baseline():
    result = subprocess.run(
        [sys.executable, str(_SCRIPT), "--check"],
        cwd=str(_BACKEND),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "黄金样本无漂移" in result.stdout
