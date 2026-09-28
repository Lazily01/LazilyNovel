"""伏笔规划与正文事实不能混淆。"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.services.foreshadow_sync import (
    _names_match,
    reconcile_with_blueprint,
    sync_status_to_blueprint,
)
from app.services.blueprint_service import roll_blueprint


def test_names_match():
    """名称互相包含即匹配（去标点空白）；短串要求全等防误匹配。"""
    assert _names_match("根龙对桂花的心思", "根龙对桂花的心思尚未揭示")
    assert _names_match("许三观要娶亲！", "根龙说许三观要娶亲这事")
    assert _names_match("玉佩", "玉佩")       # 短串全等
    assert not _names_match("玉佩", "玉佩项链的来历")  # 短串不包含
    assert not _names_match("", "玉佩")
    assert not _names_match("玉佩", None)


def test_blueprint_resolved_without_payoff_evidence_does_not_close_graph_fact(monkeypatch):
    """蓝图的 resolved 可能来自计划章号，不能冒充正文已回收。"""
    import app.services.foreshadow_sync as module

    monkeypatch.setattr(
        module, "load_blueprint_foreshadowing",
        lambda _story_id: [{"seed": "根龙对桂花的心思", "status": "resolved"}],
        raising=False,
    )
    items = [
        {"uuid": "a", "name": "根龙对桂花的心思", "latest_status": "pending",
         "attributes": {"status": "pending"}},
        {"uuid": "b", "name": "无关伏笔", "latest_status": "pending",
         "attributes": {"status": "pending"}},
        {"uuid": "c", "name": "已收过的", "latest_status": "paid_off",
         "attributes": {"status": "paid_off"}},
    ]
    result = reconcile_with_blueprint(1, items)
    assert result[0]["latest_status"] == "pending"
    assert result[0]["attributes"]["status"] == "pending"
    assert result[1]["latest_status"] == "pending"   # 蓝图没提的不动
    assert result[2]["latest_status"] == "paid_off"  # 抽取/作者明确确认的已收保持


def test_blueprint_payoff_plan_never_closes_graph_fact_at_any_slice(monkeypatch):
    import app.services.foreshadow_sync as module

    monkeypatch.setattr(
        module, "load_blueprint_foreshadowing",
        lambda _story_id: [
            {"seed": "车站时钟停摆的设定", "status": "resolved", "payoff_chapter": 4},
        ],
        raising=False,
    )
    def read(cutoff):
        items = [{
            "name": "车站时钟停摆的设定", "latest_status": "pending",
            "attributes": {"status": "pending"},
        }]
        return reconcile_with_blueprint(1, items, chapter_end=cutoff)[0]["latest_status"]

    assert read(3) == "pending"
    assert read(4) == "pending"
    assert read(None) == "pending"


def test_roll_does_not_turn_planned_chapters_into_written_foreshadowing_facts():
    class FakeQuery:
        def filter(self, *_args):
            return self

        def order_by(self, *_args):
            return self

        def all(self):
            return [SimpleNamespace(chapter_number=2, novel_content="<p>主角乘车离开小镇。</p>", title="第二章")]

    class FakeDb:
        def query(self, *_args):
            return FakeQuery()

    blueprint = {
        "foreshadowing": [
            {"seed": "密信", "setup_chapter": 1, "payoff_chapter": 2, "status": "pending"},
            {"seed": "作者已确认的线索", "setup_chapter": 1, "payoff_chapter": 4, "status": "resolved"},
        ],
    }
    rolled = roll_blueprint(FakeDb(), 1, blueprint)
    assert rolled["progress"]["latest_chapter"] == 2
    assert [f["status"] for f in rolled["foreshadowing"]] == ["pending", "resolved"]


@pytest.mark.parametrize(
    ("start_status", "graph_status", "expected_status"),
    [("pending", "paid_off", "resolved"), ("resolved", "pending", "live")],
)
def test_manual_graph_status_sync_uses_blueprint_version(
    monkeypatch, start_status, graph_status, expected_status,
):
    import app.services.blueprint_service as blueprint_service
    import shared.database as database

    captured = {}

    class FakeDb:
        def commit(self):
            captured["committed"] = True

        def close(self):
            pass

    monkeypatch.setattr(database, "SessionLocal", FakeDb)
    monkeypatch.setattr(
        blueprint_service, "get_story_blueprint",
        lambda _db, _story_id: {
            "version": 7,
            "foreshadowing": [{"seed": "车站时钟停摆", "status": start_status}],
        },
    )

    def update(_db, _story_id, blueprint, *, base_version):
        captured["base_version"] = base_version
        captured["status"] = blueprint["foreshadowing"][0]["status"]

    monkeypatch.setattr(blueprint_service, "update_story_blueprint_inplace", update)
    assert sync_status_to_blueprint(1, "车站时钟停摆", graph_status) is True
    assert captured == {"base_version": 7, "status": expected_status, "committed": True}


def test_manual_graph_status_reports_partial_sync_on_blueprint_conflict(monkeypatch):
    import app.services.blueprint_service as blueprint_service
    import shared.database as database

    from app.exceptions import Conflict

    class FakeDb:
        def close(self):
            pass

    monkeypatch.setattr(database, "SessionLocal", FakeDb)
    monkeypatch.setattr(
        blueprint_service, "get_story_blueprint",
        lambda _db, _story_id: {
            "version": 7,
            "foreshadowing": [{"seed": "车站时钟停摆", "status": "pending"}],
        },
    )

    def conflicting_update(_db, _story_id, _blueprint, *, base_version):
        assert base_version == 7
        raise Conflict("蓝图已更新", detail={"current_version": 8})

    monkeypatch.setattr(blueprint_service, "update_story_blueprint_inplace", conflicting_update)
    with pytest.raises(Conflict) as raised:
        sync_status_to_blueprint(1, "车站时钟停摆", "paid_off")
    assert raised.value.detail["partial_sync"] is True
    assert raised.value.detail["graph_status_saved"] is True
    assert raised.value.detail["current_version"] == 8
    assert "刷新" in raised.value.message


@pytest.mark.asyncio
async def test_manual_status_keeps_graph_override_when_blueprint_conflicts(monkeypatch):
    from app.core.analysis_engine import ensure_analysis_engine_importable
    from app.exceptions import Conflict
    from app.services import foreshadow_sync, memory_facts

    ensure_analysis_engine_importable()
    from src.db import entity_override_store
    from src.services import entity_aggregator

    saved = []

    async def save_override(**kwargs):
        saved.append(kwargs)

    def conflicting_sync(*_args):
        raise Conflict(
            "伏笔事实状态已保存，但蓝图同时被修改；请刷新蓝图后核对并重试",
            detail={"partial_sync": True, "graph_status_saved": True},
        )

    monkeypatch.setattr(entity_override_store, "save_override", save_override)
    monkeypatch.setattr(entity_aggregator, "invalidate_cache", lambda _id: None)
    monkeypatch.setattr(foreshadow_sync, "sync_status_to_blueprint", conflicting_sync)

    with pytest.raises(Conflict) as raised:
        await memory_facts.set_foreshadowing_status_manual(1, "车站时钟停摆", "paid_off")
    assert saved[0]["override_json"] == {"status": "paid_off"}
    assert raised.value.detail["partial_sync"] is True


def test_stale_blueprint_status_write_cannot_erase_author_edit():
    import app.models  # noqa: F401
    from app.core import database
    from app.exceptions import Conflict
    from app.services import blueprint_service
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63022
    try:
        with database.SessionLocal() as db:
            db.add(Story(id=story_id, user_id=1, title="伏笔并发保护测试书"))
            db.flush()
            blueprint_service.save_story_blueprint(db, story_id, {
                "premise": "旧主线",
                "foreshadowing": [{"seed": "车站时钟停摆", "status": "pending"}],
            })
            db.commit()

        with database.SessionLocal() as db:
            stale = blueprint_service.get_story_blueprint(db, story_id)
            stale["foreshadowing"][0]["status"] = "resolved"

        with database.SessionLocal() as db:
            blueprint_service.save_story_blueprint(db, story_id, {
                "premise": "作者新主线",
                "foreshadowing": [{"seed": "车站时钟停摆", "status": "pending"}],
            }, base_version=1)
            db.commit()

        with database.SessionLocal() as db:
            with pytest.raises(Conflict):
                blueprint_service.update_story_blueprint_inplace(
                    db, story_id, stale, base_version=1,
                )
            db.rollback()
            current = blueprint_service.get_story_blueprint(db, story_id)
            assert current["premise"] == "作者新主线"
            assert current["foreshadowing"][0]["status"] == "pending"
    finally:
        database.Base.metadata.drop_all(database.engine)


def test_blueprint_roll_rejects_author_edit_committed_after_snapshot(monkeypatch):
    import app.models  # noqa: F401
    import importlib

    from app.core import database
    from app.exceptions import Conflict
    from app.services import blueprint_service
    from shared.models.story import Story

    route = importlib.import_module("app.routers.stories.blueprint")
    database.Base.metadata.create_all(database.engine)
    story_id = 63023
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="蓝图滚动并发测试书"))
        db.flush()
        blueprint_service.save_story_blueprint(db, story_id, {
            "premise": "旧主线",
            "foreshadowing": [{"seed": "车站时钟停摆", "status": "pending"}],
        })
        db.commit()

    original_roll = blueprint_service.roll_blueprint

    def roll_then_author_save(db, current_story_id, snapshot):
        rolled = original_roll(db, current_story_id, snapshot)
        author_blueprint = deepcopy(rolled)
        author_blueprint["premise"] = "作者刚改的新主线"
        blueprint_service.save_story_blueprint(
            db, current_story_id, author_blueprint, base_version=snapshot["version"],
        )
        db.commit()
        return rolled

    monkeypatch.setattr(blueprint_service, "roll_blueprint", roll_then_author_save)
    try:
        with database.SessionLocal() as db:
            with pytest.raises(Conflict):
                route.roll_blueprint_progress(story=SimpleNamespace(id=story_id), db=db)
            db.rollback()
            current = blueprint_service.get_story_blueprint(db, story_id)
            assert current["premise"] == "作者刚改的新主线"
    finally:
        database.Base.metadata.drop_all(database.engine)
