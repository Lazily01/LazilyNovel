"""后台多章连写（batch_write）任务服务与 apply_outline 集成测试。"""
from __future__ import annotations

import json
import pytest


@pytest.mark.asyncio
async def test_spawn_batch_write_updates_progress_and_deduplicates(monkeypatch, tmp_path):
    from app.services import batch_write, task_manager

    monkeypatch.setattr(task_manager, "TASKS_DIR", tmp_path)
    tm = task_manager.TaskManager()

    async def fake_stream(deps, target, *, count=None):
        assert isinstance(target, int)
        assert target == 2
        assert count is None
        assert "写到第2章" in deps.user_message
        yield {
            "type": "tool_start",
            "name": "write_chapter",
            "args": json.dumps({"chapter_number": 1}),
        }
        if deps.progress:
            deps.progress("正在生成第1章节拍卡…")
        yield {"type": "tool_result", "name": "write_chapter", "failed": False, "content": "第1章完成"}
        yield {
            "type": "tool_start",
            "name": "write_chapter",
            "args": json.dumps({"chapter_number": 2}),
        }
        yield {"type": "tool_result", "name": "write_chapter", "failed": False, "content": "第2章完成"}

    monkeypatch.setattr(batch_write, "stream_write_through", fake_stream)
    monkeypatch.setattr(batch_write, "_story_unit", lambda story_id: "章")
    monkeypatch.setattr(batch_write, "_chapter_state_map", lambda story_id, max_chapter=1: {1: "written", 2: "written"})

    spawned_tasks = []
    real_spawn = batch_write.spawn

    def track_spawn(coro, *, name=None):
        t = real_spawn(coro, name=name)
        spawned_tasks.append(t)
        return t

    monkeypatch.setattr(batch_write, "spawn", track_spawn)

    task_id = batch_write.spawn_batch_write_chapters(
        story_id=42,
        user_id="1",
        title="双章测试",
        count=2,
        cfg=object(),
    )
    assert task_id is not None

    # 幂等去重：活跃期内再次请求应复用同一个 task_id
    duplicate_id = batch_write.spawn_batch_write_chapters(
        story_id=42,
        user_id="1",
        title="双章测试",
        count=2,
        cfg=object(),
    )
    assert duplicate_id == task_id
    assert len(spawned_tasks) == 1

    await spawned_tasks[0]
    task = tm.get_task(task_id)
    assert task is not None
    assert task.status == task_manager.TaskStatus.COMPLETED
    assert task.progress == 100
    assert task.result == {
        "story_id": 42,
        "written_chapters": [1, 2],
        "target_count": 2,
        "unit": "章",
    }


