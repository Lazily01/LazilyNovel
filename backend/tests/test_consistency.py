"""
一致性检查 service 的纯函数测试。

只测试不需要 LLM 调用的部分：
- _strip_html: HTML → 纯文本
- _parse_findings: LLM 输出 → list[dict]
- _format_world_state: state dict → prompt 文本
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest


# 跟 test_split_novel.py 同样的 stub 策略
_BACKEND_DIR = Path(__file__).resolve().parent.parent

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.services import consistency_service  # noqa: E402
from app.services.consistency_service import (  # noqa: E402
    ConsistencyParseError,
    _format_world_state,
    _parse_findings,
    _strip_html,
    check_chapter_consistency,
)
from app.services.text_model import TextModelConfig  # noqa: E402


class TestStripHtml:
    def test_basic_paragraphs(self):
        assert _strip_html("<p>hello</p><p>world</p>") == "hello\nworld"

    def test_br_breaks(self):
        out = _strip_html("line 1<br/>line 2<br>line 3")
        assert out == "line 1\nline 2\nline 3"

    def test_strips_other_tags(self):
        assert _strip_html("<strong>bold</strong> and <em>italic</em>") == "bold and italic"

    def test_html_entities(self):
        assert _strip_html("<p>he said &quot;hi&quot;</p>") == 'he said "hi"'

    def test_empty(self):
        assert _strip_html("") == ""
        assert _strip_html(None) == ""  # type: ignore[arg-type]


class TestParseFindings:
    def test_valid_json_array(self):
        raw = '[{"sentence": "a", "issue": "b", "severity": "high"}]'
        out = _parse_findings(raw)
        assert out == [{"sentence": "a", "issue": "b", "severity": "high"}]

    def test_markdown_fence_stripped(self):
        raw = '```json\n[{"sentence":"x","issue":"y","severity":"low"}]\n```'
        out = _parse_findings(raw)
        assert len(out) == 1
        assert out[0]["sentence"] == "x"

    def test_unknown_severity_normalized(self):
        raw = '[{"sentence":"a","issue":"b","severity":"CRITICAL"}]'
        out = _parse_findings(raw)
        # 非 high/medium/low 都归为 medium
        assert out == [{"sentence": "a", "issue": "b", "severity": "medium"}]

    def test_missing_fields_dropped(self):
        # 没有 sentence 或没有 issue 的项被丢
        raw = '[{"sentence":"","issue":"x","severity":"high"},{"sentence":"a","severity":"high"}]'
        assert _parse_findings(raw) == []

    def test_empty_array(self):
        assert _parse_findings("[]") == []

    def test_garbage_returns_empty(self):
        assert _parse_findings("not json at all") == []
        assert _parse_findings("") == []

    def test_extracts_array_from_prose(self):
        # LLM 偶尔会在 JSON 前后添加文字，要能提取出来
        raw = '前面有点啰嗦：\n[{"sentence":"a","issue":"b","severity":"medium"}]\n好的就这样。'
        assert len(_parse_findings(raw)) == 1


class TestFormatWorldState:
    def test_empty_state(self):
        out = _format_world_state({})
        assert "暂无足够设定信息" in out

    def test_characters_section(self):
        state = {
            "characters": [
                {"name": "林浪", "summary": "一个少年", "attributes": {"role_type": "主角", "personality": "冲动", "motivation": "复仇"}},
            ]
        }
        out = _format_world_state(state)
        assert "# 角色" in out
        assert "林浪" in out
        assert "主角" in out
        assert "一个少年" in out

    def test_foreshadowing_section(self):
        state = {
            "foreshadowing": [
                {"name": "黑剑", "attributes": {"status": "pending", "content": "出处不明的黑剑"}}
            ]
        }
        out = _format_world_state(state)
        assert "# 伏笔" in out
        assert "黑剑" in out
        assert "[pending]" in out

    def test_truncates_long_lists(self):
        # 30 个角色应该只取前 20
        state = {"characters": [{"name": f"角色{i}"} for i in range(30)]}
        out = _format_world_state(state)
        assert "角色19" in out
        assert "角色20" not in out
        assert "角色25" not in out


class TestCheckChapterConsistency:
    @pytest.fixture()
    def config(self):
        return TextModelConfig(
            base_url="https://example.com/v1",
            model="test-model",
            api_key="test-key",
        )

    @pytest.mark.asyncio
    async def test_empty_world_state_returns_without_model_call(self, config, monkeypatch):
        async def should_not_run(*args, **kwargs):
            raise AssertionError("empty memory must not call the model")

        monkeypatch.setattr(consistency_service, "complete_chat", should_not_run)
        result = await check_chapter_consistency("<p>" + "正文" * 30 + "</p>", {}, config)
        assert result == []

    @pytest.mark.asyncio
    async def test_invalid_model_json_is_not_reported_as_no_conflicts(self, config, monkeypatch):
        async def invalid_result(*args, **kwargs):
            return "模型暂时无法判断"

        monkeypatch.setattr(consistency_service, "complete_chat", invalid_result)
        with pytest.raises(ConsistencyParseError):
            await check_chapter_consistency(
                "<p>" + "正文" * 30 + "</p>",
                {"characters": [{"name": "林浪"}]},
                config,
            )

    @pytest.mark.asyncio
    async def test_model_sentence_must_exist_in_chapter(self, config, monkeypatch):
        """幻觉原句被跳过（不丢弃整个结果），返回空 findings。"""
        async def hallucinated_sentence(*args, **kwargs):
            return '[{"sentence":"正文里不存在","issue":"冲突","severity":"high"}]'

        monkeypatch.setattr(consistency_service, "complete_chat", hallucinated_sentence)
        result = await check_chapter_consistency(
            "<p>" + "正文" * 30 + "</p>",
            {"characters": [{"name": "林浪"}]},
            config,
        )
        assert result == []  # 幻觉原句被跳过，返回空列表


def test_dynamic_ontology_model_from_schema():
    """动态本体：JSON schema → Pydantic 模型，pydantic-core schema 可生成。

    回归：__annotations__ 曾写成 (str, Field(...)) 元组，导致
    "Unable to generate pydantic-core schema" 异常，动态本体一直
    降级到通用本体（每次同步日志都有 WARNING）。
    """
    from app.services.novel_graph_service import _pydantic_model_from_schema

    schema = {
        "name": "JianghuFigure",
        "attributes": [
            {"name": "full_name", "description": "角色全名"},
            {"name": "sect", "description": "所属门派"},
        ],
    }
    Model = _pydantic_model_from_schema("JianghuFigure", schema)
    # pydantic-core schema 必须可生成（旧实现在此抛异常）
    props = Model.model_json_schema().get("properties", {})
    assert "full_name" in props and "sect" in props
    m = Model(full_name="张三", sect="华山派")
    assert m.full_name == "张三" and m.sect == "华山派"


def test_enriched_profile_roundtrip():
    """角色档案 to_dict/构造 往返一致（缓存写回用）。"""
    from app.services.character_profile import EnrichedProfile

    p = EnrichedProfile(
        name="张三",
        role_type="主角",
        personality="隐忍内敛",
        motivation="复仇",
        mbti="INTJ",
        arc="从懦弱到坚定",
        dialogue_style="话少，冷峻",
        key_quotes=["血债必须血偿"],
    )
    d = p.to_dict()
    assert d["name"] == "张三" and d["mbti"] == "INTJ"
    assert "key_quotes" in d and d["key_quotes"] == ["血债必须血偿"]
    # 设定面板格式
    panel = p.to_setting_panel()
    assert panel["name"] == "张三" and panel["tag"] == "INTJ"


def test_dynamic_ontology_merges_base_types():
    """动态本体必须与固定本体合并：基础类型（Character/Location/Faction/
    Foreshadowing/Event/Person）+ 基础关系（RELATES_TO/LIVES_IN）不能被
    动态本体替换掉。回归：LLM 自由发挥曾丢弃 LIVES_IN（关系全 RELATES_TO）
    和 Faction/Foreshadowing（势力/伏笔漏提取）。
    """
    from app.services.novel_graph_service import (
        NOVEL_EDGE_TYPES,
        NOVEL_ENTITY_TYPES,
    )

    # 基础类型必须存在（动态本体合并后仍保留）
    assert "Character" in NOVEL_ENTITY_TYPES
    assert "Location" in NOVEL_ENTITY_TYPES
    assert "Faction" in NOVEL_ENTITY_TYPES
    assert "Foreshadowing" in NOVEL_ENTITY_TYPES
    assert "Event" in NOVEL_ENTITY_TYPES
    # 基础关系必须存在
    assert "RELATES_TO" in NOVEL_EDGE_TYPES
    assert "LIVES_IN" in NOVEL_EDGE_TYPES
    assert "PARTICIPATES" in NOVEL_EDGE_TYPES
    assert "BELONGS_TO" in NOVEL_EDGE_TYPES
    assert "OCCURS_AT" in NOVEL_EDGE_TYPES
    assert "FORESHADOWED_BY" in NOVEL_EDGE_TYPES


def test_validate_ontology_preserves_fallbacks_after_truncation():
    """兜底类型（Person/Organization）不应被 [:10] 截断丢弃。

    回归：LLM 生成 9 个类型时，兜底追加到 11 个后被截掉 Organization。
    """
    from app.services.novel_graph_service import _validate_ontology

    # 构造 9 个类型 + 校验后应含 Person/Organization
    ontology = {
        "entity_types": [
            {"name": f"Type{i}", "attributes": [{"name": "a", "description": "d"}]}
            for i in range(9)
        ],
        "edge_types": [],
        "extraction_instructions": "x",
    }
    result = _validate_ontology(ontology)
    names = {et["name"] for et in result["entity_types"]}
    assert "Person" in names, "Person 兜底被截断"
    assert "Character" in names, "Character 兜底缺失"
    assert len(result["entity_types"]) <= 10


def test_alias_name_priority_prefers_real_names():
    """别名归并保留真名而非称谓（回归：曾保留「主角」删掉「涅朵奇卡」）。"""
    from app.services.novel_graph_service import _alias_name_priority

    assert _alias_name_priority("涅朵奇卡") > _alias_name_priority("主角")
    assert _alias_name_priority("叶菲莫夫") > _alias_name_priority("继父")
    assert _alias_name_priority("叶戈尔·叶菲莫夫") > _alias_name_priority("叶菲莫夫")
    assert _alias_name_priority("妈妈") == 0  # 称谓词最弱
    assert _alias_name_priority("卡佳") >= 1  # 普通名字


def test_graph_edge_type_uses_both_endpoint_labels():
    """事件到地点必须是 OCCURS_AT，不能因 target 是地点就误标 LIVES_IN。"""
    from app.services.graph_merge import _edge_type_for_labels

    assert _edge_type_for_labels(["Entity", "Event"], ["Entity", "Location"]) == "OCCURS_AT"
    assert _edge_type_for_labels(["Entity", "Character"], ["Entity", "Location"]) == "LIVES_IN"
    assert _edge_type_for_labels(["Entity", "Character"], ["Entity", "Event"]) == "PARTICIPATES"
    assert _edge_type_for_labels(["Entity", "Character"], ["Entity", "Character"]) == "RELATES_TO"


def test_character_summary_prefers_stable_structured_attributes():
    from app.services.graph_merge import _summary_from_attributes

    summary = _summary_from_attributes("秦朝", {
        "role_type": "主角",
        "personality": "落魄, 冲动, 有血性",
        "motivation": "找到工作并在苏南市立足",
        "current_state": "待业，体内寄宿着魔神罗德",
    })

    assert summary == (
        "秦朝是主角，性格落魄、冲动、有血性。"
        "核心目标是找到工作并在苏南市立足。当前待业，体内寄宿着魔神罗德。"
    )
    assert "被泼洗脚水" not in summary


def test_duplicate_edge_fact_uses_longest_unique_fact_without_llm():
    from app.services.graph_merge import _pick_edge_fact

    assert _pick_edge_fact(["秦朝遇袭", "秦朝在公园遇袭并反击", "秦朝遇袭"]) == "秦朝在公园遇袭并反击"
