"""搜索服务回归测试：标题+正文、AND 语义、命中数排序、片段去重叠。"""
from __future__ import annotations

import pytest

from app.core.database import Base, SessionLocal, engine
from shared.models.chapter import Chapter
from app.models.chapter_revision import ChapterRevision
from shared.models.story import Story
from shared.models.user import User, UserRole, UserStatus
from app.services.search_service import search_chapters


def test_replacement_is_literal_text_and_does_not_change_html_attributes():
    from app.services.search_service import _replace_in_text_nodes
    html, count = _replace_in_text_nodes('<p title="林凡">林凡和林凡</p>', '林凡', '<b>阿明</b> & 同伴')
    assert count == 2
    assert html == '<p title="林凡">&lt;b&gt;阿明&lt;/b&gt; &amp; 同伴和&lt;b&gt;阿明&lt;/b&gt; &amp; 同伴</p>'


@pytest.fixture()
def seeded():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    db.query(ChapterRevision).delete()
    db.query(Chapter).delete()
    db.query(Story).delete()
    db.query(User).delete()
    db.commit()

    db.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active))
    story = Story(title="测试作品", user_id=1)
    db.add(story)
    db.commit()
    db.refresh(story)
    db.add_all([
        Chapter(story_id=story.id, chapter_number=1, title="开端",
                novel_content="<p>陈清扬是医生，住在山上。</p>"),
        Chapter(story_id=story.id, chapter_number=2, title="发展",
                novel_content="<p>王二和陈清扬在饭店里见面。"
                + "中间隔了很远很远很远。" * 20
                + "陈清扬穿了大花衬衫。</p>"),
        Chapter(story_id=story.id, chapter_number=3, title="结局",
                novel_content="<p>多年以后，王二想起陈清扬。</p>"),
    ])
    db.commit()
    story_id = story.id
    db.close()
    yield story_id

    db = SessionLocal()
    db.query(Chapter).delete()
    db.query(Story).delete()
    db.query(User).delete()
    db.commit()
    db.close()


def test_search_ranks_by_hit_count(seeded):
    results = search_chapters(SessionLocal(), seeded, "陈清扬")
    assert [r["chapter_number"] for r in results] == [2, 1, 3], "命中多的章应排前"
    assert results[0]["hit_count"] == 2
    assert len(results[0]["snippets"]) == 2, "每章最多 3 个片段，且两处命中不重叠"


def test_search_and_semantics_for_multi_term(seeded):
    results = search_chapters(SessionLocal(), seeded, "陈清扬 饭店")
    assert [r["chapter_number"] for r in results] == [2], "两词都命中的章才返回"


def test_search_matches_title_only(seeded):
    results = search_chapters(SessionLocal(), seeded, "开端")
    assert [r["chapter_number"] for r in results] == [1]
    assert results[0]["hit_count"] >= 1


def test_search_no_match_returns_empty(seeded):
    assert search_chapters(SessionLocal(), seeded, "不存在的词") == []


def test_search_blank_query_returns_empty(seeded):
    assert search_chapters(SessionLocal(), seeded, "   ") == []
