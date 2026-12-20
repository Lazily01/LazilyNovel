"""v2 写章流程持久化测试（analysis_results 零迁移复用 + 版本化作者豁免）。"""
from __future__ import annotations

import uuid

import app.models  # noqa: F401
from app.core.database import Base, SessionLocal, engine
from app.models.analysis_result import AnalysisResult
from app.services import chapter_v2_state as state
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User


def _mk_user_and_story() -> int:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        suffix = uuid.uuid4().hex[:8]
        user = User(
            username=f"v2s_{suffix}",
            email=f"v2s_{suffix}@example.com",
            password_hash="hashed",
            nickname="测试",
        )
        db.add(user)
        db.flush()
        story = Story(user_id=user.id, title="持久化测试", genre="悬疑", length_type="long")
        db.add(story)
        db.commit()
        return story.id


def test_short_outline_upsert_before_and_after_chapter_creation():
    story_id = _mk_user_and_story()
    with SessionLocal() as db:
        # 章节尚未落库（chapter_id=None）时仍可保存与读回
        state.save_short_outline_state(
            db,
            story_id,
            2,
            [{"id": "so-1", "tag": "原目标", "text": "打开柜门"}],
            guidance="节奏紧凑",
            upcoming_preview="- 第3章《暗格》",
        )
        db.commit()

        loaded = state.get_short_outline_state(db, story_id, 2)
        assert loaded["items"][0]["text"] == "打开柜门"
        assert loaded["guidance"] == "节奏紧凑"

        # 建章后再保存，就地 upsert 并补挂 chapter_id，不新增重复行
        ch = Chapter(story_id=story_id, chapter_number=2, title="柜门", novel_content="<p>正文</p>")
        db.add(ch)
        db.commit()

        state.save_short_outline_state(
            db,
            story_id,
            2,
            [{"id": "so-2", "tag": "行动转折", "text": "发现刻痕"}],
        )
        db.commit()

        rows = (
            db.query(AnalysisResult)
            .filter_by(story_id=story_id, analysis_type=state.TYPE_SHORT_OUTLINE)
            .all()
        )
        assert len(rows) == 1
        assert rows[0].chapter_id == ch.id
        reloaded = state.get_short_outline_state(db, story_id, 2)
        assert reloaded["items"][0]["text"] == "发现刻痕"
        assert reloaded["guidance"] == "节奏紧凑"


def test_versioned_exemption_survives_rereview_and_flags_stale_rule_version():
    story_id = _mk_user_and_story()
    with SessionLocal() as db:
        # 作者豁免一条提醒
        added = state.add_chapter_exemption(
            db,
            story_id,
            1,
            category="logic",
            quote="档案写着三年前入职。",
            title="从业年限矛盾",
            reason="故意埋的假档案",
        )
        db.commit()

        # 重新审稿产生新 finding.id，但内容指纹一致 → 自动标记 exempted=True
        saved = state.save_evidence_review_state(
            db,
            story_id,
            1,
            {
                "summary": "发现 1 处待核对",
                "findings": [
                    {
                        "id": "ev-new-random-999",
                        "category": "logic",
                        "severity": "warning",
                        "title": "从业年限矛盾",
                        "quote": "「档案写着三年前入职。」",
                        "description": "与前文七年矛盾",
                        "suggestion": "确认是否为刻意异常",
                    }
                ],
                "dropped_unverified": 0,
                "hygiene": [],
            },
            prose_sha256="abcdef0123456789",
        )
        db.commit()

        assert saved["findings"][0]["exemption_key"] == added["key"]
        assert saved["findings"][0]["exempted"] is True
        assert saved["findings"][0]["exempted_stale"] is False
        assert saved["prose_sha256"] == "abcdef0123456789"

        # 规则版本升级 → 旧豁免不静默吞掉问题，而是标为 exempted_stale=True
        reannotated = state.annotate_findings_with_exemptions(
            saved["findings"],
            state.get_chapter_exemptions(db, story_id, 1),
            current_rule_version="v2.9",
        )
        assert reannotated[0]["exempted"] is False
        assert reannotated[0]["exempted_stale"] is True
        assert reannotated[0]["exempted_prev_version"] == state.REVIEW_RULE_VERSION

        # 撤销豁免
        remaining = state.remove_chapter_exemption(db, story_id, 1, added["key"])
        db.commit()
        assert remaining == []
