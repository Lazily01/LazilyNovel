"""人物状态通道回归测试（2026-09-21，书 69 实测发现）。

旧注入读蓝图 characters_state —— 无章号的建书/分析终局快照：第 9 章的锚点
里就写着「周天豪——判刑」（第 25 章才发生）。三类病一个根：早期章节泄未来、
后期章节恒过期、写手不知道状态是哪章的。修复 = 逐章事实按章派生（带章号）
+ 注入升硬约束区 + 抽取侧把 appearance 放宽到「外貌+处境状态」。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from app.services import memory_facts  # noqa: E402
from app.services.conversation_tools.anchors import _condition_lines  # noqa: E402
from src.models.chapter_fact import ChapterFact, CharacterFact  # noqa: E402


def _fact(ch: int, *chars: tuple[str, str]) -> ChapterFact:
    return ChapterFact(
        chapter_id=ch,
        novel_id="69",
        characters=[CharacterFact(name=n, appearance=a) for n, a in chars],
        present_characters=[name for name, _ in chars],
    )


_FAKE_FACTS = [
    _fact(6, ("林渊", "眼底下发青"), ("周天豪", "叼着烟的脸")),
    _fact(12, ("林渊", "卧床不起，元气透支")),
    _fact(13, ("林渊", "卧床不起，元气透支")),   # 同文本延续：起点仍记 12
    _fact(14, ("林渊", "能下地走动")),           # 状态转变：新起点 14
    _fact(15, ("男人", "满脸横肉")),             # 泛称：派生层不过滤（注入层管）
]


@pytest.fixture(autouse=True)
def _no_author_corrections(monkeypatch):
    async def empty(*args, **kwargs):
        return []

    monkeypatch.setattr(memory_facts, "_load_fact_corrections", empty)


@pytest.fixture
def _fake_facts(monkeypatch):
    async def fake_load(novel_id, chapter_end=None, last_n=None):
        return [
            f for f in _FAKE_FACTS
            if chapter_end is None or f.chapter_id <= chapter_end
        ]

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", fake_load)


# ── 派生层：起点章 + chapter_end 切片 ──

@pytest.mark.asyncio
async def test_onset_chapter_is_first_chapter_of_the_state(_fake_facts):
    """同一文本连续多章 → 记起点（「截至第12章」才知道状态持续多久）。"""
    conds = {c["name"]: c for c in await memory_facts.get_character_conditions(69)}
    assert conds["林渊"]["chapter"] == 14          # 最新状态是 ch14 的转变
    assert conds["林渊"]["condition"] == "能下地走动"
    assert conds["周天豪"]["chapter"] == 6


@pytest.mark.asyncio
async def test_chapter_end_slices_future_states(_fake_facts):
    """写第 14 章时不能知道 ch14 之后的身份 —— 这里切在 13。"""
    conds = {c["name"]: c for c in await memory_facts.get_character_conditions(69, chapter_end=13)}
    assert conds["林渊"]["chapter"] == 12
    assert "卧床" in conds["林渊"]["condition"]


@pytest.mark.asyncio
async def test_names_filter(_fake_facts):
    conds = await memory_facts.get_character_conditions(69, names=["周天豪"])
    assert [c["name"] for c in conds] == ["周天豪"]


@pytest.mark.asyncio
async def test_empty_appearance_skipped(monkeypatch):
    async def fake_load(novel_id, chapter_end=None, last_n=None):
        return [_fact(3, ("林渊", ""))]

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", fake_load)
    assert await memory_facts.get_character_conditions(69) == []


@pytest.mark.asyncio
async def test_load_failure_returns_empty(monkeypatch):
    async def boom(*a, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", boom)
    assert await memory_facts.get_character_conditions(69) == []


@pytest.mark.asyncio
async def test_recalled_or_planned_state_cannot_replace_current_state(monkeypatch):
    facts = [
        ChapterFact(chapter_id=1, novel_id="69", characters=[CharacterFact(
            name="阿青", appearance="已经成年，在车站工作", appearance_frame="current", appearance_evidence="已经成年，在车站工作",
        )], present_characters=["阿青"]),
        ChapterFact(chapter_id=2, novel_id="69", characters=[CharacterFact(
            name="阿青", appearance="七岁时躺在病床上", appearance_frame="flashback",
        )], present_characters=["阿青"]),
        ChapterFact(chapter_id=3, novel_id="69", characters=[CharacterFact(
            name="阿青", appearance="明年打算辞职", appearance_frame="planned",
        )], present_characters=["阿青"]),
        ChapterFact(chapter_id=4, novel_id="69", characters=[CharacterFact(
            name="阿青", appearance="无法确定年代", appearance_frame="unknown",
        )], present_characters=["阿青"]),
        ChapterFact(chapter_id=5, novel_id="69", characters=[CharacterFact(
            name="阿青", appearance="前年住过院", appearance_frame="reported", appearance_evidence="同事说阿青前年住过院。",
        )], present_characters=["阿青"]),
    ]

    async def load(*args, **kwargs):
        return facts

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", load)
    assert await memory_facts.get_character_conditions(69) == [
        {"name": "阿青", "chapter": 1, "condition": "已经成年，在车站工作"},
    ]


@pytest.mark.asyncio
async def test_known_absent_legacy_character_does_not_update_condition(monkeypatch):
    facts = [_fact(1, ("阿青", "已经成年")), _fact(2, ("阿青", "幼时失明"))]
    facts[1].present_characters = []

    async def load(*args, **kwargs):
        return facts

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", load)
    assert await memory_facts.get_character_conditions(69) == [
        {"name": "阿青", "chapter": 1, "condition": "已经成年"},
    ]


@pytest.mark.asyncio
async def test_unknown_presence_in_legacy_facts_is_not_a_current_condition(monkeypatch):
    fact = _fact(1, ("阿青", "可能是被转述的旧状态"))
    fact.present_characters = None

    async def load(*args, **kwargs):
        return [fact]

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", load)
    assert await memory_facts.get_character_conditions(69) == []


@pytest.mark.asyncio
async def test_planning_seed_and_unquoted_new_state_are_not_current_conditions(monkeypatch):
    facts = [
        _fact(0, ("阿青", "规划终局中成为城主")),
        ChapterFact(novel_id="69", chapter_id=1, present_characters=["阿青"], characters=[
            CharacterFact(name="阿青", appearance="缺少原文quote的现状", appearance_frame="current"),
        ]),
    ]

    async def load(*args, **kwargs):
        return facts

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", load)
    assert await memory_facts.get_character_conditions(69) == []


@pytest.mark.asyncio
async def test_world_state_does_not_fall_back_to_flashback_summary(monkeypatch):
    from src.services import foreshadowing_service

    async def load(*args, **kwargs):
        return [ChapterFact(chapter_id=1, novel_id="69", present_characters=[], characters=[
            CharacterFact(name="阿青", appearance="童年时卧床不起", appearance_frame="flashback"),
        ])]

    async def empty(*args, **kwargs):
        return []

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", load)
    monkeypatch.setattr(memory_facts, "_load_fact_corrections", empty)
    monkeypatch.setattr(foreshadowing_service, "get_foreshadowing_list", empty)
    world = await memory_facts.get_story_world_state(69, include_planned_foreshadowing=False)
    assert world["characters"][0]["summary"] == "童年时卧床不起"
    assert world["characters"][0]["attributes"]["current_state"] == ""


@pytest.mark.asyncio
async def test_profile_current_state_uses_classified_condition_not_last_recounted_event(monkeypatch):
    from types import SimpleNamespace
    from src.services import alias_resolver, entity_aggregator

    async def no_aliases(*args, **kwargs):
        return {}

    async def profile(*args, **kwargs):
        return SimpleNamespace(model_dump=lambda: {
            "name": "阿青", "relations": [], "experiences": [{"summary": "七岁那年失明"}],
        })

    async def facts(*args, **kwargs):
        return [ChapterFact(chapter_id=2, novel_id="69", present_characters=["阿青"], characters=[
            CharacterFact(name="阿青", appearance="现在恢复视力", appearance_frame="current", appearance_evidence="现在恢复视力"),
        ])]

    async def no_corrections(*args, **kwargs):
        return []

    monkeypatch.setattr(alias_resolver, "build_alias_map", no_aliases)
    monkeypatch.setattr(entity_aggregator, "aggregate_person", profile)
    monkeypatch.setattr(memory_facts, "_load_chapter_facts", facts)
    monkeypatch.setattr(memory_facts, "_load_fact_corrections", no_corrections)
    result = await memory_facts.get_character_profile(69, "阿青", chapter_end=2)
    assert result["properties"]["current_state"] == "现在恢复视力"


# ── 注入层：在场过滤 + 排序 + 格式 ──

def _conds(*items: tuple[str, int, str]) -> list[dict]:
    return [{"name": n, "chapter": ch, "condition": t} for n, ch, t in items]


def test_condition_lines_protagonist_first_and_generic_filtered():
    lines = _condition_lines(
        _conds(("男人", 9, "满脸横肉"), ("赵敏", 11, "守在别院"), ("林渊", 12, "卧床不起")),
        protagonist_name="林渊",
        participants={"赵敏"},
        source_text="林渊醒来时苏晚晴正守在床边",
        aliases={},
    )
    assert lines[0] == "人物最近状态（截至所列章的写作起点）："
    assert [line for line in lines if "（截至第" in line] == [
        "  - 林渊（截至第12章）：卧床不起",
        "  - 赵敏（截至第11章）：守在别院",
    ]
    assert "男人" not in "".join(lines)          # 泛称全路径过滤
    assert "苏晚晴" not in "".join(lines)        # 只点名但图谱无状态记录 → 不出现


def test_condition_lines_alias_match_via_source():
    lines = _condition_lines(
        _conds(("苏承业", 8, "摊牌邀约")),
        protagonist_name="林渊",
        participants=set(),
        source_text="苏总约林渊去苏氏大厦",
        aliases={"苏承业": ["苏总", "苏董"]},
    )
    assert any("苏承业（截至第8章）" in ln for ln in lines)


def test_condition_lines_empty_when_nothing_present():
    assert _condition_lines([], "林渊", set(), "", {}) == []
    assert _condition_lines(
        _conds(("路人甲", 3, "围观")), "林渊", set(), "无人认识的场景", {}
    ) == []


def test_condition_lines_cap_six():
    conds = _conds(*[(f"角色{i}", 5, "某状态") for i in range(9)])
    lines = _condition_lines(conds, "角色0", set(), " ".join(f"角色{i}" for i in range(9)), {})
    assert len([line for line in lines if line.startswith("  - ")]) == 6


# ── 抽取层：appearance 必须被指示为「外貌+处境状态」 ──

def test_extraction_prompt_requests_conditions_not_static_looks():
    prompt = (
        Path(__file__).resolve().parents[1]
        / "analysis_engine/src/extraction/prompts/extraction_system.txt"
    ).read_text(encoding="utf-8")
    assert "处境状态" in prompt
    assert "卧床不起" in prompt                  # 给了具体示例
    assert "外貌描写原文" not in prompt           # 旧指示（只记外貌）必须消失


def test_schema_carries_field_description():
    """schema.py 直接 dump 模型 —— description 是 LLM 唯一的字段说明。"""
    from src.models.chapter_fact import CharacterFact as CF

    desc = CF.model_json_schema()["properties"]["appearance"].get("description", "")
    assert "处境" in desc
