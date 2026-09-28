"""原始作者规则贯通建书与旧草稿兜底，不碰真实作品数据库。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.mark.asyncio
async def test_create_story_persists_original_prompt_in_bible_json(monkeypatch):
    from app.models.analysis_result import AnalysisResult
    from app.services import blueprint_service, craft_material_generator
    from app.services.story_bootstrap import create_story_from_outline
    from shared.models.story import Story, Volume

    class FakeDB:
        added: list[object] = []

        def add(self, row):
            self.added.append(row)

        def flush(self):
            for row in self.added:
                if isinstance(row, Story):
                    row.id = 901
                elif isinstance(row, Volume):
                    row.id = 902

        def commit(self):
            pass

    monkeypatch.setattr(blueprint_service, "blueprint_from_materials", lambda *_args, **_kw: {
        "spec": {}, "progress": {},
    })
    monkeypatch.setattr(blueprint_service, "save_story_blueprint", lambda *_args, **_kw: None)
    monkeypatch.setattr(craft_material_generator, "build_confirmation_doc", lambda **_kw: "确认表")

    db = FakeDB()
    prompt = "两票绝非同一张。旧票B始终在家中床头柜抽屉。"
    await create_story_from_outline(
        db, SimpleNamespace(id=1), title="票的故事", author_prompt=prompt,
        outline_vols=[{"volume": "第一卷", "chapters": [{"name": "初识", "summary": "起始"}]}],
        bible={"world_rules": ["广播整点报时。"]},
    )
    bible_row = next(row for row in db.added if isinstance(row, AnalysisResult))
    assert json.loads(bible_row.payload)["author_prompt"] == prompt


def test_old_draft_fallback_uses_only_same_story_created_wizard():
    from app.models.story_draft import StoryDraft
    from app.services.conversation_tools.anchors import _linked_draft_author_prompt
    from shared.models.user import User

    engine = create_engine("sqlite+pysqlite:///:memory:")
    StoryDraft.metadata.create_all(engine, tables=[User.__table__, StoryDraft.__table__])
    with Session(engine) as db:
        db.add(User(id=1, username="writer", password_hash="test"))
        db.add_all([
            StoryDraft(user_id=1, kind="gen_wizard", title="A", story_id=131,
                       status="created", payload=json.dumps({"prompt": "两票绝非同一张"})),
            StoryDraft(user_id=1, kind="gen_wizard", title="B", story_id=132,
                       status="created", payload=json.dumps({"prompt": "错误作品的规则"})),
            StoryDraft(user_id=1, kind="gen_wizard", title="C", story_id=131,
                       status="pending", payload=json.dumps({"prompt": "未建书的规则"})),
        ])
        db.commit()
        assert _linked_draft_author_prompt(db, 131) == "两票绝非同一张"
        assert _linked_draft_author_prompt(db, 133) == ""
