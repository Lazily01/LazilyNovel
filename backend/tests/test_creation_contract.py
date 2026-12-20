"""建书契约：完整故事、人物、伏笔、章节的身份必须从建书传到蓝图。"""
from __future__ import annotations

import json

import pytest

from app.services.creation_contract import (
    attach_creation_contract,
    normalize_creation_contract,
)
from app.services.creation_profiles import PROFILES


def _bible() -> dict:
    return {
        "full_story": (
            "林策在停电后的城市里寻找失踪的妹妹。他闯入唯一仍在广播的电台，"
            "发现每次播报都会改变幸存者的行动，也会抹去自己的一段记忆。"
            "他必须在找回妹妹和保住自我之间做出选择，并在最后一夜把真相播出去。"
        ),
        "protagonist": {
            "name": "林策",
            "starting_state": "失去妹妹消息的前特种兵",
            "desire": "找回妹妹",
            "fear": "自己早已忘记妹妹",
            "speech": "短句，少解释",
        },
        "supporting_cast": [{
            "name": "苏禾",
            "role": "电台主播",
            "desire": "守住电台",
            "fear": "旧身份被揭露",
            "speech": "说话留半句",
        }],
        "emotion_agents": [{"name": "小满", "feedback": "震惊传播"}],
        "foreshadowing_plan": [{
            "seed": "旧表带停在 3:17",
            "scope": "story",
            "setup_chapter": 1,
            "echo_chapters": [3, 5],
            "payoff": "钟声时间被确认",
            "payoff_chapter": 8,
            "owner": "苏禾",
            "status": "planned",
        }],
    }


def _volumes() -> list[dict]:
    return [{
        "volume": "第一卷 失声之城",
        "goal": "林策进入电台",
        "chapters": [
            {"number": 1, "name": "第七夜", "summary": "林策听见钟声"},
            {"number": 2, "name": "妹妹的名字", "summary": "第一次遗忘"},
        ],
    }]


def test_contract_round_trip_preserves_stable_ids():
    profile = PROFILES["long"]
    first = normalize_creation_contract(_bible(), _volumes(), profile=profile)
    second = normalize_creation_contract(
        {**_bible(), "creation_contract": first},
        _volumes(),
        profile=profile,
    )

    assert first["contract_id"] == second["contract_id"]
    assert [c["character_id"] for c in first["characters"]] == [
        c["character_id"] for c in second["characters"]
    ]
    assert [f["foreshadow_id"] for f in first["foreshadowing"]] == [
        f["foreshadow_id"] for f in second["foreshadowing"]
    ]
    assert [c["chapter_id"] for c in first["volumes"][0]["chapters"]] == [
        c["chapter_id"] for c in second["volumes"][0]["chapters"]
    ]


def test_contract_projects_full_story_and_identity_into_blueprint():
    from app.services.blueprint_service import blueprint_from_materials

    bible = attach_creation_contract(_bible(), _volumes(), profile=PROFILES["long"])
    bp = blueprint_from_materials(bible, _volumes(), [], length_type="long")
    contract = bible["creation_contract"]
    character = next(c for c in contract["characters"] if c["name"] == "苏禾")
    foreshadow = contract["foreshadowing"][0]
    chapter = contract["volumes"][0]["chapters"][0]

    assert bp["full_story"] == bible["full_story"]
    assert bp["story_ref"] == contract["contract_id"]
    assert bp["characters_state"][1]["character_id"] == character["character_id"]
    assert bp["characters_state"][1]["role"] == "电台主播"
    assert bp["characters_state"][1]["role_type"] == "supporting"
    assert bp["foreshadowing"][0]["foreshadow_id"] == foreshadow["foreshadow_id"]
    assert bp["foreshadowing"][0]["scope"] == "story"
    assert bp["foreshadowing"][0]["owner_character_id"] == character["character_id"]
    assert bp["foreshadowing"][0]["echo_chapters"] == [3, 5]
    assert bp["acts"][0]["volumes"][0]["chapters"][0]["chapter_id"] == chapter["chapter_id"]


def test_outline_rename_and_insert_keep_existing_chapter_id():
    from app.services.blueprint_service._sync import sync_acts_from_outline

    bp = {
        "length_type": "long",
        "acts": [{
            "name": "第一卷",
            "volume_id": "vol_1",
            "range": [1, 2],
            "volumes": [{
                "name": "第一卷",
                "volume_id": "vol_1",
                "range": [1, 2],
                "chapters": [
                    {"chapter_id": "ch_a", "number": 1, "name": "旧章一", "summary": "旧一"},
                    {"chapter_id": "ch_b", "number": 2, "name": "旧章二", "summary": "旧二"},
                ],
            }],
        }],
    }
    nodes = [
        {"id": "vol_1", "text": "第一卷", "order": 0, "parentId": None},
        {"id": "ch_new", "text": "新插章：新的开场", "order": 1, "parentId": "vol_1"},
        {"id": "ch_a", "text": "改名后的一：旧一", "order": 2, "parentId": "vol_1"},
        {"id": "ch_b", "text": "旧章二：旧二", "order": 3, "parentId": "vol_1"},
    ]

    updated, changed = sync_acts_from_outline(bp, nodes)
    chapters = updated["acts"][0]["volumes"][0]["chapters"]
    assert changed is True
    assert [chapter["chapter_id"] for chapter in chapters] == ["ch_new", "ch_a", "ch_b"]
    assert chapters[1]["name"] == "改名后的一"
    assert chapters[2]["summary"] == "旧二"


