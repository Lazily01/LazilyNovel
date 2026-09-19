"""质量门接线守卫：参数漂移这类 bug 用 AST 钉住（2026-09-19）。

背景（对抗性审查实测）：`_run_quality_gate` 里的
`build_quality_rubric(chapter_title, body, "", target)` 漏传了必填的 `cfg`，
于是**必然抛 TypeError → 被 except 吞成 warning** —— LLM 五维质量门从未真正运行过，
而单测全绿（因为没人测这条调用）。

这类「签名改了、调用没跟上」的 bug 靠人工 review 容易漏，所以直接对 AST 断言参数个数。
"""
from __future__ import annotations

import ast
import inspect
import pathlib

import app.services.chapter_writer as chapter_writer
from app.services.chapter_quality import build_quality_rubric

_SRC = pathlib.Path(chapter_writer.__file__).read_text(encoding="utf-8")


def _calls_to(name: str) -> list[ast.Call]:
    tree = ast.parse(_SRC)
    out: list[ast.Call] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            fname = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
            if fname == name:
                out.append(node)
    return out


def test_build_quality_rubric_calls_pass_all_required_args() -> None:
    required = [
        p
        for p in inspect.signature(build_quality_rubric).parameters.values()
        if p.default is inspect.Parameter.empty
        and p.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    calls = _calls_to("build_quality_rubric")
    assert calls, "没有找到 build_quality_rubric 的调用点（改名了？）"
    for call in calls:
        supplied = len(call.args) + len([k for k in call.keywords if k.arg])
        assert supplied >= len(required), (
            f"{__file__}:{call.lineno} 只传了 {supplied} 个参数，"
            f"签名需要 {len(required)} 个必填 → 运行到这里必抛 TypeError 被吞"
        )


def test_quality_gate_default_is_on_but_writing_path_disables_it_deliberately() -> None:
    """把「默认开、写作路径显式关」这个有意决定固化，避免以后被误当 bug 改。

    写作路径关掉它的理由（modes.py:70 的注释）：本层已自带 best-of-2 机械修订闭环，
    再开 writer 内质量门会双重修订、多烧 token。
    """
    sig = inspect.signature(chapter_writer.stream_chapter_body)
    assert sig.parameters["run_quality_gate"].default is True

    modes_src = pathlib.Path(
        pathlib.Path(chapter_writer.__file__).parent
        / "conversation_tools/writing/modes.py"
    ).read_text(encoding="utf-8")
    assert "run_quality_gate=False" in modes_src
