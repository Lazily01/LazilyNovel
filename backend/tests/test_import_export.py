"""
导入导出纯函数测试。

测试：
- _html_to_text: HTML → 纯文本转换
- _safe_zip_name: zip 路径安全校验
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

_BACKEND_DIR = Path(__file__).resolve().parent.parent

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.routers.import_export import _html_to_text, _safe_zip_name
from app.exceptions import BadRequest


class TestHtmlToText:
    def test_paragraphs(self):
        assert _html_to_text("<p>hello</p><p>world</p>") == "hello\nworld"

    def test_br_tags(self):
        out = _html_to_text("line 1<br/>line 2<br>line 3")
        assert out == "line 1\nline 2\nline 3"

    def test_block_elements(self):
        out = _html_to_text("<div>a</div><h1>b</h1><li>c</li>")
        assert "a\nb\nc" in out

    def test_strips_inline_tags(self):
        assert _html_to_text("<strong>bold</strong> and <em>italic</em>") == "bold and italic"

    def test_html_entities(self):
        out = _html_to_text("<p>he said &amp; waved &lt;bye&gt;</p>")
        assert "he said & waved <bye>" in out

    def test_collapses_excess_newlines(self):
        out = _html_to_text("<p>a</p><p></p><p></p><p>b</p>")
        # 不应该有连续 3+ 个空行
        assert "\n\n\n\n" not in out

    def test_empty(self):
        assert _html_to_text("") == ""


class TestSafeZipName:
    def test_normal_path(self):
        assert _safe_zip_name("assets/cover.png") == "assets/cover.png"

    def test_strips_leading_slash(self):
        assert _safe_zip_name("/assets/cover.png") == "assets/cover.png"

    def test_rejects_parent_traversal(self):
        with pytest.raises(BadRequest, match="Invalid export asset path"):
            _safe_zip_name("../etc/passwd")

    def test_rejects_mid_path_traversal(self):
        with pytest.raises(BadRequest, match="Invalid export asset path"):
            _safe_zip_name("assets/../../../etc/passwd")

    def test_rejects_dotdot_as_path(self):
        with pytest.raises(BadRequest, match="Invalid export asset path"):
            _safe_zip_name("..")

    def test_backslash_normalized(self):
        assert _safe_zip_name("assets\\cover.png") == "assets/cover.png"