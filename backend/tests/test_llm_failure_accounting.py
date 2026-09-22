"""LLM 层「失败也记账」的守卫（2026-09-22 P2a）。

记账写在 text_model 的调度器上（_usage_accounted），因为只有那里知道这次调用到底
成功没有、花了多久。这段代码看不见摸不着，坏掉的表现是「账面永远是岁月静好」——
所以这里直接拿装饰器本身开刀，盯四件事：

1. 失败留痕：抛错也要落一行 success=False，带错误摘要与耗时（0 token 也是成本）；
2. 不重复记：内部退避重试会让装饰器嵌套，一次失败只能记一条；
3. 不误记：用户主动停（下游 break → GeneratorExit）不算失败，否则「我停了」混进失败率；
4. 归属照样带过去：失败行同样要挂在章节+用途上，否则「哪一章总在失败」查不出来。
"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.core.constants import SINGLE_USER_ID
from app.core.database import Base, SessionLocal, engine
from app.exceptions import UpstreamError
from app.models.usage import UsageLog
from app.services import text_model as tm
from app.services.usage_tracker import UsageScope, usage_scope_ctx
from shared.models.chapter import Chapter
from shared.models.story import Story

CFG = tm.TextModelConfig(
    base_url="http://test.local/v1", model="test-model", api_key="test",
    display_name="测试通道",
)


@pytest.fixture(autouse=True)
def _fresh_db():
    Base.metadata.create_all(engine)
    # 共享内存库里先把上一模块留下的行清掉，否则这里 INSERT 主键会撞车。
    with SessionLocal() as db:
        db.query(UsageLog).delete()
        db.query(Chapter).delete()
        db.query(Story).delete()
        db.commit()
        db.add(Story(id=1, user_id=SINGLE_USER_ID, title="测试书"))
        db.commit()
        db.add(Chapter(id=11, user_id=SINGLE_USER_ID, story_id=1, volume_id=1,
                       chapter_number=3, title="冷库", novel_content="<p>正文</p>"))
        db.commit()
    yield


def _rows() -> list[UsageLog]:
    with SessionLocal() as db:
        return list(db.scalars(select(UsageLog)).all())


@pytest.fixture(autouse=True)
def _scoped_chapter():
    """像写作链路一样，调用前先声明归属（第 1 部作品的第 3 章，用途=写）。"""
    token = usage_scope_ctx.set(UsageScope(story_id=1, chapter_number=3, purpose="draft"))
    yield
    usage_scope_ctx.reset(token)


# ── 被装饰的假调度器：形状与真实 stream_with_system / complete_chat 一致 ──

@tm._usage_accounted
async def _boom(cfg: tm.TextModelConfig, *args, **kwargs):
    raise UpstreamError("429 rate limited")


@tm._usage_accounted
async def _boom_stream(cfg: tm.TextModelConfig, *args, **kwargs):
    yield "半句正文"          # 已下发内容后上游断线
    raise UpstreamError("上游连接中断")


@tm._usage_accounted
async def _ok_stream(cfg: tm.TextModelConfig, *args, **kwargs):
    yield "正文"
    # 真实实现是流结束后由 _record_usage 落成功行
    tm._record_usage(cfg, 100, 200)


@tm._usage_accounted
async def _outer_retry(cfg: tm.TextModelConfig, *args, **kwargs):
    """模拟流式 400 退避：外层失败后递归调内层（内层已在自己的计时里）。"""
    async for chunk in _ok_stream(cfg):
        yield chunk


@tm._usage_accounted
async def _nested_failure(cfg: tm.TextModelConfig, *args, **kwargs):
    await _boom(cfg)


@tm._usage_accounted
async def _no_cfg(*args, **kwargs):
    raise UpstreamError("没有配置对象，无从记账")


class TestFailureRow:
    @pytest.mark.asyncio
    async def test_failed_call_is_recorded_with_time_and_reason(self):
        with pytest.raises(UpstreamError):
            await _boom(CFG)

        rows = _rows()
        assert len(rows) == 1
        row = rows[0]
        assert row.success is False
        assert row.tokens == 0
        assert row.model == "test-model"
        assert row.provider == "测试通道"
        assert row.duration_ms is not None, "白等的时间必须记下来"
        assert "UpstreamError" in (row.error or "") and "429" in (row.error or "")

    @pytest.mark.asyncio
    async def test_failure_keeps_chapter_and_purpose_attribution(self):
        with pytest.raises(UpstreamError):
            await _boom(CFG)

        row = _rows()[0]
        assert row.purpose == "draft", "失败行也要说清当时在干什么"
        assert row.chapter_id is not None, "「哪一章总在失败」必须查得出来"

    @pytest.mark.asyncio
    async def test_stream_failure_after_partial_output_is_recorded(self):
        """已吐半句再断线：内容作废重来，这一次的钱和时间照样要记。"""
        with pytest.raises(UpstreamError):
            async for _ in _boom_stream(CFG):
                pass

        rows = _rows()
        assert len(rows) == 1 and rows[0].success is False

    @pytest.mark.asyncio
    async def test_success_path_records_one_row_with_duration(self):
        async for _ in _ok_stream(CFG):
            pass
        rows = _rows()
        assert len(rows) == 1
        assert rows[0].success is True and rows[0].tokens == 300
        assert rows[0].duration_ms is not None


class TestNoDoubleCounting:
    @pytest.mark.asyncio
    async def test_nested_failure_records_once(self):
        """内外两层都抛错（递归重试的真实形状）→ 只能记一条。"""
        with pytest.raises(UpstreamError):
            await _nested_failure(CFG)
        assert len(_rows()) == 1

    @pytest.mark.asyncio
    async def test_inner_success_inside_outer_call_records_once(self):
        async for _ in _outer_retry(CFG):
            pass
        rows = _rows()
        assert len(rows) == 1
        assert rows[0].success is True

    @pytest.mark.asyncio
    async def test_call_without_cfg_does_not_crash(self):
        """记账失败绝不能反过来打断主链路：找不到 cfg 就静默跳过。"""
        with pytest.raises(UpstreamError):
            await _no_cfg()
        assert _rows() == []


class TestClientStopIsNotFailure:
    @pytest.mark.asyncio
    async def test_downstream_break_is_not_logged_as_failure(self):
        """用户点「停止」→ 下游 break → GeneratorExit：记成失败会把「我停的」混进失败率。"""
        agen = _boom_stream(CFG)
        assert await agen.__anext__() == "半句正文"
        await agen.aclose()
        assert _rows() == []

    @pytest.mark.asyncio
    async def test_cancelled_error_is_not_logged_as_failure(self):
        """调用被取消（超时/切页）同样不算失败，但计时必须复位，不能污染下一次调用。"""
        @tm._usage_accounted
        async def _slow(cfg: tm.TextModelConfig):
            await asyncio.sleep(30)

        task = asyncio.create_task(_slow(CFG))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert _rows() == []
        # 计时已复位：下一次调用从头计时，不会把上一次被取消的时长算进来
        assert tm._elapsed_ms() is None