@pytest.mark.asyncio
async def test_apply_outline_spawns_batch_write_only_when_requested(monkeypatch):
    import app.models  # noqa: F401
    from app.core import database
    from app.routers import ai
    from app.services import batch_write, story_bootstrap, task_manager
    import app.deps as deps_mod
    from shared.models.user import User

    monkeypatch.setattr(story_bootstrap, "spawn_post_bootstrap", lambda *a, **kw: "boot-1")
    monkeypatch.setattr(
        task_manager.TaskManager,
        "list_tasks",
        lambda self, *a, **kw: [],
    )
    spawn_calls = []

    def fake_spawn_batch(**kwargs):
        spawn_calls.append(kwargs)
        return "bw-task-1"

    monkeypatch.setattr(batch_write, "spawn_batch_write_chapters", fake_spawn_batch)
    monkeypatch.setattr(deps_mod, "get_text_config_for_task", lambda *a, **kw: object())
    monkeypatch.setattr(deps_mod, "build_task_config_map", lambda *a, **kw: {})

    outline = [{"volume": "第一卷", "chapters": [{"name": "第一章", "summary": "开场冲突"}]}]
    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            user = User(username="batch-write-tester", password_hash="test")
            db.add(user)
            db.commit()
            user_id = user.id

        # 0 章仅建书：不应返回 batch_write_task_id，保持既有契约字段
        with database.SessionLocal() as db:
            res_zero = await ai.apply_outline(
                ai.ApplyOutlineIn(title="仅建书", outline=outline, auto_write_chapters=0),
                cfg=object(),
                db=db,
                user=db.get(User, user_id),
            )
        assert "batch_write_task_id" not in res_zero
        assert spawn_calls == []

        # auto_write_chapters=2：派生后台连写任务并带上规划 wait_task_id
        with database.SessionLocal() as db:
            res_batch = await ai.apply_outline(
                ai.ApplyOutlineIn(title="连写两章", outline=outline, auto_write_chapters=2),
                cfg=object(),
                db=db,
                user=db.get(User, user_id),
            )
        assert res_batch["batch_write_task_id"] == "bw-task-1"
        assert len(spawn_calls) == 1
        assert spawn_calls[0]["count"] == 2
        assert spawn_calls[0]["wait_task_id"] == "boot-1"
    finally:
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_batch_write_runs_real_write_through_with_int_target_and_str_user_id(monkeypatch, tmp_path):
    """回归：batch_write 必须向 stream_write_through 传 int 目标，且 TaskManager 归属为 str(user_id)。"""
    import app.models  # noqa: F401
    from app.core import database
    from app.services import batch_write, task_manager
    from app.services.conversation_tools import write_through
    from shared.models.chapter import Chapter
    from shared.models.story import Story, Volume

    monkeypatch.setattr(task_manager, "TASKS_DIR", tmp_path)
    tm = task_manager.TaskManager()

    database.Base.metadata.create_all(database.engine)
    try:
        with database.SessionLocal() as db:
            story = Story(
                user_id=1,
                title="停电电台",
                plots=[{"id": "1", "parentId": None, "order": 0, "text": "第一章：广播突然恢复"}],
            )
            db.add(story)
            db.flush()
            vol = Volume(user_id=1, story_id=story.id, volume_number=1, title="第一卷")
            db.add(vol)
            db.flush()
            db.add(Chapter(
                user_id=1, story_id=story.id, volume_id=vol.id, chapter_number=1,
                title="停电首夜", novel_content="", content_source="manual",
            ))
            db.commit()
            story_id = story.id

        seen_deps = []

        async def fake_write_chapter(ctx, chapter_number):
            seen_deps.append(ctx.deps)
            with database.SessionLocal() as db:
                ch = db.query(Chapter).filter(
                    Chapter.story_id == story_id,
                    Chapter.chapter_number == chapter_number,
                ).one()
                ch.novel_content = "<p>电台电流滋滋作响，她把耳机按回耳廓。</p>"
                ch.content_source = "chat"
                db.commit()
            return f"已写完第{chapter_number}章"

        monkeypatch.setattr(write_through, "write_chapter", fake_write_chapter)

        spawned_tasks = []
        real_spawn = batch_write.spawn

        def track_spawn(coro, *, name=None):
            t = real_spawn(coro, name=name)
            spawned_tasks.append(t)
            return t

        monkeypatch.setattr(batch_write, "spawn", track_spawn)

        task_id = batch_write.spawn_batch_write_chapters(
            story_id=story_id,
            user_id=1,
            title="停电电台",
            count=1,
            cfg=object(),
        )
        assert task_id is not None
        await spawned_tasks[0]

        task = tm.get_task(task_id)
        assert task is not None
        assert task.status == task_manager.TaskStatus.COMPLETED
        assert task.user_id == "1"
        assert task.result == {
            "story_id": story_id,
            "written_chapters": [1],
            "target_count": 1,
            "unit": "章",
        }
        assert len(seen_deps) == 1
        assert seen_deps[0].user_id == 1
        assert seen_deps[0].wait_for_fact_sync is False
        assert seen_deps[0].resume_fact_catchup is True
    finally:
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_batch_write_fails_cleanly_when_resume_fact_sync_incomplete(monkeypatch, tmp_path):
    """续跑补抽失败时，batch_write 必须标为失败并保留真实原因，不能误报缺章纲。"""
    from app.services import batch_write, task_manager

    monkeypatch.setattr(task_manager, "TASKS_DIR", tmp_path)
    tm = task_manager.TaskManager()

    async def fake_stream(deps, target, *, count=None):
        assert deps.resume_fact_catchup is True
        yield {
            "type": "delta",
            "text": "第1章正文已存在，但事实同步尚未完成（抽取超时）；为避免续章记忆漂移，本批未继续。",
        }

    monkeypatch.setattr(batch_write, "stream_write_through", fake_stream)
    monkeypatch.setattr(batch_write, "_story_unit", lambda story_id: "章")
    monkeypatch.setattr(
        batch_write,
        "_chapter_state_map",
        lambda story_id, max_chapter=1: {1: "written", 2: "planned"},
    )

    spawned_tasks = []
    real_spawn = batch_write.spawn

    def track_spawn(coro, *, name=None):
        t = real_spawn(coro, name=name)
        spawned_tasks.append(t)
        return t

    monkeypatch.setattr(batch_write, "spawn", track_spawn)

    task_id = batch_write.spawn_batch_write_chapters(
        story_id=99,
        user_id="1",
        title="续跑测试",
        count=2,
        cfg=object(),
    )
    assert task_id is not None
    await spawned_tasks[0]

    task = tm.get_task(task_id)
    assert task is not None
    assert task.status == task_manager.TaskStatus.FAILED
    assert "事实同步尚未完成" in (task.error or task.message or "")
    assert "缺少可执行章纲" not in (task.message or "")
