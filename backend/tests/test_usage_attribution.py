"""用量归属与用途记账回归（2026-09-22 P2a）。

作者要能回答两个问题：「这一章花了多少钱、花在哪儿」和「为什么等了这么久」。
所以测试盯三件事：
1. 归属真的落到章上 —— 写作/修订/修复三条链路产生的 LLM 调用都要挂在具体章，
   而不是 story 级或干脆没有归属（历史上有 89/95 章查不到成本）；
2. 用途真的分得开 —— 同一章里「写正文」和「按意见改」是两笔账，不能都记成 draft；
3. 失败也记账 —— 上游 429/超时一个 token 都没吐，但作者等的那段时间是真实成本，
   账面上必须有 success=False 的一行，否则「失败三次才成功」看起来跟「一次成功」一样。
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.core.database import Base, SessionLocal, engine
from app.services import chapter_repair, usage_tracker as ut
from app.models.usage import UsageLog
from shared.models.chapter import Chapter
from shared.models.story import Story


@pytest.fixture(autouse=True)
def _fresh_db():
    Base.metadata.create_all(engine)
    # 整套跑时内存库是共享的：上个模块留下的行会让「本章只记一笔」看起来像两笔，
    # 所以先把账本和主体数据清干净，再让用例自己 seed。
    with SessionLocal() as db:
        db.query(UsageLog).delete()
        db.query(Chapter).delete()
        db.query(Story).delete()
        db.commit()
    yield
    Base.metadata.drop_all(engine)


def _seed_chapter(number: int = 3) -> int:
    with SessionLocal() as db:
        db.add(Story(id=1, user_id=1, title="测试书"))
        db.commit()
        db.add(Chapter(user_id=1, story_id=1, volume_id=1, chapter_number=number,
                       title="冷库", novel_content="<p>旧稿</p>"))
        db.commit()
    return number


def _rows() -> list[UsageLog]:
    with SessionLocal() as db:
        return list(db.scalars(select(UsageLog)).all())


def _fake_llm_recording(*, tokens: int = 30):
    """替身 LLM 调用：像真实链路那样按当前 contextvar 归属来记一笔账。

    这样断言的是「归属信息能一路走到数据库」，而不是只断言某个 contextmanager 被调用。
    """
    async def _record(provider: str = "deepseek", model: str = "deepseek-chat") -> None:
        ut.record_usage(provider=provider, model=model,
                        prompt_tokens=tokens, completion_tokens=tokens, duration_ms=1_000)

    return _record


def _as_stream(record):
    """把记账函数伪装成异步流式生成器（stream_with_system 的形状）。"""
    async def _stream(*args, **kwargs):
        await record()
        yield "正文第一句。"
        yield "正文第二句。"

    return _stream


def _set_writer_scope(story_id: int, chapter_number: int):
    from app.services.usage_tracker import UsageScope, usage_scope_ctx

    usage_scope_ctx.set(
        UsageScope(story_id=story_id, chapter_number=chapter_number, purpose="draft")
    )


class TestDraftAttribution:
    """写正文：归属到章，用途 draft。"""

    @pytest.mark.asyncio
    async def test_stream_chapter_body_records_draft_on_that_chapter(self):
        from app.services.chapter_writer import stream_chapter_body
        from app.services import text_model

        _seed_chapter(3)
        _set_writer_scope(1, 3)
        record = _fake_llm_recording()

        with patch.object(text_model, "stream_with_system", _as_stream(record)):
            await stream_chapter_body(
                cfg=object(), chapter_title="冷库", chapter_summary="陈默第一次进冷库",
                guidance="", run_quality_gate=False,
            )

        rows = _rows()
        assert len(rows) == 1, f"写正文应恰好记一笔，实际 {len(rows)}"
        assert rows[0].chapter_id is not None, "账面必须能指到具体哪一章"
        assert rows[0].purpose == "draft"
        assert rows[0].duration_ms == 1_000  # 耗时跟 token 同排一行

    @pytest.mark.asyncio
    async def test_revise_labels_revise_not_draft(self):
        """自动修订发生在外层 draft 作用域内：这次调用必须收窄成 revise。"""
        from app.services.chapter_writer import revise_chapter_body
        from app.services import text_model

        _seed_chapter(3)
        _set_writer_scope(1, 3)  # 外层：整章按「写」算
        record = _fake_llm_recording()
        fixed_body = "改好的正文。陈默推开冷库门，门锁上有新划痕。" * 10  # 修订短于 200 字会被判失败
        with patch.object(text_model, "complete_chat", AsyncMock()) as cc:
            async def _complete(*args, **kwargs):
                await record()
                return fixed_body
            cc.side_effect = _complete
            revised = await revise_chapter_body(
                object(), "旧正文", ["字数不足"], chapter_title="冷库",
            )

        assert revised == fixed_body
        rows = _rows()
        assert len(rows) == 1
        assert rows[0].purpose == "revise", "修订的钱不能跟首次落稿混成一笔"
        assert rows[0].chapter_id is not None
        # 退出修订作用域后外层用途还原，后续调用仍算「写」
        assert ut.usage_scope_ctx.get().purpose == "draft"


class TestRepairAttribution:
    """UI「修这一章」按钮与流水线自动修：走同一条链路，同样归属到章。"""

    @pytest.mark.asyncio
    async def test_repair_declares_scope_before_calling_reviser(self):
        BP = {
            "characters_state": [{"name": "陈默"}],
            "acts": [{"volumes": [{"chapters": [
                {"number": 3, "story": "陈默第一次进冷库，发现门锁被人动过"},
            ]}]}],
        }
        BIBLE = {"protagonist": {"name": "陈默"}, "word_count": 2000}
        # 字数达标但缺章纲事件/主角名，plan 才会路由到定向补丁
        long_missing_contract = "\n\n".join(["林岚在街上走。" * 10] * 26)
        with SessionLocal() as db:
            db.add(Story(id=1, user_id=1, title="测试书"))
            db.commit()
            db.add(Chapter(user_id=1, story_id=1, volume_id=1, chapter_number=3,
                           title="冷库", novel_content=long_missing_contract))
            db.commit()

        seen: dict = {}

        async def _spy_reviser(*args, **kwargs):
            from app.services.chapter_writer import ChapterPatchResult

            scope = ut.usage_scope_ctx.get()
            seen["scope"] = scope
            await _fake_llm_recording()()  # 像真实修订一样按归属记账
            return ChapterPatchResult(long_missing_contract, operations=1)

        with patch("app.services.chapter_writer.patch_chapter_body", AsyncMock(side_effect=_spy_reviser)), \
             patch("app.services.conversation_tools.anchors._bible_word_count", AsyncMock(return_value=2000)), \
             patch("app.services.blueprint_service.get_story_blueprint", return_value=BP), \
             patch("app.services.story_service.get_story_bible", return_value=BIBLE):
            await chapter_repair.repair_chapter(1, 3, cfg=object(), user_id=1)

        scope = seen["scope"]
        assert scope is not None, "修复链路此前归属为空，账面看不见是哪一章花的钱"
        assert (scope.story_id, scope.chapter_number) == (1, 3)
        rows = _rows()
        assert rows and rows[0].chapter_id is not None
        assert rows[0].purpose == "revise", "修这一章是「改」，不是「写」"


class TestFailureAccounting:
    """失败记账：账面必须能区分「一次成功」与「失败三次才成功」。"""

    def test_llm_failure_row_carries_time_and_reason(self):
        _seed_chapter(3)
        _set_writer_scope(1, 3)
        ut.record_usage(
            provider="deepseek", model="deepseek-chat",
            prompt_tokens=0, completion_tokens=0,
            duration_ms=30_000, success=False, error="UpstreamError: 429 rate limited",
        )
        row = _rows()[0]
        assert row.success is False
        assert row.tokens == 0
        assert row.duration_ms == 30_000
        assert row.purpose == "draft"       # 失败那一次也是在写正文
        assert row.chapter_id is not None
        assert "429" in (row.error or "")
