"""
拆书核心测试 —— 验证 _normalize_novel_text（routers/stories.py 的关键算法）。

这是 22 个 router 里最厚的一个的"拆书"算法核心。代码注释列出 4 条规则，
这里 1:1 转成可执行测试，让重构时不会偷偷改坏行为。

注：直接 `from app.routers.stories import` 会触发 app.routers.__init__ 加载所有 router，
进而拉起 PIL/httpx 等"运行时才需要"的依赖。本测试用 importlib 直接加载源文件，
绕过 routers package。后续把 _normalize_novel_text 拆到 services/ 后这段 hack 可以去掉。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_BACKEND_DIR = Path(__file__).resolve().parent.parent


def _load_normalize() -> "callable":
    """直接 load app/routers/stories.py，但要先把它的依赖（app.* 模块）打通。"""
    # 让 app.* 能 import（test 跑在 backend/ 目录下，已经满足）
    if str(_BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(_BACKEND_DIR))

    # 仅当真实包不可用时打 stub。先尝试 import；失败才注入空 stub。
    for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
        if stub_name in sys.modules:
            continue
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = type(sys)("stub")  # type: ignore[arg-type]

    spec = importlib.util.spec_from_file_location(
        "stories_under_test", _BACKEND_DIR / "app" / "routers" / "stories.py"
    )
    if spec is None or spec.loader is None:
        pytest.skip("Cannot load stories.py")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (ImportError, AttributeError) as exc:
        pytest.skip(f"stories.py import chain still missing dep: {exc}")
    return getattr(module, "_normalize_novel_text")


_normalize_novel_text = None  # type: ignore[assignment]


def setup_module(_module):
    global _normalize_novel_text
    _normalize_novel_text = _load_normalize()


class TestNormalizeNovelText:
    def test_consecutive_lines_merged_into_paragraph(self):
        """格式 A：一行一句 → 连续非空行合并为段落。"""
        text = "一行一句\n继续这一段\n还在这一段\n\n下一段开始\n"
        out = _normalize_novel_text(text)
        # 至少应该有"上下两段"的明确分隔
        assert "下一段开始" in out
        # 同一段内不应保留每行的换行符
        assert "一行一句\n继续这一段" not in out

    def test_multiple_blank_lines_collapsed(self):
        text = "段一\n\n\n\n段二\n"
        out = _normalize_novel_text(text)
        # 不应连续出现 3 个以上的换行
        assert "\n\n\n\n" not in out

    def test_strips_inline_whitespace(self):
        """每行首尾多余空白应被去掉。"""
        text = "   hello   \n   world   \n"
        out = _normalize_novel_text(text)
        # hello 和 world 因为是连续行被合并；不应残留行首/行尾空白
        assert "  hello" not in out
        assert "world  " not in out

    def test_does_not_lose_content(self):
        """所有非空行的关键词都应在输出里出现。"""
        keywords = ["开篇引子", "第一章", "他说", "她答", "终章"]
        text = "\n\n".join(keywords)
        out = _normalize_novel_text(text)
        for kw in keywords:
            assert kw in out, f"keyword {kw!r} lost during normalization"

    def test_empty_input_returns_empty(self):
        assert _normalize_novel_text("") == ""

    def test_only_blank_lines_returns_empty(self):
        out = _normalize_novel_text("\n\n\n\n")
        assert out.strip() == ""
