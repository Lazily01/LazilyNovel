"""story_bootstrap 统一建书管线的纯函数单测（适配层：文本 → outline_vols / bible）。

背景：市场扫榜旧直建书入口改走统一管线后，候选文本通过
outline_volumes_from_text / bible_from_candidate 适配成结构化参数。
这里锁住解析行为（含脏格式容错），防止建书入口静默劣化。
"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select
from types import SimpleNamespace


def test_outline_volumes_from_text_basic():
    from app.services.story_bootstrap import outline_volumes_from_text

    text = "前 3 章大纲：\n第1章：雨夜退婚\n第2章：金手指觉醒\n第3章：第一次打脸"
    vols = outline_volumes_from_text(text)
    assert len(vols) == 1
    assert vols[0]["volume"] == "第一卷"
    chapters = vols[0]["chapters"]
    assert [c["name"] for c in chapters] == ["第1章", "第2章", "第3章"]
    assert chapters[0]["summary"] == "雨夜退婚"


def test_outline_volumes_from_text_chinese_numerals_and_empty():
    from app.services.story_bootstrap import outline_volumes_from_text

    vols = outline_volumes_from_text("第十二章：大结局\n")
    assert vols[0]["chapters"][0]["name"] == "第十二章"
    # 无章行 → 空列表（调用方据此 BadRequest）
    assert outline_volumes_from_text("随便写点什么，没有章行") == []
    assert outline_volumes_from_text("") == []
    assert outline_volumes_from_text(None) == []


def test_bible_from_candidate_full():
    from app.services.story_bootstrap import bible_from_candidate

    desc = "雨夜退婚，他觉醒了。\n\n主角反差：落魄赘婿实为隐藏宗师\n金手指：能看见万物寿命\n关键人物：冷面女总裁林晚"
    bible = bible_from_candidate(desc)
    assert bible["core_conflict"].startswith("雨夜退婚")
    assert bible["golden_finger"] == "能看见万物寿命"
    assert bible["protagonist"]["personality"] == "落魄赘婿实为隐藏宗师"
    assert bible["supporting_cast"][0]["name"] == "冷面女总裁林晚"


def test_bible_from_candidate_minimal_and_empty():
    from app.services.story_bootstrap import bible_from_candidate

    # 只有钩子一行：core_conflict 有值，其余键缺失（下游必须容忍）
    bible = bible_from_candidate("只有一句话的钩子")
    assert bible == {"core_conflict": "只有一句话的钩子"}

    # 全空输入：不抛错，给占位冲突（后台蓝图补全会接管）
    empty = bible_from_candidate("")
    assert empty["core_conflict"] == "（待补全）"


def test_bible_core_conflict_truncated():
    from app.services.story_bootstrap import bible_from_candidate

    bible = bible_from_candidate("长" * 500)
    assert len(bible["core_conflict"]) == 200


def test_story_brief_includes_author_premise(monkeypatch):
    from app.core import database
    from app.services.story_bootstrap import _story_brief

    story = SimpleNamespace(
        title="末班车", description="秦岚在旧车站寻找失踪的哥哥。",
        genre="悬疑", era="现代", audience="all", perspective="third",
        plots=[], length_type="short",
    )

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, model, story_id):
            return story if story_id == 128 else None

    monkeypatch.setattr(database, "SessionLocal", FakeSession)

    brief = _story_brief(128)
    assert "书名：末班车" in brief
    assert "故事简介：秦岚在旧车站寻找失踪的哥哥。" in brief
    assert "篇幅：短篇" in brief


@pytest.mark.asyncio
async def test_background_bootstrap_records_book_level_usage(monkeypatch):
    """后台协程跨越入口后仍保有作品归属，退出时不污染下一项任务。"""
    import app.models  # noqa: F401 注册建表所需模型
    from app.core import analysis_engine, background, database
    from app.models.usage import UsageLog
    from app.services import blueprint_service, blueprint_service_addon, craft_material_generator
    from app.services import story_bootstrap as sb
    from app.services import task_manager, usage_tracker as ut
    from src.services import graph_seed
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    with database.SessionLocal() as db:
        db.add(Story(id=63001, user_id=1, title="后台归属测试书"))
        db.commit()

    class FakeTaskManager:
        def create_task(self, *args, **kwargs):
            return "bootstrap-test-task"

        def update_task(self, *args, **kwargs):
            pass

        def complete_task(self, *args, **kwargs):
            pass

        def fail_task(self, *args, **kwargs):
            pytest.fail("模拟的后台补全不应失败")

    captured = []
    seeded = []

    async def fake_craft(*args, **kwargs):
        assert kwargs["bible"].get("protagonist", {}).get("name") == "秦岚"
        assert kwargs["outline"][0]["chapters"][0]["name"] == "旧站遗票"
        ut.record_usage(provider="test", model="test", prompt_tokens=20, completion_tokens=10)
        return {"dna": "角色档案", "beats": "情绪节拍"}

    async def fake_chapters(*args, **kwargs):
        return None

    async def fake_seed(novel_id, bible, **kwargs):
        assert kwargs["expected_blueprint_version"] == 1
        assert kwargs["expected_bible_signature"] == sb._bible_signature(bible)
        seeded.append((novel_id, bible))
        return True

    async def fake_plan():
        return (
            {"protagonist": {"name": "秦岚"}},
            [{"volume": "第一卷", "chapters": [{"name": "旧站遗票", "summary": "秦岚发现车票"}]}],
        )

    monkeypatch.setattr(task_manager, "TaskManager", FakeTaskManager)
    monkeypatch.setattr(background, "spawn", lambda coro, **kwargs: captured.append(coro))
    monkeypatch.setattr(craft_material_generator, "generate_craft_materials", fake_craft)
    monkeypatch.setattr(sb, "_plan_from_brief", lambda *args: fake_plan())
    monkeypatch.setattr(blueprint_service_addon, "complete_missing_chapters", fake_chapters)
    monkeypatch.setattr(blueprint_service, "sync_outline_from_blueprint", lambda *args: False)
    monkeypatch.setattr(analysis_engine, "ensure_analysis_engine_importable", lambda: None)
    monkeypatch.setattr(graph_seed, "seed_bible_to_graph", fake_seed)

    try:
        assert sb.spawn_post_bootstrap(63001, 1, object(), bible=None, bp_volumes=[], length_type="short")
        assert len(captured) == 1
        await captured[0]
        assert len(seeded) == 1
        seeded_bible = seeded[0][1]
        assert seeded_bible["protagonist"] == {"name": "秦岚"}
        assert seeded_bible["creation_contract"]["characters"][0]["name"] == "秦岚"
        with database.SessionLocal() as db:
            row = db.scalar(select(UsageLog).where(UsageLog.provider == "test"))
            assert row is not None
            assert (row.story_id, row.chapter_id, row.purpose, row.tokens) == (63001, None, "bootstrap", 30)
        assert ut.usage_scope_ctx.get() is None
    finally:
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_background_craft_generation_preserves_author_edits_during_model_wait(monkeypatch):
    """A delayed bootstrap result must not replace craft docs saved by the author."""
    import app.models  # noqa: F401
    from app.core import database
    from app.models.craft_doc import CraftDoc
    from app.services import craft_material_generator
    from app.services.story_bootstrap import _complete_craft_materials
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63002
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="作者材料并发测试书"))
        db.add(CraftDoc(user_id=1, story_id=story_id, kind="dna", title="角色DNA档案", content=""))
        db.commit()

    entered = asyncio.Event()
    release = asyncio.Event()

    async def fake_generate(*args, **kwargs):
        entered.set()
        await release.wait()
        return {"dna": "迟到的模型 DNA", "beats": "迟到的模型节拍"}

    monkeypatch.setattr(craft_material_generator, "generate_craft_materials", fake_generate)
    try:
        job = asyncio.create_task(_complete_craft_materials(
            story_id, 1, object(), {"protagonist": {"name": "作者角色"}}, [],
        ))
        await asyncio.wait_for(entered.wait(), timeout=2)
        with database.SessionLocal() as db:
            dna = db.scalar(select(CraftDoc).where(CraftDoc.story_id == story_id, CraftDoc.kind == "dna"))
            dna.content = "作者手写 DNA"
            db.add(CraftDoc(
                user_id=1, story_id=story_id, kind="beats", title="情绪节拍表", content="作者手写节拍",
            ))
            db.commit()
        release.set()
        await job
        with database.SessionLocal() as db:
            rows = db.scalars(select(CraftDoc).where(CraftDoc.story_id == story_id)).all()
            assert {row.kind: row.content for row in rows} == {
                "dna": "作者手写 DNA", "beats": "作者手写节拍",
            }
    finally:
        release.set()
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_background_craft_generation_skips_superseded_blueprint(monkeypatch):
    """Craft text based on an older plan must not become the current writing input."""
    import app.models  # noqa: F401
    from app.core import database
    from app.models.craft_doc import CraftDoc
    from app.services import blueprint_service, craft_material_generator
    from app.services.story_bootstrap import _complete_craft_materials
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63005
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="材料来源版本测试书"))
        db.flush()
        blueprint_service.save_story_blueprint(db, story_id, {"premise": "旧规划"})
        db.commit()

    entered = asyncio.Event()
    release = asyncio.Event()

    async def fake_generate(*args, **kwargs):
        entered.set()
        await release.wait()
        return {"dna": "基于旧规划的 DNA", "beats": "基于旧规划的节拍"}

    monkeypatch.setattr(craft_material_generator, "generate_craft_materials", fake_generate)
    try:
        job = asyncio.create_task(_complete_craft_materials(
            story_id, 1, object(), {"core_conflict": "旧规划"}, [],
            expected_blueprint_version=1,
        ))
        await asyncio.wait_for(entered.wait(), timeout=2)
        with database.SessionLocal() as db:
            blueprint_service.save_story_blueprint(
                db, story_id, {"premise": "作者新规划"}, base_version=1,
            )
            db.commit()
        release.set()
        assert await job is False
        with database.SessionLocal() as db:
            assert db.scalars(select(CraftDoc).where(CraftDoc.story_id == story_id)).all() == []
    finally:
        release.set()
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_background_craft_generation_skips_changed_bible(monkeypatch):
    """Changing the Bible alone also invalidates in-flight craft generation."""
    import app.models  # noqa: F401
    from app.core import database
    from app.models.analysis_result import AnalysisResult
    from app.models.craft_doc import CraftDoc
    from app.services import blueprint_service, craft_material_generator
    from app.services.story_bootstrap import _bible_signature, _complete_craft_materials
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63007
    old_bible = {"protagonist": {"name": "旧角色"}}
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="圣经来源版本测试书"))
        db.add(AnalysisResult(
            story_id=story_id, analysis_type="story_bible", summary="旧圣经",
            payload='{"protagonist": {"name": "旧角色"}}', findings_count=0,
        ))
        db.flush()
        blueprint_service.save_story_blueprint(db, story_id, {"premise": "旧规划"})
        db.commit()

    entered = asyncio.Event()
    release = asyncio.Event()

    async def fake_generate(*args, **kwargs):
        entered.set()
        await release.wait()
        return {"dna": "基于旧圣经的 DNA", "beats": "基于旧圣经的节拍"}

    monkeypatch.setattr(craft_material_generator, "generate_craft_materials", fake_generate)
    try:
        job = asyncio.create_task(_complete_craft_materials(
            story_id, 1, object(), old_bible, [],
            expected_blueprint_version=1,
            expected_bible_signature=_bible_signature(old_bible),
        ))
        await asyncio.wait_for(entered.wait(), timeout=2)
        with database.SessionLocal() as db:
            db.add(AnalysisResult(
                story_id=story_id, analysis_type="story_bible", summary="作者新圣经",
                payload='{"protagonist": {"name": "作者新角色"}}', findings_count=0,
            ))
            db.commit()
        release.set()
        assert await job is False
        with database.SessionLocal() as db:
            assert db.scalars(select(CraftDoc).where(CraftDoc.story_id == story_id)).all() == []
    finally:
        release.set()
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_background_plan_does_not_replace_author_blueprint_during_model_wait(monkeypatch):
    """The bootstrap plan may finish late, but the author's saved blueprint wins."""
    import app.models  # noqa: F401
    from app.core import analysis_engine, background, database
    from app.services import blueprint_service, blueprint_service_addon
    from app.services import story_bootstrap as sb
    from app.services import task_manager
    from src.services import graph_seed
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63003
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="后台规划并发测试书"))
        db.commit()

    class FakeTaskManager:
        def create_task(self, *args, **kwargs):
            return "bootstrap-blueprint-race"

        def update_task(self, *args, **kwargs):
            pass

        def complete_task(self, *args, **kwargs):
            pass

        def fail_task(self, *args, **kwargs):
            pytest.fail("作者更新蓝图不应让建书任务失败")

    entered = asyncio.Event()
    release = asyncio.Event()
    captured = []
    generated_materials = []
    seeded = []
    saved_bibles = []

    async def fake_plan(*args):
        entered.set()
        await release.wait()
        return (
            {"core_conflict": "模型旧规划", "protagonist": {"name": "模型角色"}},
            [{"volume": "模型卷", "chapters": [{"number": 1, "name": "模型章"}]}],
        )

    async def fake_materials(*args):
        generated_materials.append(args)

    async def fake_chapters(*args, **kwargs):
        return None

    async def fake_seed(*args, **kwargs):
        seeded.append(args)

    monkeypatch.setattr(task_manager, "TaskManager", FakeTaskManager)
    monkeypatch.setattr(background, "spawn", lambda coro, **kwargs: captured.append(coro))
    monkeypatch.setattr(sb, "_plan_from_brief", fake_plan)
    monkeypatch.setattr(sb, "_complete_craft_materials", fake_materials)
    monkeypatch.setattr(sb, "_save_story_bible", lambda *args: saved_bibles.append(args))
    monkeypatch.setattr(blueprint_service_addon, "complete_missing_chapters", fake_chapters)
    monkeypatch.setattr(blueprint_service, "sync_outline_from_blueprint", lambda *args: False)
    monkeypatch.setattr(analysis_engine, "ensure_analysis_engine_importable", lambda: None)
    monkeypatch.setattr(graph_seed, "seed_bible_to_graph", fake_seed)
    try:
        assert sb.spawn_post_bootstrap(story_id, 1, object(), bible=None, bp_volumes=[], length_type="long")
        job = asyncio.create_task(captured[0])
        await asyncio.wait_for(entered.wait(), timeout=2)
        with database.SessionLocal() as db:
            blueprint_service.save_story_blueprint(db, story_id, {
                "premise": "作者当前蓝图", "acts": [{"chapters": [{"number": 1, "name": "作者章"}]}],
            }, base_version=0)
            db.commit()
        release.set()
        await job
        with database.SessionLocal() as db:
            bp = blueprint_service.get_story_blueprint(db, story_id)
        assert bp["premise"] == "作者当前蓝图"
        assert generated_materials == []
        assert saved_bibles == []
        assert seeded == []
    finally:
        release.set()
        sb._INFLIGHT.discard(story_id)
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_optional_step_failure_completes_with_warnings(monkeypatch):
    """可选资产失败不该阻断自动开写：任务仍 completed，失败进 warnings。"""
    import app.models  # noqa: F401
    from app.core import analysis_engine, background, database
    from app.models.analysis_result import AnalysisResult
    from app.services import blueprint_service, blueprint_service_addon
    from app.services import story_bootstrap as sb
    from app.services import task_manager
    from src.services import graph_seed
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63008
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="可选步骤失败测试书"))
        db.add(AnalysisResult(
            story_id=story_id, analysis_type="story_bible", summary="圣经",
            payload='{"protagonist": {"name": "秦岚"}}', findings_count=0,
        ))
        db.flush()
        blueprint_service.save_story_blueprint(db, story_id, {
            "premise": "故事", "acts": [{
                "name": "第一卷", "volumes": [{
                    "name": "第一卷", "chapters": [{
                        "number": 1, "name": "首章", "summary": "章纲",
                    }],
                }],
            }],
        })
        db.commit()

    class FakeTaskManager:
        def __init__(self):
            self.completed = []
            self.failed = []

        def create_task(self, *args, **kwargs):
            return "bootstrap-optional-failure"

        def update_task(self, *args, **kwargs):
            pass

        def complete_task(self, task_id, result=None):
            self.completed.append(result)

        def fail_task(self, task_id, error):
            self.failed.append(error)

    fake_tm = FakeTaskManager()
    captured = []

    async def failing_materials(*args, **kwargs):
        raise RuntimeError("材料模型超时")

    async def fake_chapters(db, story_id, cfg, **kwargs):
        return blueprint_service.get_story_blueprint(db, story_id)

    async def fake_seed(*args, **kwargs):
        return True

    monkeypatch.setattr(task_manager, "TaskManager", lambda: fake_tm)
    monkeypatch.setattr(background, "spawn", lambda coro, **kwargs: captured.append(coro))
    monkeypatch.setattr(sb, "_complete_craft_materials", failing_materials)
    monkeypatch.setattr(blueprint_service_addon, "complete_missing_chapters", fake_chapters)
    monkeypatch.setattr(blueprint_service, "sync_outline_from_blueprint", lambda *args: False)
    monkeypatch.setattr(analysis_engine, "ensure_analysis_engine_importable", lambda: None)
    monkeypatch.setattr(graph_seed, "seed_bible_to_graph", fake_seed)
    try:
        assert sb.spawn_post_bootstrap(story_id, 1, object(), bible=None, bp_volumes=[], length_type="short")
        await captured[0]
        assert fake_tm.failed == [], "可选步骤失败不应把建书任务判死"
        assert len(fake_tm.completed) == 1
        warnings = fake_tm.completed[0]["warnings"]
        assert any("创作材料" in w for w in warnings)
    finally:
        sb._INFLIGHT.discard(story_id)
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_critical_blueprint_failure_still_fails_task(monkeypatch):
    """没有可用蓝图时仍必须失败——否则写作页会拿空规划去写第一章。"""
    import app.models  # noqa: F401
    from app.core import analysis_engine, background, database
    from app.services import blueprint_service, blueprint_service_addon
    from app.services import story_bootstrap as sb
    from app.services import task_manager
    from src.services import graph_seed
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63009
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="关键步骤失败测试书"))
        db.commit()

    class FakeTaskManager:
        def __init__(self):
            self.completed = []
            self.failed = []

        def create_task(self, *args, **kwargs):
            return "bootstrap-critical-failure"

        def update_task(self, *args, **kwargs):
            pass

        def complete_task(self, task_id, result=None):
            self.completed.append(result)

        def fail_task(self, task_id, error):
            self.failed.append(error)

    fake_tm = FakeTaskManager()
    captured = []

    async def empty_plan(*args, **kwargs):
        return {}, []

    async def failing_blueprint(*args, **kwargs):
        raise RuntimeError("蓝图模型不可用")

    async def fake_chapters(*args, **kwargs):
        return None

    monkeypatch.setattr(task_manager, "TaskManager", lambda: fake_tm)
    monkeypatch.setattr(background, "spawn", lambda coro, **kwargs: captured.append(coro))
    monkeypatch.setattr(sb, "_plan_from_brief", empty_plan)
    monkeypatch.setattr(blueprint_service, "generate_blueprint", failing_blueprint)
    monkeypatch.setattr(blueprint_service_addon, "complete_missing_chapters", fake_chapters)
    monkeypatch.setattr(blueprint_service, "sync_outline_from_blueprint", lambda *args: False)
    monkeypatch.setattr(analysis_engine, "ensure_analysis_engine_importable", lambda: None)
    monkeypatch.setattr(graph_seed, "seed_bible_to_graph", lambda *a, **k: True)
    try:
        assert sb.spawn_post_bootstrap(story_id, 1, object(), bible=None, bp_volumes=[], length_type="short")
        await captured[0]
        assert fake_tm.completed == []
        assert len(fake_tm.failed) == 1
        assert "完整蓝图" in fake_tm.failed[0]
    finally:
        sb._INFLIGHT.discard(story_id)
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_background_uses_persisted_plan_not_spawn_arguments(monkeypatch):
    """An already-saved plan is the source for craft docs, not stale closure data."""
    import app.models  # noqa: F401
    from app.core import analysis_engine, background, database
    from app.models.analysis_result import AnalysisResult
    from app.services import blueprint_service, blueprint_service_addon
    from app.services import story_bootstrap as sb
    from app.services import task_manager
    from src.services import graph_seed
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63006
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="持久规划来源测试书"))
        db.add(AnalysisResult(
            story_id=story_id, analysis_type="story_bible", summary="作者圣经",
            payload='{"protagonist": {"name": "作者角色"}}', findings_count=0,
        ))
        db.flush()
        blueprint_service.save_story_blueprint(db, story_id, {
            "premise": "作者故事", "acts": [{
                "name": "第一卷", "volumes": [{
                    "name": "第一卷", "chapters": [{
                        "number": 1, "name": "作者首章", "summary": "作者章纲",
                    }],
                }],
            }],
        })
        db.commit()

    class FakeTaskManager:
        def create_task(self, *args, **kwargs):
            return "bootstrap-persisted-source"

        def update_task(self, *args, **kwargs):
            pass

        def complete_task(self, *args, **kwargs):
            pass

        def fail_task(self, *args, **kwargs):
            pytest.fail("持久规划应能正常补全")

    captured = []
    inputs = []

    async def fake_materials(story_id, user_id, cfg, bible, outline, **kwargs):
        inputs.append((bible, outline))
        return True

    async def fake_chapters(db, story_id, cfg, **kwargs):
        return blueprint_service.get_story_blueprint(db, story_id)

    async def fake_seed(*args, **kwargs):
        return True

    monkeypatch.setattr(task_manager, "TaskManager", FakeTaskManager)
    monkeypatch.setattr(background, "spawn", lambda coro, **kwargs: captured.append(coro))
    monkeypatch.setattr(sb, "_complete_craft_materials", fake_materials)
    monkeypatch.setattr(blueprint_service_addon, "complete_missing_chapters", fake_chapters)
    monkeypatch.setattr(blueprint_service, "sync_outline_from_blueprint", lambda *args: False)
    monkeypatch.setattr(analysis_engine, "ensure_analysis_engine_importable", lambda: None)
    monkeypatch.setattr(graph_seed, "seed_bible_to_graph", fake_seed)
    try:
        assert sb.spawn_post_bootstrap(
            story_id, 1, object(),
            bible={"protagonist": {"name": "旧角色"}},
            bp_volumes=[{"volume": "旧卷", "chapters": [{"name": "旧章"}]}],
            length_type="long",
        )
        await captured[0]
        assert inputs[0][0]["protagonist"]["name"] == "作者角色"
        assert inputs[0][1][0]["chapters"][0]["name"] == "作者首章"

        # A second job is queued, then the author edits before its coroutine starts.
        assert sb.spawn_post_bootstrap(
            story_id, 1, object(), bible={"protagonist": {"name": "旧角色"}},
            bp_volumes=[{"volume": "旧卷", "chapters": [{"name": "旧章"}]}],
            length_type="long",
        )
        with database.SessionLocal() as db:
            blueprint_service.save_story_blueprint(
                db, story_id, {"premise": "作者刚改的新规划", "acts": []}, base_version=1,
            )
            db.commit()
        await captured[1]
        assert len(inputs) == 1, "排队后更新规划，不得继续用旧输入生成材料"
    finally:
        sb._INFLIGHT.discard(story_id)
        database.Base.metadata.drop_all(database.engine)
