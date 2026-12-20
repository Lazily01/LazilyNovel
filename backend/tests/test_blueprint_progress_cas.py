"""写章后蓝图进度同步与单章故事保存不能覆盖并发规划。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import app.models  # noqa: F401
from app.core import database
from app.exceptions import Conflict
from app.services import blueprint_service
from app.services.blueprint_service import _roll, _store
from shared.models.chapter import Chapter
from shared.models.story import Story


@pytest.fixture
def story_id():
    database.Base.metadata.create_all(database.engine)
    ident = 63111
    with database.SessionLocal() as db:
        db.add(Story(id=ident, user_id=1, title="蓝图同步测试书"))
        db.flush()
        blueprint_service.save_story_blueprint(db, ident, {
            "premise": "作者主线",
            "length_type": "long",
            "spec": {"total_chapters": 4},
            "foreshadowing": [{"seed": "旧钟", "status": "pending"}],
            "characters_state": [{"name": "阿青", "state": "未知"}],
            "acts": [{
                "name": "第一篇", "range": [1, 4],
                "volumes": [
                    {"name": "第一卷", "range": [1, 2], "chapters": []},
                    {"name": "第二卷", "range": [3, 4], "chapters": []},
                ],
            }],
        })
        db.add(Chapter(story_id=ident, chapter_number=1, title="开篇", novel_content="<p>阿青看见旧钟。</p>"))
        db.add(Chapter(story_id=ident, chapter_number=2, title="空占位", novel_content=""))
        db.commit()
    yield ident
    database.Base.metadata.drop_all(database.engine)


def test_post_commit_sync_is_idempotent_and_preserves_planned_status(story_id):
    first = blueprint_service.sync_blueprint_progress(story_id)
    assert first is not None
    assert first["progress"]["written_chapters"] == 1
    assert first["progress"]["latest_chapter"] == 1
    assert first["progress"]["current_volume"] == "第一卷"
    assert [len(v["chapters"]) for v in first["acts"][0]["volumes"]] == [2, 2]
    assert first["foreshadowing"][0]["status"] == "pending"
    assert first["characters_state"][0]["state"] == "未知"
    version = first["version"]

    second = blueprint_service.sync_blueprint_progress(story_id)
    assert second is not None and second["version"] == version
    with database.SessionLocal() as db:
        db.query(Chapter).filter_by(story_id=story_id, chapter_number=2).one().novel_content = "<p>第二章正文。</p>"
        db.commit()
    third = blueprint_service.sync_blueprint_progress(story_id)
    assert third is not None
    assert third["progress"]["written_chapters"] == 2
    assert third["progress"]["latest_chapter"] == 2
    assert third["version"] == version + 1


def test_roll_preserves_full_book_target_and_marks_unplanned_next_batch(story_id):
    with database.SessionLocal() as db:
        bp = blueprint_service.get_story_blueprint(db, story_id)
        bp["spec"]["total_chapters"] = 12
        blueprint_service.save_story_blueprint(db, story_id, bp, base_version=bp["version"])
        for number in (2, 3, 4):
            chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=number).one_or_none()
            if chapter is None:
                chapter = Chapter(story_id=story_id, chapter_number=number, title=f"第{number}章")
                db.add(chapter)
            chapter.novel_content = f"<p>第{number}章正文。</p>"
        db.commit()

    rolled = blueprint_service.sync_blueprint_progress(story_id)
    assert rolled is not None
    assert rolled["spec"]["total_chapters"] == 12
    assert rolled["spec"]["planned_chapters"] == 4
    assert rolled["progress"]["written_chapters"] == 4
    assert rolled["progress"]["next_entry"] == "待规划第5章"


def test_roll_does_not_suggest_chapter_beyond_full_book_target(story_id):
    with database.SessionLocal() as db:
        for number in (2, 3, 4):
            chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=number).one_or_none()
            if chapter is None:
                chapter = Chapter(story_id=story_id, chapter_number=number, title=f"第{number}章")
                db.add(chapter)
            chapter.novel_content = f"<p>第{number}章正文。</p>"
        db.commit()

    rolled = blueprint_service.sync_blueprint_progress(story_id)
    assert rolled is not None
    assert rolled["spec"]["total_chapters"] == 4
    assert rolled["progress"]["next_entry"] == "规划章节已写完，结局待核"


def test_sync_reloads_latest_blueprint_after_conflict(story_id, monkeypatch):
    original_save = _store.save_story_blueprint
    calls = 0

    def save_after_author_edit(db, ident, bp, *, base_version=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            with database.SessionLocal() as author_db:
                latest = blueprint_service.get_story_blueprint(author_db, ident)
                latest["premise"] = "作者刚修改的主线"
                original_save(author_db, ident, latest, base_version=latest["version"])
                author_db.commit()
            raise Conflict("模拟并发更新")
        return original_save(db, ident, bp, base_version=base_version)

    monkeypatch.setattr(_store, "save_story_blueprint", save_after_author_edit)
    # _roll 函数内部在调用时导入 _store.save_story_blueprint。
    rolled = _roll.sync_blueprint_progress(story_id)
    assert calls == 2
    assert rolled is not None and rolled["premise"] == "作者刚修改的主线"
    with database.SessionLocal() as db:
        latest = blueprint_service.get_story_blueprint(db, story_id)
    assert latest["premise"] == "作者刚修改的主线"
    assert latest["progress"]["written_chapters"] == 1


def test_single_chapter_story_rejects_stale_editor_and_preserves_other_fields(story_id):
    blueprint_service.sync_blueprint_progress(story_id)
    with database.SessionLocal() as db:
        seen = blueprint_service.get_story_blueprint(db, story_id)
        old_version = seen["version"]
    with database.SessionLocal() as db:
        latest = blueprint_service.get_story_blueprint(db, story_id)
        latest["premise"] = "作者新版主线"
        blueprint_service.save_story_blueprint(db, story_id, latest, base_version=old_version)
        db.commit()
    with database.SessionLocal() as db:
        with pytest.raises(Conflict):
            blueprint_service.save_chapter_story(db, story_id, 1, "过期的编辑", base_version=old_version)
        db.rollback()
    with database.SessionLocal() as db:
        latest = blueprint_service.get_story_blueprint(db, story_id)
        assert latest["premise"] == "作者新版主线"
        assert latest["acts"][0]["volumes"][0]["chapters"][0].get("story") in (None, "")
        current_version = latest["version"]
        assert blueprint_service.save_chapter_story(
            db, story_id, 1, "作者新编辑", base_version=current_version,
        ) == current_version + 1
        db.commit()
    with database.SessionLocal() as db:
        latest = blueprint_service.get_story_blueprint(db, story_id)
    assert latest["premise"] == "作者新版主线"
    assert latest["acts"][0]["volumes"][0]["chapters"][0]["story"] == "作者新编辑"


def test_manual_content_save_syncs_after_commit(story_id, monkeypatch):
    from app.core import background
    from app.routers.chapters import update_chapter_content
    from app.schemas.ai import ChapterContentIn

    with database.SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        chapter.novel_content = ""
        db.commit()

    def run_blueprint_only(coro, *, name=None):
        if name and name.startswith("blueprint-progress"):
            asyncio.run(coro)
        else:
            coro.close()

    monkeypatch.setattr(background, "spawn", run_blueprint_only)
    with database.SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        response = update_chapter_content(
            ChapterContentIn(novel_content="<p>刚提交的正文。</p>"), chapter, db,
            SimpleNamespace(id=0),
        )
    assert response["ok"] is True
    with database.SessionLocal() as db:
        bp = blueprint_service.get_story_blueprint(db, story_id)
    assert bp["progress"]["written_chapters"] == 1
    assert bp["progress"]["latest_chapter"] == 1


def test_failed_background_schedule_does_not_report_committed_content_as_failure(story_id, monkeypatch):
    from app.core import background
    from app.routers.chapters import update_chapter_content
    from app.schemas.ai import ChapterContentIn

    def fail_schedule(_coro, *, name=None):
        raise RuntimeError("后台调度不可用")

    monkeypatch.setattr(background, "spawn", fail_schedule)
    with database.SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        response = update_chapter_content(
            ChapterContentIn(
                novel_content="<p>正文已保存。</p>",
                base_version=chapter.content_version,
            ), chapter, db,
            SimpleNamespace(id=0),
        )
    assert response["ok"] is True
    with database.SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
    assert chapter.novel_content == "<p>正文已保存。</p>"


def test_replace_and_revision_restore_schedule_after_committed_content(story_id, monkeypatch):
    from app.models.chapter_revision import ChapterRevision
    from app.routers import chapters as routes
    from app.schemas.chapter import ChapterReplaceIn

    saved: list[str] = []
    synced: list[tuple[int, int, str]] = []

    def capture_committed_content(ident):
        assert ident == story_id
        with database.SessionLocal() as check_db:
            chapter = check_db.query(Chapter).filter_by(story_id=ident, chapter_number=1).one()
            saved.append(chapter.novel_content or "")

    monkeypatch.setattr(routes, "_schedule_blueprint_progress", capture_committed_content)
    def capture_facts(ident, chapter_number):
        with database.SessionLocal() as check_db:
            chapter = check_db.query(Chapter).filter_by(
                story_id=ident, chapter_number=chapter_number,
            ).one()
            synced.append((ident, chapter_number, chapter.novel_content))

    monkeypatch.setattr(routes, "_schedule_chapter_facts", capture_facts)
    with database.SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        restored = ChapterRevision(chapter_id=chapter.id, novel_content="<p>历史正文。</p>", word_count=5)
        db.add(restored)
        db.commit()
        revision_id = restored.id
        chapter_id = chapter.id

    with database.SessionLocal() as db:
        story = db.get(Story, story_id)
        routes.replace_story_chapters(
            ChapterReplaceIn(q="旧钟", replacement="新钟", mode="all"), story, db,
        )
    assert saved == ["<p>阿青看见新钟。</p>"]

    with database.SessionLocal() as db:
        chapter = db.get(Chapter, chapter_id)
        routes.restore_revision(revision_id, chapter, db)
    assert saved == ["<p>阿青看见新钟。</p>", "<p>历史正文。</p>"]
    assert synced == [(story_id, 1, text) for text in saved]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["create", "append", "rewrite"])
async def test_direct_writing_tools_schedule_facts_only_after_commit(story_id, monkeypatch, mode):
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from app.services.conversation_tools import _ConvDeps
    from app.services.conversation_tools.writing import _commit
    from app.services.conversation_tools.writing.tool_append import append_to_chapter
    from app.services.conversation_tools.writing.tool_create import create_chapter
    from app.services.conversation_tools.writing.tool_rewrite import rewrite_chapter

    scheduled: list[str] = []

    def capture(coro, *, name=None):
        with database.SessionLocal() as check_db:
            chapter_number = 3 if mode == "create" else 1
            chapter = check_db.query(Chapter).filter_by(
                story_id=story_id, chapter_number=chapter_number,
            ).one()
            assert chapter.novel_content and "新增内容" in chapter.novel_content
        scheduled.append(name)
        coro.close()

    monkeypatch.setattr(_commit, "spawn", capture)
    ctx = RunContext(
        deps=_ConvDeps(story_id=story_id, user_id=1, auto_sync=True),
        model=TestModel(), usage=RunUsage(),
    )
    if mode == "create":
        result = await create_chapter(ctx, "第三章", "新增内容")
    elif mode == "append":
        result = await append_to_chapter(ctx, 1, "新增内容")
    else:
        with database.SessionLocal() as db:
            chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
            ctx.deps.chapter_read_receipts[(story_id, 1)] = (chapter.id, chapter.content_version)
            version = chapter.content_version
        result = await rewrite_chapter(ctx, 1, "新增内容", base_version=version)
    assert "第" in result
    assert scheduled == [f"sync-written-{mode}-{3 if mode == 'create' else 1}"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["create", "append", "rewrite"])
async def test_direct_writing_tools_keep_success_when_fact_schedule_fails(story_id, monkeypatch, mode):
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from app.services.conversation_tools import _ConvDeps
    from app.services.conversation_tools.writing import tool_append, tool_create, tool_rewrite

    def fail_schedule(*_args, **_kwargs):
        raise RuntimeError("后台事实调度不可用")

    module = {"create": tool_create, "append": tool_append, "rewrite": tool_rewrite}[mode]
    monkeypatch.setattr(module, "_after_write_sync", fail_schedule)
    ctx = RunContext(
        deps=_ConvDeps(story_id=story_id, user_id=1, auto_sync=True),
        model=TestModel(), usage=RunUsage(),
    )
    if mode == "create":
        result = await tool_create.create_chapter(ctx, "第三章", "新增内容")
    elif mode == "append":
        result = await tool_append.append_to_chapter(ctx, 1, "新增内容")
    else:
        with database.SessionLocal() as db:
            chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
            ctx.deps.chapter_read_receipts[(story_id, 1)] = (chapter.id, chapter.content_version)
            version = chapter.content_version
        result = await tool_rewrite.rewrite_chapter(ctx, 1, "新增内容", base_version=version)
    assert "第" in result
    with database.SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(
            story_id=story_id, chapter_number=3 if mode == "create" else 1,
        ).one()
    assert "新增内容" in (chapter.novel_content or "")
