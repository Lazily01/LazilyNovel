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


def test_get_v2_chapter_state_returns_digest_and_syncs_profile_voices():
    import hashlib
    import json

    from app.routers.stories.characters import _sync_character_voices_to_blueprint
    from app.services.blueprint_service import get_story_blueprint, save_story_blueprint
    from shared.plain_text import html_to_plain

    story_id = _mk_user_and_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        profiles = json.dumps({
            "version": 1,
            "characters": [
                {
                    "id": "p1",
                    "name": "林晚",
                    "roleType": "main",
                    "gender": "女",
                    "tag": "主角",
                    "personality": "冷静",
                    "speechHabit": "爱反问",
                    "voiceSample": "“证据呢？”",
                },
                {
                    "id": "p2",
                    "name": "沈策",
                    "roleType": "secondary",
                    "gender": "男",
                    "tag": "同事",
                    "personality": "急躁",
                },
            ],
        }, ensure_ascii=False)
        story.character_profiles = profiles
        save_story_blueprint(db, story_id, {"characters_state": [{"name": "林晚", "role": "主角", "state": "值班"}]})
        ch = Chapter(story_id=story_id, chapter_number=2, title="碎表", novel_content="<p>门没锁。</p>")
        db.add(ch)
        db.commit()

        _sync_character_voices_to_blueprint(db, story_id, profiles)
        db.commit()

        bp = get_story_blueprint(db, story_id)
        lin = next(c for c in bp["characters_state"] if c["name"] == "林晚")
        assert lin["speech_habit"] == "爱反问"
        assert lin["voice_sample"] == "“证据呢？”"

        st = state.get_v2_chapter_state(db, story_id, 2)
        assert st["chapter_id"] == ch.id
        expected_digest = hashlib.sha256(html_to_plain("<p>门没锁。</p>").encode("utf-8")).hexdigest()
        assert st["source_digest"] == expected_digest
        assert st["canon_names"] == ["林晚", "沈策"]


def test_get_story_characters_falls_back_to_blueprint_when_profiles_empty():
    import json

    from app.routers.stories.characters import get_story_characters
    from app.services.blueprint_service import save_story_blueprint

    story_id = _mk_user_and_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        save_story_blueprint(
            db,
            story_id,
            {
                "characters_state": [
                    {"name": "林夜", "role": "protagonist", "state": "退役保安", "speech_habit": "句短"},
                    {"name": "苏晚晴", "role": "刑警", "state": "怀疑林夜"},
                ]
            },
        )
        db.commit()
        res = get_story_characters(story=story, db=db)
        parsed = json.loads(res["characters"])
        assert [c["name"] for c in parsed["characters"]] == ["林夜", "苏晚晴"]
        assert parsed["characters"][0]["roleType"] == "main"
        assert parsed["characters"][0]["speechHabit"] == "句短"
        # 只读兜底，不应偷偷写回数据库
        assert not (story.character_profiles or "").strip()


def test_outline_change_keeps_prior_items_for_manual_review_only():
    from app.services.blueprint_service import get_story_blueprint, save_story_blueprint

    sid = _mk_user_and_story()
    with SessionLocal() as db:
        bp = {"length_type": "short", "acts": [{"chapters": [
            {"number": 1, "summary": "相遇"}, {"number": 2, "summary": "灵堂"},
        ]}]}
        save_story_blueprint(db, sid, bp)
        state.save_short_outline_state(db, sid, 2, [{"text": "走入灵堂"}])
        db.commit()
        bp = get_story_blueprint(db, sid)
        bp["acts"][0]["chapters"][0]["summary"] = "换一个开头"
        save_story_blueprint(db, sid, bp)
        assert state.get_short_outline_state(db, sid, 2)["items"]
        bp["acts"][0]["chapters"][1]["summary"] = "便利店"
        save_story_blueprint(db, sid, bp)
        db.commit()
        result = state.get_short_outline_state(db, sid, 2)
        assert not result["items"] and result["stale_items"][0]["text"] == "走入灵堂"
