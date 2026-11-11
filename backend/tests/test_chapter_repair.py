"""修复路由测试（2026-09-23 P2）。

修复路由的职责：**把「差什么」翻成「怎么补」**。所以测试盯三件事：
1. 该修才修 —— 只有硬伤触发 LLM 修复，风格项只报告（否则会越修越偏，还烧钱）；
2. 指令是定向的 —— 每条未达标项翻成一句可执行的话，且带上具体参数（章纲原文/伏笔词/名字）；
3. 修完要验收 —— 变好才落盘，且落盘走与对话路径同一个 commit（含快照）。
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.core.database import Base, SessionLocal, engine
from app.exceptions import Conflict
from app.models.chapter_revision import ChapterRevision
from app.services.chapter_contract import (
    SEVERITY_HARD,
    SEVERITY_STYLE,
    ContractResult,
    build_chapter_contract,
    check_contract,
)
from app.services.chapter_repair import (
    MAX_LLM_REPAIRS_PER_CHAPTER,
    budget_allows,
    build_repair_instruction,
    plan_repair,
)
from app.services.chapter_writer import ChapterPatchResult
from shared.models.chapter import Chapter
from shared.models.story import Story


@pytest.fixture(autouse=True)
def _fresh_db():
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


class _Story:
    perspective = "第三人称"


BP = {
    "characters_state": [{"name": "陈默"}],
    "foreshadowing": [{"seed": "老赵的搪瓷缸子", "setup_chapter": 3, "payoff_chapter": 9, "status": "live"}],
    "acts": [{"volumes": [{"chapters": [
        {"number": 3, "story": "陈默第一次进冷库，发现门锁被人动过"},
    ]}]}],
}
BIBLE = {"protagonist": {"name": "陈默"}, "word_count": 2000}


def _contract():
    return build_chapter_contract(
        story_id=1, chapter_number=3, bp=BP, bible=BIBLE, story=_Story(), target_words=2000,
    )


def _failed(body: str) -> list[ContractResult]:
    return [r for r in check_contract(body, _contract()) if not r.ok]


def _hard_failed(body: str) -> list[ContractResult]:
    return [r for r in _failed(body) if r.severity == SEVERITY_HARD]


# 一个「硬伤全达标」的正文：字数落在 2000±200、含章纲核心事件、埋了伏笔词、主角名正确
_CLEAN_SENTENCE = "陈默第一次进冷库，发现门锁被人动过。老赵的搪瓷缸子放在架子上。"


def _clean_body() -> str:
    return _CLEAN_SENTENCE * 66


class TestRouting:
    def test_nothing_failed_is_noop(self):
        plan = plan_repair([])
        assert plan.kind == "none" and plan.reason == "nothing-failed"

    def test_style_only_failures_do_not_trigger_llm(self):
        """钩子/视角这类主观项：只报告，不自动修（自动修容易把文风改平）。"""
        plan = plan_repair([
            ContractResult(item_id="hook", severity=SEVERITY_STYLE, ok=False, detail="钩子没落上"),
            ContractResult(item_id="cast", severity=SEVERITY_STYLE, ok=False, detail="周婷未出场"),
        ])
        assert plan.kind == "report-only"
        assert plan.reason == "no-hard-failure"
        assert set(plan.item_ids) == {"hook", "cast"}

    def test_hard_failure_triggers_revise(self):
        plan = plan_repair([ContractResult(item_id="length", severity=SEVERITY_HARD, ok=False,
                                           detail="字数=3354，要求 1800~2200")], _contract())
        assert plan.kind == "revise" and plan.cost == "llm"
        assert "1800~2200" in plan.instruction

    def test_style_failures_are_not_in_the_instruction(self):
        """定点修：硬伤进指令，风格项不进（避免修订者顺手大改）。"""
        plan = plan_repair([
            ContractResult(item_id="length", severity=SEVERITY_HARD, ok=False, detail="字数=3354"),
            ContractResult(item_id="hook", severity=SEVERITY_STYLE, ok=False, detail="钩子没落上"),
        ], _contract())
        assert "1800~2200" in plan.instruction
        assert "钩子" not in plan.instruction

    def test_budget_is_one_llm_call_per_chapter(self):
        assert MAX_LLM_REPAIRS_PER_CHAPTER == 1
        assert budget_allows(0) is True
        assert budget_allows(1) is False


class TestInstruction:
    def test_story_event_instruction_quotes_the_outline(self):
        text = build_repair_instruction(
            [ContractResult(item_id="story_event", severity=SEVERITY_HARD, ok=False, detail="x")], _contract(),
        )
        assert "陈默第一次进冷库" in text

    def test_foreshadow_instruction_carries_the_seed(self):
        text = build_repair_instruction(
            [ContractResult(item_id="foreshadow_setup_0", severity=SEVERITY_HARD, ok=False, detail="x")],
            _contract(),
        )
        assert "老赵的搪瓷缸子" in text

    def test_hero_name_instruction_carries_the_canonical_name(self):
        text = build_repair_instruction(
            [ContractResult(item_id="hero_name", severity=SEVERITY_HARD, ok=False, detail="x")], _contract(),
        )
        assert "陈默" in text

    def test_unknown_item_falls_back_to_its_own_detail(self):
        """没有专用话术的条目：退回原始描述，不猜、不丢。"""
        text = build_repair_instruction(
            [ContractResult(item_id="mystery", severity=SEVERITY_HARD, ok=False, detail="某条客观要求没达标")],
            _contract(),
        )
        assert "某条客观要求没达标" in text

    def test_missing_contract_does_not_crash(self):
        text = build_repair_instruction(
            [ContractResult(item_id="story_event", severity=SEVERITY_HARD, ok=False, detail="兜底描述")],
            None,
        )
        assert text  # 退回 detail，不抛异常


class TestRepairChapter:
    """端到端：核对 → 路由 → 定向修订 → 复检 → 变好才落盘。"""

    def _seed(self, body: str) -> int:
        with SessionLocal() as db:
            story = Story(id=1, user_id=1, title="测试书")
            db.add(story)
            db.commit()
            db.add(Chapter(user_id=1, story_id=1, volume_id=1, chapter_number=3,
                           title="冷库", novel_content=f"<p>{body}</p>"))
            db.commit()
        return 1

    def _long_missing_contract(self) -> str:
        return "\n\n".join(["林岚在街上走。" * 10] * 26)

    @pytest.mark.asyncio
    async def test_dry_run_reports_without_llm(self):
        from app.services import chapter_repair

        self._seed("陈默在街上走。" * 40)
        with patch("app.services.chapter_writer.patch_chapter_body", AsyncMock()) as reviser, \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            result = await chapter_repair.repair_chapter(
                1, 3, cfg=object(), user_id=1, dry_run=True,
            )
        assert result["ok"] and result["changed"] is False
        reviser.assert_not_called()
        assert result["before"]["hard_failed"]  # 干跑也要说清差什么

    @pytest.mark.asyncio
    async def test_repair_commits_only_when_better(self):
        from app.services import chapter_repair

        original = self._long_missing_contract()
        self._seed(original)
        required = "陈默第一次进冷库，发现门锁被人动过。老赵的搪瓷缸子放在架子上。"
        fixed = original + "\n\n" + required
        with patch(
            "app.services.chapter_writer.patch_chapter_body",
            AsyncMock(return_value=ChapterPatchResult(fixed, operations=1)),
        ) as reviser, \
             patch("app.services.chapter_quality_controller.paired_drift", return_value=0.0), \
             patch("app.core.background.spawn", lambda coro, **k: coro.close()), \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            result = await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)

        assert reviser.await_count == 1, "硬伤只修一次"
        assert result["changed"] is True and result["accept_reason"] == "hard-improved", (
            result.get("plan_reason"), result.get("regressions"),
            result.get("before"), result.get("after"),
        )
        with SessionLocal() as db:
            saved = db.query(Chapter).filter_by(story_id=1, chapter_number=3).first()
            assert "门锁被人动过" in (saved.novel_content or ""), "修好的稿要真的落库"
        # 修前修后的结论都在返回值里（前端据此显示「修好了什么」）
        assert result["after"]["hard_failed"] < result["before"]["hard_failed"]

    @pytest.mark.asyncio
    async def test_repair_rejects_author_edit_during_model_call(self):
        from app.services import chapter_repair

        self._seed(self._long_missing_contract())

        async def revise_and_edit(*args, **kwargs):
            with SessionLocal() as db:
                chapter = db.query(Chapter).filter_by(story_id=1, chapter_number=3).one()
                chapter.novel_content = "<p>作者在修复期间保存的新稿</p>"
                db.commit()
            return ChapterPatchResult(_clean_body(), operations=1)

        with patch("app.services.chapter_writer.patch_chapter_body", side_effect=revise_and_edit), \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            with pytest.raises(Conflict):
                await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)

        with SessionLocal() as db:
            chapter = db.query(Chapter).filter_by(story_id=1, chapter_number=3).one()
            assert chapter.novel_content == "<p>作者在修复期间保存的新稿</p>"
            assert db.query(ChapterRevision).filter_by(chapter_id=chapter.id).count() == 0

    @pytest.mark.asyncio
    async def test_repair_discards_worse_revision(self):
        """修完更差（硬伤没少、表达层更多）→ 不落盘，原稿保留。"""
        from app.services import chapter_repair

        original = self._long_missing_contract()
        self._seed(original)
        with patch("app.services.chapter_writer.patch_chapter_body",
                          AsyncMock(return_value=ChapterPatchResult("陈默在街上走。" * 40, operations=1))) as reviser, \
             patch.object(chapter_repair, "commit_chapter_html") as commit, \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            result = await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)

        assert result["changed"] is False
        assert result["plan_reason"] in (
            "revision-unchanged", "no-improvement", "quality-regressed",
        )
        commit.assert_not_called()
        assert reviser.await_count <= 1

    @pytest.mark.asyncio
    async def test_repeated_paid_repair_on_same_source_hits_persistent_cooldown(self):
        """模型没有改出可用稿时，连续点「修这一章」不能反复扣费。"""
        from app.services import chapter_repair

        original = self._long_missing_contract()
        self._seed(original)
        reviser = AsyncMock(return_value=ChapterPatchResult(original, operations=1))
        with patch("app.services.chapter_writer.patch_chapter_body", reviser), \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            first = await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)
            second = await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)

        assert first["plan_reason"] == "revision-unchanged"
        assert second["plan_reason"] == "repair-cooldown"
        assert reviser.await_count == 1

    @pytest.mark.asyncio
    async def test_repair_skips_llm_when_only_style_fails(self):
        from app.services import chapter_repair

        body = _clean_body()
        assert _hard_failed(body) == [], "前提：这一稿硬伤全达标（否则测的不是风格项）"
        self._seed(body)
        with patch("app.services.chapter_writer.patch_chapter_body", AsyncMock()) as reviser, \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            result = await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)

        assert result["changed"] is False
        reviser.assert_not_called()
        assert result["plan_reason"] in ("no-hard-failure", "nothing-failed")

    @pytest.mark.asyncio
    async def test_large_underlength_gap_is_not_patched_without_llm(self):
        from app.services import chapter_repair

        self._seed("陈默在街上走。" * 100)
        with patch("app.services.chapter_writer.expand_chapter_body", AsyncMock()) as expander, \
             patch("app.services.chapter_writer.patch_chapter_body", AsyncMock()) as patcher, \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            result = await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)

        assert result["changed"] is False
        assert result["plan_reason"] == "underlength-gap-too-large"
        expander.assert_not_called()
        patcher.assert_not_called()

    @pytest.mark.asyncio
    async def test_missing_chapter_reports_error(self):
        from app.services import chapter_repair

        with patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)):
            result = await chapter_repair.repair_chapter(1, 99, cfg=object(), user_id=1)
        assert result["ok"] is False and "作品不存在" in result["error"]


class TestDeterministicNameFix:
    """零成本手段①：整章主角名写岔 → 确定性替换，一次 LLM 都不花。

    这一组测试的重点不是「能替」，而是**什么时候不替**：替错名字比留着错名字更糟
    （会把另一个真角色的话安到主角头上），所以三条排除判据各配一条反向用例。
    """

    def _plan(self, body: str, bp: dict | None = None, bible: dict | None = None):
        contract = build_chapter_contract(
            story_id=1, chapter_number=3, bp=bp or BP, bible=bible or BIBLE,
            story=_Story(), target_words=2000,
        )
        failed = [r for r in check_contract(body, contract) if not r.ok]
        return plan_repair(failed, contract, body=body)

    def test_consistent_typo_is_replaced_for_free(self):
        body = "陈墨第一次进冷库，发现门锁被人动过。" * 30
        plan = self._plan(body)
        assert plan.kind == "rename" and plan.cost == "free"
        assert plan.reason == "name-typo-deterministic"
        fixed = plan.extra["body"]
        assert "陈墨" not in fixed and fixed.count("陈默") == body.count("陈墨")
        assert "陈默" in plan.instruction and "陈墨" in plan.instruction

    def test_registered_character_name_is_never_replaced(self):
        """正文里的近形字若是**另一个登记角色**，绝不能替 —— 退回付费路径。"""
        bp = {
            **BP,
            "characters_state": [{"name": "陈默"}, {"name": "陈墨"}],
        }
        body = "陈墨第一次进冷库，发现门锁被人动过。" * 30
        plan = self._plan(body, bp=bp)
        assert plan.kind == "revise" and plan.cost == "llm"

    def test_variant_that_is_a_substring_of_a_registered_name_is_not_replaced(self):
        """「陈墨」是登记角色「陈墨白」的一部分 → 大概率在写那个人，不能替成「陈默」。"""
        bp = {**BP, "characters_state": [{"name": "陈默"}, {"name": "陈墨白"}]}
        body = "陈墨第一次进冷库，发现门锁被人动过。" * 30
        plan = self._plan(body, bp=bp)
        assert plan.kind != "rename"

    def test_single_occurrence_is_not_enough(self):
        """只出现一次：可能是排版/引用，不是「整章写岔」，不猜。

        注意正文里不能有规范名（那是更靠前的守卫），否则这条测的就不是次数阈值了。
        """
        body = ("入夜后冷库的灯灭了，他在门口站了很久许久。" * 30) + "陈墨第一次进冷库，发现门锁被人动过。"
        assert "陈默" not in body
        plan = self._plan(body)
        assert plan.kind != "rename"

    def test_two_competing_typos_are_not_guessed(self):
        """两种错法各占一半 → 没有稳定写法，不猜（错替会改乱正文）。"""
        body = ("陈墨第一次进冷库，发现门锁被人动过。陈辰第一次进冷库，发现门锁被人动过。") * 20
        plan = self._plan(body)
        assert plan.kind != "rename"

    def test_correct_body_is_left_alone(self):
        plan = self._plan(_clean_body())
        assert plan.kind != "rename" and "body" not in plan.extra, "没病不能乱改正文"

    def test_unrelated_hard_failure_still_goes_to_llm(self):
        """名字没问题、只是字数超了 → 确定性手段无能为力，照旧定向修订。"""
        plan = self._plan(_clean_body() * 2)
        assert plan.kind == "revise" and plan.cost == "llm"

    def test_one_char_hero_name_skips_deterministic_path(self):
        """单字主角名（如「云」）：近形窗口几乎必撞车，直接不做确定性替换。"""
        bp = {**BP, "characters_state": [{"name": "云"}]}
        bible = {"protagonist": {"name": "云"}, "word_count": 2000}
        body = ("玄第一次进冷库，发现门锁被人动过。" * 30)
        plan = self._plan(body, bp=bp, bible=bible)
        assert plan.kind != "rename"

    @pytest.mark.asyncio
    async def test_repair_button_uses_free_path_without_llm(self):
        """端到端：名字写岔的那一章，「修这一章」不该调 LLM，且改名要落库。"""
        from app.services import chapter_repair

        with SessionLocal() as db:
            db.add(Story(id=1, user_id=1, title="测试书"))
            db.commit()
            db.add(Chapter(user_id=1, story_id=1, volume_id=1, chapter_number=3,
                           title="冷库", novel_content=f"<p>{'陈墨第一次进冷库，发现门锁被人动过。' * 30}</p>"))
            db.commit()

        with patch("app.services.chapter_writer.patch_chapter_body", AsyncMock()) as reviser, \
             patch("app.core.background.spawn", lambda coro, **k: coro.close()), \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            result = await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)

        assert result["changed"] is True and result["cost"] == "free"
        assert result["plan_kind"] == "rename"
        reviser.assert_not_called()
        with SessionLocal() as db:
            saved = db.query(Chapter).filter_by(story_id=1, chapter_number=3).first()
            assert "陈默" in (saved.novel_content or "") and "陈墨" not in (saved.novel_content or "")
