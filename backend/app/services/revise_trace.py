"""修订轨迹账本（B3）：每次自主修订的触发原因与结果，append-only JSONL。

消费方是离线诊断（「金手指循环」的失败类分析），不进 UI —— 前端
AnalysisType 是闭合联合类型，新增结果类型有渲染风险；JSONL 零迁移、
零 UI 影响，等它证明值得有界面再升级成表（var/ 是既有的运行时数据目录）。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from app.core.logging import get_logger

logger = get_logger("services.revise_trace")

_TRACE = Path(__file__).resolve().parents[2] / "var" / "revise_trace.jsonl"


def append_revise_trace(**event) -> None:
    """追加一条修订轨迹；失败只记日志，绝不影响写作主链路。"""
    try:
        event["ts"] = round(time.time(), 3)
        _TRACE.parent.mkdir(parents=True, exist_ok=True)
        with _TRACE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception as exc:
        logger.warning("修订轨迹写入失败: %s", exc)
