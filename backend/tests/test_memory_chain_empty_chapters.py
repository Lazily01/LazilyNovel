import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.routers import graph
from shared.models.chapter import Chapter


@pytest.mark.parametrize("empty", [None, "", "<p></p>", "<p><br></p>", "<p>&nbsp; </p>"])
def test_placeholder_is_not_a_written_chapter_or_an_extractable_single_chapter(monkeypatch, empty):
    engine = create_engine("sqlite:///:memory:")
    Chapter.__table__.create(engine)
    session = sessionmaker(bind=engine)
    with session() as db:
        db.add_all([
            Chapter(id=1, story_id=149, chapter_number=1, novel_content="<p>已经写完。</p>"),
            Chapter(id=2, story_id=149, chapter_number=2, novel_content=empty),
        ])
        db.commit()
    monkeypatch.setattr(graph, "SessionLocal", session)
    assert graph._written_chapter_numbers(149) == [1]
    assert graph._chapter_number_for_graph(149, 2) == 0
