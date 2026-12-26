"""写作包 → 写章 prompt 的接线单测。

背景：向导选了文风/平台，建书时后端把 rules/params 快照进 story.style_constraint；
写章链路的 style_profile 是 prompt 里「必须遵守」的硬约束位，必须能把快照渲染成
可执行文本。这三件任何一环断了，用户的选择就只是一行 tone，等于没选。
"""
import json

import pytest

from app.services import writing_packs as wp
from app.services.conversation_tools.writing._context import (
    _fmt_pack_value,
    _pack_constraint_block,
)


def test_build_constraint_snapshots_rules_and_params():
    constraint = wp.build_constraint(style_pack_id="tomato-fast")
    assert constraint["style_pack_id"] == "tomato-fast"
    assert constraint["rules"], "文风包的可执行指令必须进快照"
    assert constraint["params"].get("dialogue_ratio")


def test_build_constraint_resolves_platform_by_label():
    # 前端只带中文平台名（番茄/起点…），必须能按名反查到平台包
    constraint = wp.build_constraint(platform_label="番茄")
    assert constraint["platform_pack_id"] == "tomato"
    assert constraint["platform"] == "番茄"
    assert constraint["platform_params"]["chapter_words"] == [2000, 2400]


def test_build_constraint_unknown_label_stays_empty():
    constraint = wp.build_constraint(tone="", platform_label="不存在的平台")
    assert not constraint or "platform_pack_id" not in constraint


def test_build_constraint_legacy_tone_still_resolves():
    # 老草稿/老作品里只有中文短语，不能因为改成 pack 就认不出来
    constraint = wp.build_constraint(tone="番茄快节奏")
    assert constraint["style_pack_id"] == "tomato-fast"
    assert constraint["tone"] == "番茄快节奏"


def test_selected_pack_name_overrides_model_style_note():
    """用户选了包，规划模型返回的自由文风描述不能覆盖包名。"""
    constraint = wp.build_constraint(
        tone="模型自由发挥的短句文风", style_pack_id="tomato-fast"
    )
    assert constraint["tone"] == "番茄快节奏"


def test_creation_pack_block_contains_rules_and_platform_params():
    block = wp.creation_pack_block(
        style_pack_id="tomato-fast",
        platform_pack_id="tomato",
    )
    assert "开篇 50 字内" in block
    assert "【可核对参数】" in block
    assert "【声音家族：热爽短打（唯一数值口径）】" in block
    assert "【目标平台：番茄（free）】" in block
    assert "chapter_words=2000-2400" in block


def test_pack_block_renders_rules_params_and_platform():
    constraint = wp.build_constraint(
        style_pack_id="tomato-fast", platform_label="番茄"
    )
    block = _pack_constraint_block(constraint)
    assert "【文风：" in block
    assert constraint["rules"][0] in block
    assert "【可核对参数】" in block
    assert "【目标平台：番茄】" in block
    assert "chapter_words=2000-2400" in block
    # 列表不能以 python repr 形式进 prompt
    assert "['" not in block and "[2000" not in block


def test_pack_block_tolerates_minimal_constraint():
    # 只有作者样章 recipe 的作品（没有包选择）不该渲染出空标题
    assert _pack_constraint_block({}) == ""
    assert _pack_constraint_block({"tone": "", "rules": []}) == ""


def test_fmt_pack_value():
    assert _fmt_pack_value([0.35, 0.55]) == "0.35-0.55"
    assert _fmt_pack_value(["章末总结", "抒情收尾"]) == "章末总结、抒情收尾"
    assert _fmt_pack_value(True) == "是"
    assert _fmt_pack_value(80) == "80"


def test_chapter_quality_workflow_pack_is_machine_readable():
    pack = wp.get_pack(wp.KIND_WORKFLOWS, "wf.chapter-quality-v1")
    assert pack is not None
    assert {"novel", "short", "script"} <= set(pack["forms"])
    keys = {step["key"] for step in pack["steps"]}
    assert {"preflight", "underlength", "targeted_patch", "regression", "checkpoint"} <= keys
    assert any("最多一次" in line for line in pack["instructions"])


def test_constraint_is_json_safe():
    # merge_constraint 会 json.dumps 快照：参数里混进不可序列化对象就建书失败
    constraint = wp.build_constraint(style_pack_id="tomato-fast", platform_label="番茄")
    assert json.loads(json.dumps(constraint, ensure_ascii=False))


