"""字数口径回归：同一本书在书架与详情必须给出同一个数。

背景：word_count 是缓存列，书架走 get_shelf_stats 直接 SUM 它、详情走 serialize_story
逐章读它 —— 两条路径都信缓存、都不重算正文。而正文写入口历史上散在 12 处，实测漏了
7 处没同步，于是出现「word_count=0、正文 3059 字」这类章节（现网 111/115/116 三章），
书架与详情对不上。

契约两条，缺一不可：
1. 写入侧：任何正文写入都必须让 word_count 跟上（由 shared.models.chapter 的 ORM
   钩子收口，新增路径也绕不过）；
2. 存量侧：钩子上线前已经漂掉的值，只能靠全量回填修 —— 启动自愈只补 NULL 行，
   对「非空但对不上」无能为力，这个边界也必须钉住，否则将来有人把全量扫描挪到启动路径。
"""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.models.chapter_revision import ChapterRevision
from app.services.chapter_text import count_content_words
from app.services.word_count_backfill import backfill_word_count
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User, UserRole, UserStatus

STORY_ID = 9001
LEGACY_CONTENT = "<p>" + "旧" * 3000 + "</p>"  # 剥标签后 3000 字
LEGACY_WRONG = 0  # 模拟钩子上线前的陈旧缓存值


def _core_insert_chapter(
    db, chapter_id: int, content: str, word_count: int | None, chapter_number: int = 1
) -> None:
    """用 Core 直插，绕过 ORM 钩子 —— 复现「钩子管不到的历史行」。"""
    db.execute(
        text(
            "INSERT INTO chapters (id, story_id, chapter_number, title, novel_content,"
            " word_count, content_source) VALUES (:id, :sid, :num, :title, :c, :wc, 'manual')"
        ),
        {
            "id": chapter_id,
            "sid": STORY_ID,
            "num": chapter_number,
            "title": "旧章",
            "c": content,
            "wc": word_count,
        },
    )
    db.commit()


def _fresh_db():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    db.query(ChapterRevision).delete()
    db.query(Chapter).delete()
    db.query(Story).delete()
    db.query(User).delete()
    db.commit()
    db.add(
        User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active)
    )
    db.commit()
    return db


def _totals_from_api(client: TestClient, story_id: int) -> tuple[int, int]:
    """返回（书架 total_words, 详情 total_words）—— 同一本书的两个用户可见数字。"""
    shelf = client.get("/api/stories")
    assert shelf.status_code == 200, shelf.text
    row = next(s for s in shelf.json() if s["id"] == story_id)
    detail = client.get(f"/api/stories/{story_id}")
    assert detail.status_code == 200, detail.text
    return int(row["total_words"]), int(detail.json()["total_words"])


# ─── 契约 1：写入侧由 ORM 钩子收口 ────────────────────────────
def test_insert_syncs_word_count_even_if_caller_forgot():
    db = _fresh_db()
    try:
        ch = Chapter(story_id=STORY_ID, chapter_number=1, title="第1章", novel_content="<p>一二三</p>")
        # 调用方连 word_count 都不传（历史漏同步的那 7 处就是这个形状）
        db.add(ch)
        db.commit()
        db.refresh(ch)
        assert ch.word_count == count_content_words("<p>一二三</p>") == 3
    finally:
        db.close()


def test_insert_overrides_wrong_caller_value():
    db = _fresh_db()
    try:
        ch = Chapter(
            story_id=STORY_ID,
            chapter_number=1,
            title="第1章",
            novel_content="<p>一二三</p>",
            word_count=999,  # 调用方算错了也不能落库
        )
        db.add(ch)
        db.commit()
        db.refresh(ch)
        assert ch.word_count == 3
    finally:
        db.close()


def test_content_update_resyncs_and_non_content_update_does_not():
    db = _fresh_db()
    try:
        ch = Chapter(story_id=STORY_ID, chapter_number=1, title="第1章", novel_content="<p>一二三</p>")
        db.add(ch)
        db.commit()

        ch.title = "改个标题"
        db.commit()
        db.refresh(ch)
        assert ch.word_count == 3, "改标题不该动 word_count"

        ch.novel_content = "<p>一二三四五</p>"
        db.commit()
        db.refresh(ch)
        assert ch.word_count == 5, "正文变了必须重算"
    finally:
        db.close()


def test_blank_content_is_zero_not_missing():
    db = _fresh_db()
    try:
        ch = Chapter(story_id=STORY_ID, chapter_number=1, title="空章", novel_content=None)
        db.add(ch)
        db.commit()
        db.refresh(ch)
        assert ch.word_count == 0, "空正文要落 0，别留 NULL 让读侧各自兜底"
    finally:
        db.close()


