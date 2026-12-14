"""文风模板必须是单一权威，不能和建书文风包同时抢方向盘。"""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.services.chapter_contract import build_chapter_contract
from app.services.conversation_tools.writing._context import _style_sources


def test_selected_template_keeps_creation_pack_as_reference():
    constraint = {
        "tone": "建书时的快节奏",
        "rules": ["每段不超过 120 字", "每章结尾留钩子"],
        "style_profile": {"recipe": "作者样章配方"},
        "params": {"dialogue_ratio": [0.35, 0.55], "para_max_chars": 120},
    }

    note, profile = _style_sources(constraint, "【作者选中的文风模板】")
    assert note == "建书时的快节奏"
    assert "作者样章配方" in profile
    assert "每段不超过 120 字" in profile
    # 模板仍然是最后追加的主文风（见 stream_chapter_body），但建书包不能消失。


def test_style_contract_checks_remain_when_template_is_selected():
    constraint = {
        "tone": "建书文风",
        "params": {"dialogue_ratio": [0.35, 0.55], "ending_type": "hook_dialogue"},
    }
    story = SimpleNamespace(
        style_constraint=json.dumps(constraint, ensure_ascii=False),
        style_template_id=30,
        length_type="long",
        perspective="third",
    )
    contract = build_chapter_contract(
        story_id=1,
        chapter_number=1,
        bp={"characters_state": [{"name": "林策"}]},
        bible={"protagonist": {"name": "林策"}},
        story=story,
    )
    assert [item for item in contract.items if item.kind == "style_pack"]

    story.style_template_id = None
    contract_with_pack = build_chapter_contract(
        story_id=1,
        chapter_number=1,
        bp={"characters_state": [{"name": "林策"}]},
        bible={"protagonist": {"name": "林策"}},
        story=story,
    )
    assert [item for item in contract_with_pack.items if item.kind == "style_pack"]


def test_load_style_reference_falls_back_to_clean_ai_anchor_only():
    import app.models  # noqa: F401
    from app.core import database
    from app.services.conversation_tools.writing._context import _load_style_reference
    from shared.models.chapter import Chapter
    from shared.models.story import Story, Volume

    clean_prose = (
        "<p>楼道灯坏了半个月，晚上得踩着扶手上楼。</p>"
        "<p>林澈摸出钥匙，听见防盗门里头有动静。</p>"
        "<p>「谁？」他问，没直接拧锁。</p>"
        "<p>里头没回话，拖鞋擦过水泥地的声音往阳台去了。</p>"
    ) * 10
    dirty_prose = (
        "<p>他嘴角勾起一抹不易察觉的弧度，眼神深邃，时间仿佛被按下了暂停。</p>"
        "<p>全场死寂，空气凝滞如铁，他心中一凛，深吸一口气，缓缓地说。</p>"
    ) * 15

    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            story = Story(user_id=1, title="纯AI文风自稳测试")
            db.add(story)
            db.flush()
            vol = Volume(user_id=1, story_id=story.id, volume_number=1, title="第一卷")
            db.add(vol)
            db.flush()
            db.add(Chapter(
                user_id=1, story_id=story.id, volume_id=vol.id, chapter_number=1,
                title="一", novel_content=dirty_prose, content_source="chat",
            ))
            db.commit()
            assert _load_style_reference(db, story.id, 2) == ""

            ch1 = db.query(Chapter).filter(
                Chapter.story_id == story.id, Chapter.chapter_number == 1,
            ).one()
            ch1.novel_content = clean_prose
            db.commit()
            ref = _load_style_reference(db, story.id, 2)
            assert "楼道灯坏了半个月" in ref

            # 人工手写/导入章始终优先于 AI 首章
            db.add(Chapter(
                user_id=1, story_id=story.id, volume_id=vol.id, chapter_number=2,
                title="二", novel_content=("<p>人工手写开篇，雨砸在铁皮棚上噼啪响。</p>" * 30),
                content_source="manual",
            ))
            db.commit()
            human_ref = _load_style_reference(db, story.id, 3)
            assert "雨砸在铁皮棚上" in human_ref
    finally:
        database.Base.metadata.drop_all(database.engine)


def test_load_style_reference_ignores_current_and_future_chapters():
    """文风 few-shot 只能取当前章之前的人工章，不能把后面章节的内容提前喂给本章。"""
    import app.models  # noqa: F401
    from app.core import database
    from app.services.conversation_tools.writing._context import _load_style_reference
    from shared.models.chapter import Chapter
    from shared.models.story import Story, Volume

    earlier = "<p>早先的人工章节，雨打在瓦片上闷响。</p>" * 30
    future = "<p>后面的人工章节，未来才会写到的大结局。</p>" * 30

    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            story = Story(user_id=1, title="文风取样章节边界测试")
            db.add(story)
            db.flush()
            vol = Volume(user_id=1, story_id=story.id, volume_number=1, title="第一卷")
            db.add(vol)
            db.flush()
            db.add(Chapter(
                user_id=1, story_id=story.id, volume_id=vol.id, chapter_number=1,
                title="一", novel_content=earlier, content_source="manual",
            ))
            db.add(Chapter(
                user_id=1, story_id=story.id, volume_id=vol.id, chapter_number=5,
                title="五", novel_content=future, content_source="manual",
            ))
            db.commit()

            ref = _load_style_reference(db, story.id, 3)
            assert "雨打在瓦片上" in ref
            assert "大结局" not in ref
            # 正在写的第 1 章也不能拿后面第 5 章当样章
            assert _load_style_reference(db, story.id, 1) == ""
    finally:
        database.Base.metadata.drop_all(database.engine)


def test_missing_template_content_falls_back_to_creation_pack_contract():
    """作品行还挂着模板 id，但模板被删/正文为空时不能同时丢掉建书包。"""
    constraint = {
        "tone": "建书文风",
        "params": {"dialogue_ratio": [0.35, 0.55]},
    }
    story = SimpleNamespace(
        style_constraint=json.dumps(constraint, ensure_ascii=False),
        style_template_id=30,
        length_type="long",
        perspective="third",
    )
    contract = build_chapter_contract(
        story_id=1,
        chapter_number=1,
        bp={"characters_state": [{"name": "林策"}]},
        bible={"protagonist": {"name": "林策"}},
        story=story,
        style_template_active=False,
    )
    assert [item for item in contract.items if item.kind == "style_pack"]
