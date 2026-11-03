"""建书形态定义：短篇/中篇/长篇/短剧不能互相静默降级。"""
from app.services.blueprint_service import blueprint_from_materials
from app.services.creation_profiles import (
    length_type_for,
    profile_prompt_block,
    resolve_creation_profile,
)


def test_medium_is_not_mapped_to_long():
    profile = resolve_creation_profile("中篇小说 (10~30万字)")
    assert profile["id"] == "medium"
    assert profile["length_type"] == "medium"
    assert length_type_for("中篇") == "medium"
    assert "40-100" in profile_prompt_block(profile)


def test_short_and_script_are_distinct():
    assert resolve_creation_profile("短篇故事 (3万字以内)")["length_type"] == "short"
    assert resolve_creation_profile("短剧")["length_type"] == "script"
    assert resolve_creation_profile("script")["id"] == "script"


def test_medium_blueprint_is_flat_chapters_not_long_volumes():
    volumes = [{
        "volume": "正文",
        "chapters": [
            {"name": "起", "summary": "开场"},
            {"name": "承", "summary": "推进"},
        ],
    }]
    bp = blueprint_from_materials({}, volumes, [], length_type="medium")
    assert bp["length_type"] == "medium"
    assert bp["acts"][0]["chapters"][0]["name"] == "起"
    assert not bp["acts"][0].get("volumes")


def test_preview_characters_and_foreshadowing_reach_blueprint_projection():
    """开书预览的核心人物和伏笔必须能在蓝图投影里找到。"""
    bible = {
        "full_story": "一个完整的开书故事总览。",
        "protagonist": {
            "name": "林策",
            "desire": "找回妹妹",
            "fear": "自己才是原因",
        },
        "supporting_cast": [
            {"name": "苏禾", "role": "电台主播", "function": "提供频率"},
        ],
        "emotion_agents": [
            {"name": "小满", "feedback": "震惊传播"},
        ],
        "foreshadowing_plan": [
            {
                "seed": "旧表带停在 3:17",
                "setup_chapter": 1,
                "payoff": "钟声时间被确认",
                "payoff_chapter": 8,
                "scope": "short",
                "status": "pending",
            },
            {
                "seed": "苏禾的耳返杂音",
                "setup_chapter": 2,
                "payoff": "苏禾旧身份揭露",
                "payoff_chapter": 5,
                "scope": "stage",
                "status": "active",
            },
        ],
    }
    volumes = [{
        "volume": "第一卷",
        "chapters": [
            {"name": "第七夜", "summary": "林策听见钟声"},
            {"name": "妹妹的名字", "summary": "第一次遗忘"},
        ],
    }]
    bp = blueprint_from_materials(bible, volumes, [], length_type="short")
    assert {c["name"] for c in bp["characters_state"]} == {"林策", "苏禾", "小满"}
    assert {f["seed"] for f in bp["foreshadowing"]} == {
        "旧表带停在 3:17", "苏禾的耳返杂音",
    }
    assert bp["acts"][0]["chapters"][0]["name"] == "第七夜"
