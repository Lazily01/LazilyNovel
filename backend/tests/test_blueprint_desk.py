from copy import deepcopy

import pytest

import app.models  # noqa: F401
from app.core import database
from app.exceptions import Conflict
from app.routers.stories.blueprint import BlueprintIn, get_blueprint, save_blueprint
from app.services import blueprint_service, story_service
from shared.models.chapter import Chapter
from shared.models.story import Story


@pytest.fixture
def desk():
    database.Base.metadata.create_all(database.engine)
    with database.SessionLocal() as db:
        s = Story(id=71311, user_id=1, title="书", length_type="short", plots=[
            {"id": "v", "parentId": None, "text": "正文", "order": 0},
            {"id": "a", "parentId": "v", "text": "过去：原样", "order": 1},
            {"id": "b", "parentId": "v", "text": "将来：旧章纲", "order": 2},
            {"id": "note", "parentId": "a", "text": "作者备注", "order": 3},
        ])
        db.add(s)
        db.flush()
        db.add(Chapter(story_id=s.id, chapter_number=1, title="过去", novel_content="<p>原文</p>"))
        bp = {
            "length_type": "short", "spec": {"total_chapters": 3},
            "acts": [{"name": "正文", "volume_id": "v", "chapters": [
                {"chapter_id": "a", "number": 1, "name": "过去", "summary": "原样"},
                {"chapter_id": "b", "number": 2, "name": "将来", "summary": "旧章纲"},
            ]}],
        }
        blueprint_service.save_story_blueprint(db, s.id, bp)
        db.commit()
        yield db, s
    database.Base.metadata.drop_all(database.engine)


def test_snapshot_apply_and_undo(desk):
    db, story = desk
    before = get_blueprint(story, db, desk=True)["blueprint"]
    assert before["progress"]["latest_chapter"] == 1
    assert get_blueprint(story, db, desk=True)["blueprint"]["version"] == before["version"]
    after = deepcopy(before)
    chapters = after["acts"][0]["chapters"]
    chapters[1].update(story="新章纲", summary="新章纲")
    chapters.append({"chapter_id": "c", "number": 3, "name": "结局", "summary": "新终章"})
    res = save_blueprint(BlueprintIn(desk=True, blueprint=after, base_version=before["version"]), story, db)
    assert story.plots[2]["text"] == "将来：新章纲"
    assert story.plots[-1]["text"] == "结局：新终章"
    assert story.plots[3]["text"] == "作者备注"
    assert story.chapters[0].novel_content == "<p>原文</p>"
    contract = story_service.get_story_bible(db, story.id)["creation_contract"]
    assert contract["volumes"][0]["chapters"][1]["summary"] == "新章纲"
    with pytest.raises(Conflict):
        save_blueprint(BlueprintIn(desk=True, blueprint=before, base_version=before["version"]), story, db)
    save_blueprint(BlueprintIn(desk=True, blueprint=before, base_version=res["version"]), story, db)
    assert len(story.plots) == 4 and story.plots[2]["text"] == "将来：旧章纲"


def test_pending_proposal_cannot_change_a_chapter_written_in_the_meantime(desk):
    db, story = desk
    bp = get_blueprint(story, db, desk=True)["blueprint"]
    db.add(Chapter(story_id=story.id, chapter_number=2, title="将来", novel_content="<p>新正文</p>"))
    db.commit()
    bp["acts"][0]["chapters"][1]["story"] = "覆盖"
    with pytest.raises(Conflict):
        save_blueprint(BlueprintIn(desk=True, blueprint=bp, base_version=bp["version"]), story, db)
    assert story.plots[2]["text"] == "将来：旧章纲"
