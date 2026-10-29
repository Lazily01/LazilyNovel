"""正文保存乐观锁回归（第6步，2026-09-23）。

背景：自动保存 + 多标签页/多编辑器实例落在同一本书上时，旧行为是「谁最后发请求谁赢」，
"手里那版正文是旧的"这一方会**无声顶掉**新的那版（第5步B 的 localStorage 草稿只保住
本机那一份，服务端新内容照样丢）。现在 chapters.content_version 做乐观锁：
PUT /content 带 base_version，不匹配 → 409 且**一个字都不写**。

版本号由 ORM 钩子（shared/models/chapter.py before_update）在正文真变化时 +1，
不是路由逐处手写——正文写入口有 12 处，漏一处锁就形同虚设（word_count 曾漏 7 处）。
本文件锁住四件事：
1. 版本只在正文变化时递增（改标题不动它 —— 所以不能拿 updated_at 当这个令牌）；
2. 过期 base_version → 409，且正文/版本/版本历史快照全都没动；
3. 不带 base_version = 无条件覆盖（老客户端兼容），但返回新版本给下一轮用；
4. 绕过路由直接改 ORM 也会递增（锁住"不依赖路由记得 +1"这条性质）。

跑法：.venv/bin/python -m pytest tests/test_chapter_content_version.py -q
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.chapter import Chapter

TITLE = "正文乐观锁测试作品"


def _use_sqlite_hooks() -> None:
    """SQLite 下 ORM 事件钩子照常触发（本文件依赖 before_update 钩子）。"""
    Base.metadata.create_all(bind=engine)


@pytest.fixture()
def env(monkeypatch):
    """一本书 + 两章，外加清库与建单用户（应用是单用户设计，SINGLE_USER_ID）。"""
    from app.core import background
    from shared.models.story import Story
    from shared.models.user import User, UserRole, UserStatus

    # 保存正文会 spawn 一个事实抽取后台任务；测试线程里没有事件循环，直接吞掉
    # （抽取本身不在本文件射程内，见 test_facts_sync_dedup.py）。
    def _discard(coro, name=None):
        coro.close()

    monkeypatch.setattr(background, "spawn", _discard)

    _use_sqlite_hooks()
    with SessionLocal() as db:
        for old in db.query(Story).filter(Story.title == TITLE).all():
            db.query(Chapter).filter(Chapter.story_id == old.id).delete()
            db.delete(old)
        db.query(User).filter(User.id == 1).delete()
        db.commit()
        db.add(
            User(
                id=1,
                username="admin",
                password_hash="x",
                role=UserRole.admin,
                status=UserStatus.active,
            )
        )
        story = Story(title=TITLE, user_id=1)
        db.add(story)
        db.commit()
        db.refresh(story)
        ch1 = Chapter(story_id=story.id, chapter_number=1, title="第1章", novel_content="原始正文")
        ch2 = Chapter(story_id=story.id, chapter_number=2, title="第2章", novel_content="第二章原文")
        db.add_all([ch1, ch2])
        db.commit()
        db.refresh(ch1)
        db.refresh(ch2)
        story_id, ch1_id, ch2_id = story.id, ch1.id, ch2.id

    class Env:
        def __init__(self) -> None:
            self.story_id = story_id
            self.ch1 = ch1_id
            self.ch2 = ch2_id
            self.client = TestClient(app)

        def put_raw(self, chapter_id: int, body: dict) -> object:
            return self.client.put(f"/api/chapters/{chapter_id}/content", json=body)

        def put(self, chapter_id: int, body: dict) -> object:
            # 普通保存模拟真实编辑器：自动带当前版本；测缺版本的用例走 put_raw。
            if "base_version" not in body and "force_unversioned" not in body:
                body = {**body, "base_version": self.version(chapter_id)}
            return self.put_raw(chapter_id, body)

        def version(self, chapter_id: int) -> int | None:
            with SessionLocal() as db:
                row = (
                    db.query(Chapter.content_version, Chapter.novel_content)
                    .filter(Chapter.id == chapter_id)
                    .first()
                )
            return row[0] if row else None

        def content(self, chapter_id: int) -> str | None:
            with SessionLocal() as db:
                row = (
                    db.query(Chapter.novel_content).filter(Chapter.id == chapter_id).first()
                )
            return row[0] if row else None

        def revision_count(self, chapter_id: int) -> int:
            from app.models.chapter_revision import ChapterRevision

            with SessionLocal() as db:
                return (
                    db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).count()
                )

    e = Env()
    try:
        yield e
    finally:
        e.client.close()


# ─── 版本递增规则 ──────────────────────────────────────────


def test_version_seeded_at_1_for_existing_rows(env):
    """存量行落在 1（迁移 server_default），不是 NULL —— 否则第一次保存就 409。"""
    assert env.version(env.ch1) == 1
    assert env.version(env.ch2) == 1


def test_version_bumps_only_when_content_really_changes(env):
    """改正文 +1；同一份正文再存、只改标题 —— 版本都不动。

    这条是「不用 updated_at 当令牌」的理由：updated_at 会被改标题/改配图/切卷刷新，
    拿它比对会让一次正常的正文保存误报冲突。
    """
    v0 = env.version(env.ch1)

    resp = env.put(env.ch1, {"novel_content": "改过一次的正文"})
    assert resp.status_code == 200, resp.text
    v1 = resp.json()["content_version"]
    assert v1 == v0 + 1
    assert env.version(env.ch1) == v1

    # 同一份正文再存一次：ORM 不发 UPDATE，版本不动
    resp = env.put(env.ch1, {"novel_content": "改过一次的正文"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["content_version"] == v1

    # 只改标题：正文历史为空 → 版本不动
    resp = env.put(env.ch1, {"novel_content": "改过一次的正文", "title": "新的章标题"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["content_version"] == v1
    assert env.version(env.ch1) == v1


def test_version_bumps_on_direct_orm_write(env):
    """绕过路由直接改 ORM 也递增 —— 锁住"不靠路由逐处 +1"这条性质。

    正文写入口有 12 处（生成流水线、修复、导入、替换、回滚……），版本号若靠每处手工
    维护，漏一处就能让过期客户端重新无声覆盖。
    """
    with SessionLocal() as db:
        chapter = db.get(Chapter, env.ch1)
        before = chapter.content_version
        chapter.novel_content = "别的入口写进来的正文"
        db.commit()
        assert chapter.content_version == before + 1
        assert chapter.word_count == len("别的入口写进来的正文")


# ─── 过期冲突 ──────────────────────────────────────────────


def test_stale_base_version_is_409_and_writes_nothing(env):
    """核心用例：拿着过期版本保存 → 409，且正文/版本/快照全都没动。"""
    ok = env.put(env.ch1, {"novel_content": "A 写的正文"})
    assert ok.status_code == 200, ok.text
    current = ok.json()["content_version"]
    revisions_before = env.revision_count(env.ch1)

    stale = env.put(
        env.ch1,
        {"novel_content": "B 手里的旧正文（其实过期了）", "base_version": current - 1},
    )
    assert stale.status_code == 409, stale.text
    body = stale.json()
    assert body["error"]["code"] == "CONFLICT"
    assert body["error"]["detail"]["current_version"] == current

    assert env.content(env.ch1) == "A 写的正文"
    assert env.version(env.ch1) == current
    assert env.revision_count(env.ch1) == revisions_before


def test_fresh_base_version_saves_and_advances(env):
    """版本对得上就正常保存（不是把自动保存一刀切成 409）。"""
    current = env.version(env.ch1)
    resp = env.put(env.ch1, {"novel_content": "接着写下去", "base_version": current})
    assert resp.status_code == 200, resp.text
    assert resp.json()["content_version"] == current + 1
    assert env.content(env.ch1) == "接着写下去"


def test_save_rechecks_version_after_chapter_was_loaded(env):
    """请求已加载章节后，另一会话先写入时，旧请求不能覆盖它。"""
    from app.exceptions import Conflict
    from app.routers.chapters import update_chapter_content
    from app.schemas.ai import ChapterContentIn
    from shared.models.user import User

    with SessionLocal() as stale_db:
        chapter = stale_db.get(Chapter, env.ch1)
        user = stale_db.get(User, 1)
        stale_version = chapter.content_version

        with SessionLocal() as writer_db:
            writer_db.get(Chapter, env.ch1).novel_content = "另一会话先保存的正文"
            writer_db.commit()

        with pytest.raises(Conflict) as err:
            update_chapter_content(
                ChapterContentIn(novel_content="迟到的旧正文", base_version=stale_version),
                chapter,
                stale_db,
                user,
            )
        assert err.value.detail["current_version"] == stale_version + 1

    assert env.content(env.ch1) == "另一会话先保存的正文"


def test_missing_base_version_is_rejected_unless_explicit_migration(env):
    """普通保存不带 base_version → 400，正文一个字都不写；迁移脚本必须显式开口。"""
    before = env.version(env.ch1)
    rejected = env.put_raw(env.ch1, {"novel_content": "老客户端直接覆盖"})
    assert rejected.status_code == 400, rejected.text
    assert env.version(env.ch1) == before
    assert env.content(env.ch1) != "老客户端直接覆盖"

    forced = env.put(
        env.ch1,
        {"novel_content": "迁移脚本显式覆盖", "force_unversioned": True},
    )
    assert forced.status_code == 200, forced.text
    assert forced.json()["content_version"] == before + 1

    stale = env.put(env.ch1, {"novel_content": "另一个标签页", "base_version": before})
    assert stale.status_code == 409, stale.text


# ─── 客户端能拿到种子版本 ──────────────────────────────────


def test_content_version_reaches_clients(env):
    """列表投影与详情都要带 content_version —— 编辑器靠它当第一轮的 base_version。

    列表漏了这个字段，编辑器就只能先用 None（=无条件覆盖），乐观锁等于没接上。
    """
    listed = env.client.get(f"/api/stories/{env.story_id}/chapters")
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert isinstance(rows, list) and rows
    by_id = {r["id"]: r for r in rows}
    assert by_id[env.ch1]["content_version"] == env.version(env.ch1)

    detail = env.client.get(f"/api/chapters/{env.ch1}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["content_version"] == env.version(env.ch1)


# ─── 蓝图的同类条件更新 ────────────────────────────────────


def test_blueprint_conditional_save_blocks_stale_overwrite(env):
    """蓝图整行保存同理：过期 base_version → 409，库里 payload 一个字没变。

    规划页整行提交是「以我手里这份为准」的语义；AI 滚动/补全刚写进去的字段
    不该被一份过期整行顶掉。
    """
    from app.services.blueprint_service import save_story_blueprint
    from app.services.blueprint_service._store import get_story_blueprint

    with SessionLocal() as db:
        save_story_blueprint(db, env.story_id, {"premise": "第一版蓝图", "length_type": "short"})
        db.commit()
        bp1 = get_story_blueprint(db, env.story_id)
        assert bp1 is not None and bp1["version"] == 1

        save_story_blueprint(
            db,
            env.story_id,
            {"premise": "第二版蓝图", "length_type": "short"},
            base_version=1,
        )
        db.commit()
        bp2 = get_story_blueprint(db, env.story_id)
        assert bp2 is not None and bp2["version"] == 2

        with pytest.raises(Exception) as err:
            save_story_blueprint(
                db,
                env.story_id,
                {"premise": "过期的整行覆盖", "length_type": "short"},
                base_version=1,
            )
        assert getattr(err.value, "status_code", None) == 409
        db.rollback()
        bp3 = get_story_blueprint(db, env.story_id)
        assert bp3 is not None
        assert bp3["premise"] == "第二版蓝图"
        assert bp3["version"] == 2


def test_blueprint_route_returns_version_and_409_on_stale(env):
    """路由层契约：PUT 返回新 version 供客户端续用；过期提交回 409。"""
    first = env.client.put(
        f"/api/stories/{env.story_id}/blueprint",
        json={"blueprint": {"premise": "路由第一版", "length_type": "short"}},
    )
    assert first.status_code == 200, first.text
    version = first.json()["version"]

    second = env.client.put(
        f"/api/stories/{env.story_id}/blueprint",
        json={"blueprint": {"premise": "路由第二版", "length_type": "short"}, "base_version": version},
    )
    assert second.status_code == 200, second.text
    assert second.json()["version"] == version + 1

    stale = env.client.put(
        f"/api/stories/{env.story_id}/blueprint",
        json={"blueprint": {"premise": "过期覆盖", "length_type": "short"}, "base_version": version},
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["detail"]["current_version"] == version + 1

    latest = env.client.get(f"/api/stories/{env.story_id}/blueprint")
    assert latest.status_code == 200, latest.text
    assert latest.json()["blueprint"]["premise"] == "路由第二版"


def test_blueprint_inplace_write_invalidates_stale_editor_version(env):
    """滚动/伏笔回写也是写入，必须让旧编辑器的令牌失效。"""
    from app.services.blueprint_service._store import (
        get_story_blueprint,
        save_story_blueprint,
        update_story_blueprint_inplace,
    )

    with SessionLocal() as db:
        editor_version = save_story_blueprint(
            db, env.story_id, {"premise": "初稿", "length_type": "short"}
        )
        db.commit()

        update_story_blueprint_inplace(
            db, env.story_id, {"premise": "滚动后的规划", "length_type": "short"}
        )
        db.commit()
        latest = get_story_blueprint(db, env.story_id)
        assert latest is not None
        assert latest["version"] == editor_version + 1

        with pytest.raises(Exception) as err:
            save_story_blueprint(
                db,
                env.story_id,
                {"premise": "旧编辑器整行提交", "length_type": "short"},
                base_version=editor_version,
            )
        assert getattr(err.value, "status_code", None) == 409
        db.rollback()
        assert get_story_blueprint(db, env.story_id)["premise"] == "滚动后的规划"


# ─── 恢复历史版本：令牌也要跟着走 ─────────────────────────

def test_restore_revision_returns_new_version(env):
    """恢复历史版本是服务端写入，响应必须带上恢复后的版本号。

    客户端恢复完是**本地直接换正文**（不再拉一次列表），拿不到新版本的话，下一次
    自动保存会带着恢复前的旧令牌撞一个 409 假冲突 —— 正文没丢，但用户白挨一次惊吓。
    """
    assert env.put(env.ch2, {"novel_content": "第二版正文"}).status_code == 200
    assert env.put(env.ch2, {"novel_content": "第三版正文"}).status_code == 200

    revs = env.client.get(f"/api/chapters/{env.ch2}/revisions")
    assert revs.status_code == 200, revs.text
    rows = revs.json()
    assert rows, "每次正文变更都该留下快照"

    restored = env.client.post(f"/api/chapters/{env.ch2}/revisions/{rows[0]['id']}/restore")
    assert restored.status_code == 200, restored.text
    version_now = env.version(env.ch2)
    assert restored.json()["content_version"] == version_now

    # 拿这个版本号接着写：不算冲突
    again = env.put(env.ch2, {"novel_content": "恢复后又写了一版", "base_version": version_now})
    assert again.status_code == 200, again.text


# ─── 空正文守卫：已有正文不许被静默清空 ────────────────────

def test_blank_content_rejected_and_nothing_written(env):
    """已有正文的章节提交空正文 → 400，且正文/版本/快照全都没动。

    2026-09-23 沙盒书 124 第 5 章出过事故：正文变成空、且没有任何快照可回滚
    （置空方绕过了快照路径）。空正文不是「保存」，是正文丢失，所以默认拒收。
    """
    before_v = env.version(env.ch1)
    before_revs = env.revision_count(env.ch1)

    for blank in ("", "<p></p>", "   \n  "):
        resp = env.put(env.ch1, {"novel_content": blank})
        assert resp.status_code == 400, f"{blank!r} 应被拒：{resp.status_code} {resp.text}"
        assert resp.json()["error"]["code"] == "BAD_REQUEST"
        # reason 是给前端分流用的（区分「空正文被拒」与网络故障），不能随手改
        assert resp.json()["error"]["detail"]["reason"] == "blank_content"
        assert resp.json()["error"]["detail"]["current_chars"] == len("原始正文")

    assert env.content(env.ch1) == "原始正文"
    assert env.version(env.ch1) == before_v
    assert env.revision_count(env.ch1) == before_revs


def test_blank_content_allowed_with_explicit_flag_and_leaves_rollback(env):
    """显式 allow_blank=true 才允许清空 —— 但那一版旧正文必须留下快照。

    清空本身可以是正当操作（实验设施重置、作者要重写），代价是正文消失，
    所以「可回滚」是这条路径的硬要求：清空前那一版不吃 30s 限频。
    """
    assert env.put(env.ch1, {"novel_content": "清空前的一版"}).status_code == 200

    resp = env.put(env.ch1, {"novel_content": "", "allow_blank": True})
    assert resp.status_code == 200, resp.text
    assert env.content(env.ch1) == ""

    revs = env.client.get(f"/api/chapters/{env.ch1}/revisions")
    assert revs.status_code == 200, revs.text
    # 列表接口只给 id/word_count/created_at，正文要逐条取详情
    texts = []
    for row in revs.json():
        detail = env.client.get(f"/api/chapters/{env.ch1}/revisions/{row['id']}")
        assert detail.status_code == 200, detail.text
        texts.append(detail.json()["novel_content"])
    assert "清空前的一版" in texts, f"清空后应能回滚到清空前那一版，实际快照 {texts}"


def test_blank_put_on_already_blank_chapter_still_ok(env):
    """本来就空的章节再存空：没有正文可丢，不算清空，照常 200。

    否则「新建空章后编辑器自动保存一次」会被自己的守卫打成 400。
    """
    with SessionLocal() as db:
        blank = Chapter(story_id=env.story_id, chapter_number=3, title="第3章", novel_content="")
        db.add(blank)
        db.commit()
        blank_id = blank.id

    resp = env.put(blank_id, {"novel_content": ""})
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True


def test_nul_bytes_stripped_not_500(env):
    """正文/标题里的 NUL 字节：剥掉入库，而不是让 Postgres 把请求打成 500。

    Postgres 的 text 拒绝 \\x00，schema 不处理的话一条污染剪贴板就能打出
    INTERNAL_ERROR（2026-09-25 极端测试抓到）。
    """
    resp = env.put(env.ch1, {"novel_content": "<p>a\x00b</p>", "title": "标\x00题"})
    assert resp.status_code == 200, resp.text
    stored = env.content(env.ch1)
    assert "\x00" not in (stored or "")
    with SessionLocal() as db:
        assert "\x00" not in (db.get(Chapter, env.ch1).title or "")