@pytest.mark.asyncio
async def test_incremental_completion_clamps_model_output_to_next_batch(monkeypatch):
    """目标60章时，补章模型越界输出36章也不能把计划一次性撑大。"""
    import app.models  # noqa: F401
    from app.core import database
    from app.services import blueprint_service, blueprint_service_addon
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 64001
    try:
        with database.SessionLocal() as db:
            db.add(Story(id=story_id, user_id=1, title="增量补章测试", length_type="medium"))
            db.flush()
            blueprint_service.save_story_blueprint(db, story_id, {
                "version": 1,
                "length_type": "medium",
                "spec": {"total_chapters": 60, "planned_chapters": 12},
                "premise": "潮汐档案",
                "acts": [{
                    "name": "正文",
                    "range": [1, 12],
                    "chapters": [
                        {"chapter_id": f"ch_old_{i}", "number": i, "name": f"旧章{i}", "summary": f"旧摘要{i}"}
                        for i in range(1, 13)
                    ],
                }],
                "progress": {"written_chapters": 0},
            })
            db.commit()

            async def fake_complete(*_args, **_kwargs):
                return json.dumps({
                    "第13~24章 后续卷": {
                        "goal": "承接主线",
                        "climax": "第一批收束",
                        "chapters": [
                            {"number": i, "name": f"新章{i}", "summary": f"新摘要{i}"}
                            for i in range(13, 37)
                        ],
                    },
                }, ensure_ascii=False)

            monkeypatch.setattr(blueprint_service_addon, "complete_chat", fake_complete)
            result = await blueprint_service_addon.complete_missing_chapters(
                db, story_id, object(),
            )
            chapters = [
                chapter
                for act in result.get("acts", [])
                for volume in (act.get("volumes") or [act])
                for chapter in (volume.get("chapters") or [])
            ]
            assert len(chapters) == 24
            assert result["spec"]["planned_chapters"] == 24
            assert max(chapter["number"] for chapter in chapters) == 24
    finally:
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_story_bootstrap_and_story_bible_api_keep_the_same_contract():
    import app.models  # noqa: F401
    from app.core import database
    from app.routers.stories.blueprint import (
        StoryBibleIn,
        _project_contract_to_blueprint,
        get_story_bible_endpoint,
        save_story_bible_endpoint,
    )
    from app.services.blueprint_service import get_story_blueprint
    from app.services.story_bootstrap import create_story_from_outline
    from app.services.story_service import get_story_bible
    from shared.models.story import Story
    from shared.models.user import User

    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            user = User(username="contract-story", password_hash="test")
            db.add(user)
            db.commit()
            story, _ = await create_story_from_outline(
                db,
                user,
                title="失声之城",
                premise="一座停电城市里，广播仍在响。",
                genre="悬疑",
                length_raw="长篇",
                outline_vols=_volumes(),
                bible=_bible(),
            )
            story_id = story.id
            bible = get_story_bible(db, story_id)
            bp = get_story_blueprint(db, story_id)
            contract = bible["creation_contract"]
            contract_id = contract["contract_id"]
            character_id = contract["characters"][1]["character_id"]
            chapter_id = contract["volumes"][0]["chapters"][0]["chapter_id"]

            assert bp["story_ref"] == contract_id
            assert bp["characters_state"][1]["character_id"] == character_id
            assert bp["acts"][0]["volumes"][0]["chapters"][0]["chapter_id"] == chapter_id
            assert story.plots[0]["id"] == contract["volumes"][0]["volume_id"]

            saved = save_story_bible_endpoint(
                StoryBibleIn(bible={**bible, "full_story": "作者改写后的完整故事。"}),
                story=db.get(Story, story_id),
                db=db,
            )
            loaded = get_story_bible_endpoint(story=db.get(Story, story_id), db=db)
            assert saved["contract"]["contract_id"] == contract_id
            assert loaded["contract"]["contract_id"] == contract_id
            assert loaded["bible"]["full_story"] == "作者改写后的完整故事。"
            assert get_story_blueprint(db, story_id)["full_story"] == "作者改写后的完整故事。"

            # 模拟老书蓝图没有 ID：读故事圣经时应补投影，且不能产生重复人物。
            old_bp = get_story_blueprint(db, story_id)
            old_bp["story_ref"] = ""
            for character in old_bp["characters_state"]:
                character.pop("character_id", None)
            for act in old_bp["acts"]:
                for volume in act.get("volumes", []):
                    for chapter in volume.get("chapters", []):
                        chapter.pop("chapter_id", None)
            from app.services.blueprint_service import save_story_blueprint

            save_story_blueprint(db, story_id, old_bp)
            db.commit()
            _project_contract_to_blueprint(
                db.get(Story, story_id), db, get_story_bible(db, story_id), force=True,
            )
            repaired = get_story_blueprint(db, story_id)
            assert repaired["story_ref"] == contract_id
            assert len(repaired["characters_state"]) == 3
            assert all(c.get("character_id") for c in repaired["characters_state"])
            assert repaired["acts"][0]["volumes"][0]["chapters"][0]["chapter_id"] == chapter_id
    finally:
        database.Base.metadata.drop_all(database.engine)