@pytest.mark.asyncio
async def test_apply_outline_persists_pack_snapshot_and_viewpoint(monkeypatch):
    """建书链路：向导选的文风包 / 平台 / 视角必须落进 story 字段。

    这是本条链路的验收点 —— 只验 writing_packs 的纯函数不够，历史 bug 恰恰是
    「包解析对了，但建书时没写进 Story」。视角同理由 Story.perspective 承载。
    """
    import app.models  # noqa: F401
    from app.core import database
    from app.routers import ai
    from app.services import story_bootstrap, task_manager
    from shared.models.story import Story
    from shared.models.user import User

    outline = [{"volume": "第一卷", "goal": "揭开旧站遗票的线索",
               "chapters": [{"name": "开场", "summary": "冲突爆发"}]}]
    monkeypatch.setattr(story_bootstrap, "spawn_post_bootstrap", lambda *a, **k: "task-1")
    monkeypatch.setattr(task_manager.TaskManager, "list_tasks", lambda self, *a, **k: [])
    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            user = User(username="pack-wiring", password_hash="test")
            db.add(user)
            db.commit()
            user_id = user.id

        payload = ai.ApplyOutlineIn(
            title="带文风的书",
            genre="悬疑",
            length="长篇",
            outline=outline,
            bible={"total_chapters": 20, "word_count": 2000},
            style_note="模型自由发挥的文风",
            style_pack_id="tomato-fast",
            platform_pack_id="tomato",
            perspective="第一人称",
        )
        with database.SessionLocal() as db:
            result = await ai.apply_outline(payload, cfg=object(), db=db, user=db.get(User, user_id))

        with database.SessionLocal() as db:
            story = db.get(Story, result["story_id"])
            constraint = json.loads(story.style_constraint or "{}")
            assert story.perspective == "first"
            assert constraint["style_pack_id"] == "tomato-fast"
            assert constraint["tone"] == "番茄快节奏"
            assert constraint["rules"], "文风规则要落快照，写章才有硬约束可读"
            assert constraint["platform_pack_id"] == "tomato"
            assert constraint["platform_params"]["chapter_words"] == [2000, 2400]
            from app.services.story_service import get_story_bible

            bible = get_story_bible(db, story.id)
            assert bible["style_notes"] == "番茄快节奏"
            assert bible["platform"] == "番茄"
            assert bible["creation_spec"] == {
                "version": 1,
                "profile_id": "long",
                "genre": "悬疑",
                "audience": "all",
                "length": "long",
                "perspective": "first",
                "style": "番茄快节奏",
                "style_pack_id": "tomato-fast",
                "platform": "番茄",
                "platform_pack_id": "tomato",
                "word_count": 2000,
                "total_chapters": 20,
            }
    finally:
        database.Base.metadata.drop_all(database.engine)


def test_switch_style_pack_rebuilds_and_clears_custom_sample():
    from app.services.writing_packs import get_pack, switch_style_pack

    existing = json.dumps({
        "tone": "番茄快节奏",
        "style_pack_id": "tomato-fast",
        "platform_pack_id": "tomato",
        "rules": ["旧规则"],
        "params": {"dialogue_ratio": [0.22, 0.38]},
        "sample_excerpt": "旧样章原文",
        "style_profile": {
            "extracted": {"tone": "旧样"},
            "recipe": "【文风约束】旧配方",
            "fingerprint": {"char_count": 500},
            "source": "author_sample",
            "note": "保留",
        },
        "tuning_rules": ["保留手感"],
    }, ensure_ascii=False)
    switched = json.loads(switch_style_pack(existing, "suspense-mystery"))
    pack = get_pack("styles", "suspense-mystery")
    assert switched["style_pack_id"] == "suspense-mystery"
    assert switched["rules"] == pack["instructions"]
    assert switched["params"] == pack["params"]
    assert switched["platform_pack_id"] == "tomato"
    assert "sample_excerpt" not in switched
    # 不静默丢失作者样章：原文与提取配方归档保留，便于恢复/查看
    assert switched["sample_excerpt_archive"] == "旧样章原文"
    assert switched["style_profile_archive"]["extracted"] == {"tone": "旧样"}
    assert switched["style_profile_archive"]["recipe"] == "【文风约束】旧配方"
    # recipe/fingerprint 也必须从当前 style_profile 清掉，否则仍会注入旧样章配方/基准
    assert "recipe" not in switched["style_profile"]
    assert "fingerprint" not in switched["style_profile"]
    assert switched["style_profile_archive"]["fingerprint"] == {"char_count": 500}
    assert switched["style_profile"] == {"note": "保留"}
    assert switched["tuning_rules"] == ["保留手感"]
    assert switch_style_pack(existing, "no-such-pack") is None

    # 只有 fingerprint 的旧样章（无 recipe/extracted）同样要归档并清掉
    fingerprint_only = json.dumps({
        "style_pack_id": "tomato-fast",
        "style_profile": {"fingerprint": {"char_count": 300}},
    }, ensure_ascii=False)
    switched_fp = json.loads(switch_style_pack(fingerprint_only, "suspense-mystery"))
    assert "fingerprint" not in (switched_fp.get("style_profile") or {})
    assert switched_fp["style_profile_archive"]["fingerprint"] == {"char_count": 300}