# ─── 契约 2：书架的 SUM 与详情的逐章读，必须同数 ────────────────
def test_shelf_and_detail_agree_after_normal_writes():
    db = _fresh_db()
    try:
        db.add(Story(id=STORY_ID, title="口径测试", user_id=1))
        db.commit()
        db.add_all(
            [
                Chapter(story_id=STORY_ID, chapter_number=1, title="第1章", novel_content="<p>一二三</p>"),
                Chapter(story_id=STORY_ID, chapter_number=2, title="第2章", novel_content=None),
                Chapter(
                    story_id=STORY_ID,
                    chapter_number=3,
                    title="第3章",
                    novel_content="<p>四五六七</p>",
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        shelf_total, detail_total = _totals_from_api(client, STORY_ID)
    assert shelf_total == detail_total == 3 + 0 + 4


# ─── 契约 3：首页总数 = 逐本累加（第三个界面，曾经自己算一套） ────────
def _dashboard_total(client: TestClient) -> int:
    resp = client.get("/api/stats/dashboard")
    assert resp.status_code == 200, resp.text
    return int(resp.json()["total_chars"])


def test_dashboard_total_equals_sum_of_books():
    """首页统计不许自己重算一遍 —— 曾用 len(novel_content) 把 HTML 标签算成字。

    现网实测：首页 497859 vs 逐本累加 416316，差 81543（176 个 `<p>`/`<br>` 的标签）。
    """
    db = _fresh_db()
    try:
        db.add(Story(id=STORY_ID, title="口径测试", user_id=1))
        db.commit()
        db.add_all(
            [
                Chapter(
                    story_id=STORY_ID,
                    chapter_number=1,
                    title="第1章",
                    novel_content="<p>一二三</p>",
                ),
                Chapter(
                    story_id=STORY_ID,
                    chapter_number=2,
                    title="第2章",
                    novel_content="<p>" + "字" * 500 + "</p><br/>",
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        shelf = client.get("/api/stories").json()
        per_book = sum(int(s["total_words"] or 0) for s in shelf)
        dashboard = _dashboard_total(client)

    assert per_book == 3 + 500
    assert dashboard == per_book, f"首页 {dashboard} 与逐本累加 {per_book} 不一致（标签被算成字）"


def test_dashboard_strips_tags_even_for_legacy_null_rows():
    """word_count 为 NULL 的历史行：首页也得回退剥标签，不能退回 len()。"""
    db = _fresh_db()
    try:
        db.add(Story(id=STORY_ID, title="口径测试", user_id=1))
        db.commit()
        _core_insert_chapter(db, 9102, "<p>" + "旧" * 200 + "</p>", None)
    finally:
        db.close()

    with TestClient(app) as client:
        assert _dashboard_total(client) == 200


def test_shelf_and_detail_agree_on_legacy_stale_row_after_backfill():
    """陈旧非空值：两条路径都会信它 → 两边一起少算，只有全量回填能修。"""
    db = _fresh_db()
    try:
        db.add(Story(id=STORY_ID, title="口径测试", user_id=1))
        db.commit()
        _core_insert_chapter(db, 9101, LEGACY_CONTENT, LEGACY_WRONG)
    finally:
        db.close()

    with TestClient(app) as client:
        before_shelf, before_detail = _totals_from_api(client, STORY_ID)
        assert (before_shelf, before_detail) == (0, 0), "复现：陈旧值被两条路径一起采信"

    db = SessionLocal()
    try:
        report = backfill_word_count(db)
        assert report.chapters_fixed == 1, f"全量回填应修掉这 1 行，实际 {report}"
    finally:
        db.close()

    with TestClient(app) as client:
        after_shelf, after_detail = _totals_from_api(client, STORY_ID)
    assert after_shelf == after_detail == 3000


def test_startup_backfill_cannot_repair_stale_non_null_value():
    """钉住边界：只补 NULL 的自愈修不了陈旧非空值，别把它当全量回填用。"""
    db = _fresh_db()
    try:
        db.add(Story(id=STORY_ID, title="口径测试", user_id=1))
        db.commit()
        _core_insert_chapter(db, 9102, LEGACY_CONTENT, LEGACY_WRONG, chapter_number=1)
        _core_insert_chapter(db, 9103, "not-touched", None, chapter_number=2)  # 这行才是它该管的

        report = backfill_word_count(db, only_missing=True)
        assert report.chapters_fixed == 1, f"只应补 NULL 那一行，实际 {report}"

        db.expire_all()
        assert db.get(Chapter, 9102).word_count == LEGACY_WRONG, "陈旧非空值不该被启动路径碰到"
        assert db.get(Chapter, 9103).word_count == count_content_words("not-touched")
    finally:
        db.close()


def test_backfill_repairs_revision_metric():
    """版本快照的字数也统一到同一口径（历史上是「非空白字数」的旧算法）。"""
    db = _fresh_db()
    try:
        db.add(Story(id=STORY_ID, title="口径测试", user_id=1))
        db.commit()
        _core_insert_chapter(db, 9104, "<p>正文</p>", 2)
        db.execute(
            text(
                "INSERT INTO chapter_revisions (chapter_id, novel_content, word_count)"
                " VALUES (9104, :c, :wc)"
            ),
            {"c": "<p>一二三 四五六</p>", "wc": 6},  # 旧口径：不含空白
        )
        db.commit()

        report = backfill_word_count(db)
        assert report.revisions_fixed == 1, f"实际 {report}"

        rev = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == 9104).one()
        assert rev.word_count == count_content_words("<p>一二三 四五六</p>") == 7, "含空格"
    finally:
        db.close()


def test_backfill_is_idempotent():
    db = _fresh_db()
    try:
        db.add(Story(id=STORY_ID, title="口径测试", user_id=1))
        db.commit()
        _core_insert_chapter(db, 9105, LEGACY_CONTENT, LEGACY_WRONG)
        db.commit()

        first = backfill_word_count(db)
        second = backfill_word_count(db)
        assert first.chapters_fixed == 1
        assert second.total_fixed == 0, f"跑第二遍不该再改任何行，实际 {second}"
    finally:
        db.close()
