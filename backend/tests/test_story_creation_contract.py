"""一句话建书的目标章数、草稿事务和重试边界。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest


@pytest.mark.asyncio
async def test_wizard_target_is_not_confused_with_initial_outline(monkeypatch):
    import app.models  # noqa: F401
    from app.core import database
    from app.exceptions import Conflict
    from app.models.story_draft import StoryDraft
    from app.routers import ai
    from app.services import story_bootstrap
    from app.services import task_manager
    from app.services.blueprint_service import get_story_blueprint
    from app.services.story_service import get_story_bible
    from shared.models.story import Story
    from shared.models.user import User

    outline = [{"volume": "第一卷", "goal": "秦岚查明旧站遗票与哥哥失踪的关系", "chapters": [
        {"name": f"第{i}章", "summary": f"本章推动冲突阶段{i}"} for i in range(1, 11)
    ]}]
    spawned = []
    def queue(*args, **kwargs):
        spawned.append(args[0])
        return "test-task"

    monkeypatch.setattr(
        story_bootstrap, "spawn_post_bootstrap", queue,
    )
    monkeypatch.setattr(
        task_manager.TaskManager, "list_tasks",
        lambda self, *args, **kwargs: [SimpleNamespace(
            metadata={"story_id": spawned[0]}, status=task_manager.TaskStatus.PENDING,
            task_id="test-task",
        )] if spawned else [],
    )
    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            user = User(username="creation-contract", password_hash="test")
            db.add(user)
            db.flush()
            draft = StoryDraft(
                user_id=user.id, kind="gen_wizard", title="千章目标",
                payload=json.dumps({
                    "prompt": "一座旧站的谜团",
                    "outline": {"title": "千章目标", "outline": outline},
                }, ensure_ascii=False),
            )
            db.add(draft)
            db.commit()
            user_id, draft_id = user.id, draft.id

        payload = ai.ApplyOutlineIn(
            title="千章目标", genre="悬疑", length="长篇", outline=outline,
            bible={"total_chapters": 1000, "platform": "番茄"}, draft_id=draft_id,
        )
        with database.SessionLocal() as db:
            first = await ai.apply_outline(payload, cfg=object(), db=db, user=db.get(User, user_id))
        with database.SessionLocal() as db:
            second = await ai.apply_outline(payload, cfg=object(), db=db, user=db.get(User, user_id))
        with database.SessionLocal() as db:
            changed = payload.model_copy(update={"bible": {"total_chapters": 1001}})
            with pytest.raises(Conflict):
                await ai.apply_outline(changed, cfg=object(), db=db, user=db.get(User, user_id))
        with database.SessionLocal() as db:
            stories = db.query(Story).filter(Story.user_id == user_id).all()
            draft = db.get(StoryDraft, draft_id)
            bp = get_story_blueprint(db, first["story_id"])
            bible = get_story_bible(db, first["story_id"])

        assert first == second == {
            "story_id": stories[0].id, "chapter_count": 1,
            "planning_status": "pending", "planning_task_id": "test-task",
        }
        assert len(stories) == 1
        assert spawned == [stories[0].id]
        assert (draft.status, draft.story_id) == ("created", stories[0].id)
        assert bible["total_chapters"] == 1000
        assert bp["spec"]["total_chapters"] == 1000
        assert bp["spec"]["planned_chapters"] == 10
        assert bp["spec"]["genre"] == stories[0].genre == "悬疑"
    finally:
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_failed_bootstrap_registration_reports_existing_book_and_retry_does_not_duplicate(monkeypatch):
    import app.models  # noqa: F401
    from app.core import database
    from app.models.story_draft import StoryDraft
    from app.routers import ai
    from app.services import story_bootstrap, task_manager
    from shared.models.story import Story
    from shared.models.user import User

    outline = [{"volume": "第一卷", "chapters": [{"name": "开场", "summary": "事件发生"}]}]
    attempts = []

    def queue(*args, **kwargs):
        attempts.append(args[0])
        if len(attempts) == 1:
            raise OSError("任务目录不可写")
        return "retry-task"

    monkeypatch.setattr(story_bootstrap, "spawn_post_bootstrap", queue)
    monkeypatch.setattr(task_manager.TaskManager, "list_tasks", lambda self, *args, **kwargs: [])
    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            user = User(username="bootstrap-retry", password_hash="test")
            db.add(user)
            db.flush()
            draft = StoryDraft(
                user_id=user.id, kind="gen_wizard", title="重试书",
                payload=json.dumps({
                    "prompt": "一座旧站", "outline": {"title": "重试书", "outline": outline},
                }, ensure_ascii=False),
            )
            db.add(draft)
            db.commit()
            user_id, draft_id = user.id, draft.id

        payload = ai.ApplyOutlineIn(title="重试书", outline=outline, draft_id=draft_id)
        with database.SessionLocal() as db:
            first = await ai.apply_outline(payload, cfg=object(), db=db, user=db.get(User, user_id))
        with database.SessionLocal() as db:
            second = await ai.apply_outline(payload, cfg=object(), db=db, user=db.get(User, user_id))
            assert db.query(Story).filter(Story.user_id == user_id).count() == 1
            assert db.get(StoryDraft, draft_id).status == "created"

        assert first["story_id"] == second["story_id"]
        assert first["planning_status"] == "failed"
        assert first["planning_task_id"] is None
        assert second["planning_status"] == "pending"
        assert second["planning_task_id"] == "retry-task"
        assert attempts == [first["story_id"], first["story_id"]]
    finally:
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
@pytest.mark.parametrize("count,empty_summary,goal", [
    (10, True, "追查旧站谜团"), (10, False, ""),
])
async def test_long_wizard_requires_usable_initial_chapters(count, empty_summary, goal):
    from app.exceptions import BadRequest
    from app.routers.ai import ApplyOutlineIn, apply_outline

    chapters = [
        {"name": f"第{i}章", "summary": "" if empty_summary and i == 3 else "推进冲突"}
        for i in range(1, count + 1)
    ]
    payload = ApplyOutlineIn(
        title="长篇首批", length="长篇",
        outline=[{"volume": "第一卷", "goal": goal, "chapters": chapters}],
        bible={"total_chapters": 1000},
    )
    with pytest.raises(BadRequest):
        await apply_outline(payload, cfg=object(), db=object(), user=SimpleNamespace(id=1))


@pytest.mark.asyncio
async def test_short_initial_skeleton_is_accepted_and_left_to_background(monkeypatch):
    """规划模型只给 6 章可用章纲时不再拒建，交给后台补到 total_chapters。"""
    from app.routers import ai

    async def fake_create(*_args, **_kwargs):
        return SimpleNamespace(id=7, length_type="long"), [{"volume": "第一卷", "chapters": []}]

    def fake_spawn(*_args, **_kwargs):
        return "task-bootstrap"

    monkeypatch.setattr("app.services.story_bootstrap.create_story_from_outline", fake_create)
    monkeypatch.setattr("app.services.story_bootstrap.spawn_post_bootstrap", fake_spawn)

    class _Query:
        def filter(self, *_args, **_kwargs):
            return self

        def count(self):
            return 1

    fake_db = SimpleNamespace(query=lambda *_a, **_k: _Query(), commit=lambda: None, rollback=lambda: None)
    payload = ai.ApplyOutlineIn(
        title="短骨架", length="长篇", total_chapters=12,
        outline=[{"volume": "第一卷", "goal": "追查旧站谜团", "chapters": [
            {"name": f"第{i}章", "summary": "推进冲突"} for i in range(1, 7)
        ]}],
        bible={},
    )
    result = await ai.apply_outline(payload, cfg=object(), db=fake_db, user=SimpleNamespace(id=1))
    assert result["story_id"] == 7
    assert result["planning_status"] == "pending"
    assert result["planning_task_id"] == "task-bootstrap"


@pytest.mark.asyncio
@pytest.mark.parametrize("outline,bible", [
    ([{"volume": "第一卷", "chapters": []}], {}),
    ([{"volume": "第一卷", "chapters": [{"name": "第一章"}] }], {"total_chapters": 0}),
    ([{"volume": "第一卷", "chapters": [{"name": "第一章"}, {"name": "第二章"}]}], {"total_chapters": 1}),
    (["not a volume"], {}),
])
async def test_invalid_plans_are_rejected_before_story_insert(outline, bible):
    import app.models  # noqa: F401
    from app.core import database
    from app.exceptions import BadRequest
    from app.services.story_bootstrap import create_story_from_outline
    from shared.models.story import Story
    from shared.models.user import User

    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            user = User(username="invalid-plan", password_hash="test")
            db.add(user)
            db.commit()
            with pytest.raises(BadRequest):
                await create_story_from_outline(
                    db, user, title="无效规划", outline_vols=outline, bible=bible,
                )
            assert db.query(Story).count() == 0
    finally:
        database.Base.metadata.drop_all(database.engine)


def test_blueprint_with_only_an_act_line_is_not_a_finished_plan():
    from app.services.story_bootstrap import _blueprint_has_chapters

    assert not _blueprint_has_chapters({"acts": [{"line": "主角找回失物", "volumes": []}]})
    assert _blueprint_has_chapters({
        "acts": [{"volumes": [{"chapters": [{"number": 1, "name": "第一章"}]}]}],
    })


@pytest.mark.asyncio
async def test_direct_workspace_plan_without_chapters_is_not_treated_as_complete(monkeypatch):
    from app.services import story_bootstrap, text_model

    async def fake_stream(*args, **kwargs):
        yield json.dumps({
            "bible": {"core_conflict": "一段有方向但没章纲的策划"},
            "outline": [{"volume": "第一卷", "chapters": []}],
        }, ensure_ascii=False)

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    bible, volumes = await story_bootstrap._plan_from_brief("直建书", object())
    assert (bible, volumes) == ({}, [])


@pytest.mark.asyncio
async def test_direct_long_workspace_plan_needs_ten_usable_chapters(monkeypatch):
    from app.services import story_bootstrap, text_model

    async def fake_stream(*args, **kwargs):
        yield json.dumps({
            "bible": {"core_conflict": "旧站谜团"},
            "outline": [{"volume": "第一卷", "chapters": [
                {"name": f"第{i}章", "summary": "推进冲突"} for i in range(1, 9)
            ]}],
        }, ensure_ascii=False)

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    assert await story_bootstrap._plan_from_brief("篇幅：长篇", object()) == ({}, [])
