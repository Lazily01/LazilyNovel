"""
plots 字段 JSONB 化后的契约测试。

背景（2026-09 真实链路跑出来的两个 bug，这里锁死）：
1. serialize_story 曾误用 parse_str_list（只保留 str 项），把结构化大纲树
   [{id,text,order,parentId}] 整体过滤成空数组 → 故事详情接口永远返回空大纲。
2. plots 历史上被复用为「情节标签」字符串数组（手工建书对话框写入）。
   下游（蓝图生成 _collect_outline_text / 写章上下文 _leaf_texts）会遍历节点
   调 n.get(...)，遇到 str 直接 AttributeError 崩溃。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.services.outline_service import parse_outline  # noqa: E402


class TestParseOutlineNodeContract:
    """parse_outline 只吐节点对象，绝不吐裸字符串。"""

    def test_keeps_structured_tree(self):
        tree = [
            {"id": "n_v1", "text": "第一卷", "order": 0, "parentId": None},
            {"id": "n_c1", "text": "第1章 开场", "order": 0, "parentId": "n_v1"},
        ]
        assert parse_outline(tree) == tree

    def test_drops_legacy_string_tags(self):
        """遗留「情节标签」数组不是大纲节点，必须丢弃而不是原样透传。"""
        assert parse_outline(["复仇", "逆袭"]) == []

    def test_drops_string_items_mixed_with_nodes(self):
        mixed = [
            {"id": "n1", "text": "卷一", "order": 0, "parentId": None},
            "复仇",
            123,
            None,
        ]
        assert parse_outline(mixed) == [
            {"id": "n1", "text": "卷一", "order": 0, "parentId": None}
        ]

    def test_legacy_json_string_still_works(self):
        raw = '[{"id": "n1", "text": "卷一", "order": 0, "parentId": null}]'
        assert parse_outline(raw) == [
            {"id": "n1", "text": "卷一", "order": 0, "parentId": None}
        ]

    def test_legacy_json_string_of_tags_filtered(self):
        assert parse_outline('["复仇", "逆袭"]') == []

    def test_empty_and_invalid(self):
        assert parse_outline(None) == []
        assert parse_outline([]) == []
        assert parse_outline("") == []
        assert parse_outline("not-json") == []
        assert parse_outline(12345) == []  # type: ignore[arg-type]

    def test_downstream_consumer_safe(self):
        """下游 n.get(...) 遍历不得崩（回归：_collect_outline_text）。"""
        for raw in (
            ["复仇", "逆袭"],
            [{"id": "n1", "text": "卷一", "parentId": None}],
            None,
        ):
            nodes = parse_outline(raw)
            for n in nodes:
                assert n.get("parentId") is None or isinstance(n.get("parentId"), str)
                assert isinstance(n.get("text", ""), str)
