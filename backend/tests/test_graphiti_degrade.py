"""graphiti_compat 自动降级测试：json_schema 不被支持时降级 json_object。"""
from __future__ import annotations

import pytest

from app.services.graphiti_compat import (
    ChatCompletionsClient,
    _looks_like_json_schema_unsupported,
)


class _FakeModel:
    """最小 Pydantic 模型替代（response_model 用）。"""

    @classmethod
    def model_json_schema(cls):
        return {
            "type": "object",
            "properties": {"entities": {"type": "array", "items": {"type": "object"}}},
            "required": ["entities"],
        }


def test_looks_like_json_schema_unsupported():
    """识别「模型不支持 json_schema」的错误信息。"""
    assert _looks_like_json_schema_unsupported(
        Exception("InvalidParameter: response_format.type json_schema is not supported by this model")
    )
    assert _looks_like_json_schema_unsupported(
        Exception("The parameter `response_format.type` specified in the request are not valid: `json_schema`")
    )
    # 无关错误不误判
    assert not _looks_like_json_schema_unsupported(Exception("timeout"))
    assert not _looks_like_json_schema_unsupported(Exception("rate limit exceeded"))


@pytest.mark.asyncio
async def test_json_schema_failure_degrades_to_json_object(monkeypatch):
    """json_schema 请求失败（模型不支持）→ 自动降级 json_object 并成功返回。"""
    from graphiti_core.llm_client.config import LLMConfig

    client = ChatCompletionsClient(
        extraction_mode="json_schema",
        config=LLMConfig(api_key="test-key", model="glm-5.2", base_url="https://example.com/v1"),
    )
    calls = {"n": 0}
    last_payload = {}

    class _FakeResp:
        choices = []

    async def _fake_chat(**kwargs):
        calls["n"] += 1
        last_payload.update(kwargs)
        if calls["n"] == 1:
            raise Exception(
                "InvalidParameter: json_schema is not supported by this model"
            )
        # 第二次（json_object）成功：返回空 choices，不抛错即可
        return _FakeResp()

    monkeypatch.setattr(client, "_chat_completion_with_retry", _fake_chat)

    result = await client._create_structured_completion(
        model="glm-5.2",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.1,
        max_tokens=500,
        response_model=_FakeModel,
    )
    assert calls["n"] == 2, "第一次失败后应降级重试一次"
    assert last_payload.get("response_format", {}).get("type") == "json_object"
    assert last_payload.get("extra_body") == {"thinking": {"type": "disabled"}}
    # 降级后客户端模式同步更新，后续请求直接走 json_object
    assert client.extraction_mode == "json_object"
    assert client.max_tokens == 4096
    assert result is not None


def test_normalize_keeps_edges_field_name():
    """回归测试：Graphiti 的 ExtractedEdges 期望顶层字段名是 edges。

    曾误将 edges 改名成 extracted_edges → Graphiti 解析时 edges 缺失
    （必填）→ 关系全部丢失（实体正常、关系恒为 0）。
    """
    from app.services.graphiti_compat import _normalize_extracted_json

    parsed = {
        "edges": [
            {
                "source_entity_name": "张三",
                "target_entity_name": "李四",
                "relation_type": "RELATES_TO",
                "fact": "张三与李四是师徒",
            }
        ]
    }
    out = _normalize_extracted_json(parsed, {"type": "object", "properties": {}})
    assert "edges" in out, "edges 字段必须保留原名，Graphiti 才能解析"
    assert "extracted_edges" not in out
    assert out["edges"][0]["source_entity_name"] == "张三"


def test_normalize_unwraps_nested_field_values():
    """json_object 模式：字段值被 LLM 包成同名 dict 时自动解包。"""
    from app.services.graphiti_compat import _normalize_extracted_json

    parsed = {
        "extracted_entities": [
            {"name": "张三", "attributes": {"event_name": {"event_name": "房舍前遇见继父"}}},
        ],
        "edges": [],
    }
    schema = _FakeModel.model_json_schema()
    out = _normalize_extracted_json(parsed, schema)
    attr = out["extracted_entities"][0]["attributes"]
    assert attr["event_name"] == "房舍前遇见继父", f"应解包嵌套 dict，实际: {attr['event_name']!r}"


def test_normalize_removes_echo_field():
    """豆包 json_object 幻觉字段（键=值=数组名）应被删除。"""
    from app.services.graphiti_compat import _normalize_extracted_json

    parsed = {
        "edges": [
            {
                "edges": "edges",
                "source_entity_name": "地主",
                "target_entity_name": "莫斯科",
                "relation_type": "NEVER_VISITED",
                "fact": "地主从不去莫斯科",
            }
        ]
    }
    out = _normalize_extracted_json(parsed, {"type": "object", "properties": {}})
    edges = out.get("edges") or []
    assert len(edges) == 1
    assert "edges" not in edges[0], "幻觉字段应被删除"
    assert edges[0]["source_entity_name"] == "地主"


def test_normalize_numbered_object_to_list():
    """json_object 模式：数组被 LLM 输出成编号对象（{"1": {...}}）→ 转 list。"""
    from app.services.graphiti_compat import _normalize_extracted_json

    parsed = {
        "extracted_entities": {
            "1": {"name": "张三", "attributes": {"personality": "勇敢"}},
            "2": {"name": "李四", "attributes": {"personality": "谨慎"}},
        },
        "edges": [],
    }
    schema = _FakeModel.model_json_schema()
    out = _normalize_extracted_json(parsed, schema)
    entities = out["extracted_entities"]
    assert isinstance(entities, list), f"应为 list，实际 {type(entities)}"
    assert entities[0]["name"] == "张三" and entities[1]["name"] == "李四"


def test_normalize_drops_malformed_edges_but_keeps_valid_edges():
    """单条缺 fact 的关系不能让同一响应中的有效关系全部失效。"""
    from app.services.graphiti_compat import _normalize_extracted_json

    out = _normalize_extracted_json(
        {
            "edges": [
                {"source_entity_name": "张三", "target_entity_name": "李四", "relation_type": "RELATES_TO"},
                {
                    "source_entity_name": "张三",
                    "target_entity_name": "王五",
                    "relation_type": "RELATES_TO",
                    "fact": "张三与王五是同事",
                },
            ]
        },
        {"type": "object", "properties": {}},
    )
    assert len(out["edges"]) == 1
    assert out["edges"][0]["target_entity_name"] == "王五"
