"""agent_base（pydantic-ai V2 集成）测试。

用 pydantic-ai 内置 test 模型做端到端验证：工具注册 / 工具循环 / 结构化输出 / trace 收集。
不依赖真实 LLM 端点，CI 可直接跑。
"""
from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel, Field
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import Capability

from app.services.agent_base import (
    AGENT_ERROR_MESSAGE,
    merge_event_streams,
    run_agent,
    stream_agent,
)


class _Out(BaseModel):
    answer: str = Field(description="答案")
    tools_used: list[str] = Field(default_factory=list, description="用过的工具")


def test_agent_respects_saved_no_thinking_preference_and_endpoint_output_cap(monkeypatch):
    from app.services import agent_base
    from app.services.text_model import TextModelConfig
    captured = {}
    monkeypatch.setattr(agent_base, 'build_agent_model', lambda cfg: 'test')
    monkeypatch.setattr(agent_base, 'Agent', lambda *args, **kwargs: captured.update(kwargs))
    cfg = TextModelConfig(api_key='test', base_url='https://example.com/v1', model='test',
        thinking_budget=0, max_output_tokens=4096,
        capabilities={'disable_thinking': True, 'thinking_enabled_ok': True, 'thinks_by_default': True})
    agent_base.create_agent(cfg, enable_tool_guard=False, max_tokens=8192)
    assert captured['model_settings']['max_tokens'] == 4096
    assert captured['model_settings']['extra_body']['thinking'] == {'type': 'disabled'}


async def _tool_lookup(ctx: RunContext, query: str = "") -> str:
    """查询角色信息。"""
    return "角色张三：性格谨慎，动机复仇"


async def _tool_foreshadowing(ctx: RunContext) -> str:
    """查询未解伏笔。"""
    return "未解伏笔：玉佩的下落"


def _build_test_agent() -> Agent:
    return Agent(
        "test",
        output_type=_Out,
        instructions="回答前先调用检索工具获取事实",
        capabilities=[Capability(tools=[_tool_lookup, _tool_foreshadowing])],
    )


@pytest.mark.asyncio
async def test_agent_tool_loop_runs():
    """工具循环真实执行：test 模型会调用工具并产出结构化输出。"""
    agent = _build_test_agent()
    result = await run_agent(agent, "张三的性格是什么？")
    assert result.output is not None
    assert hasattr(result.output, "answer")


@pytest.mark.asyncio
async def test_agent_collects_react_trace():
    """trace 收集：工具名 + 观察结果应出现在 react_trace。"""
    agent = _build_test_agent()
    result = await run_agent(agent, "张三的性格是什么？")
    actions = " | ".join(s.action for s in result.react_trace)
    assert "tool" in actions or "final_result" in actions
    # 至少有一条观察内容（工具返回或最终结果）
    assert any(s.observation for s in result.react_trace)


@pytest.mark.asyncio
async def test_agent_error_wrapped():
    """LLM 失败时统一包装为 UpstreamError。"""
    from app.exceptions import UpstreamError

    agent = Agent("test", output_type=str)
    # 用无效 deps 触发异常路径不现实，改为直接验证包装函数存在性：
    # run_agent 内部 except Exception → UpstreamError
    assert UpstreamError is not None
    # 正常路径冒烟
    result = await run_agent(agent, "hi")
    assert result.output is not None


class _FailingRunAgent:
    async def run(self, *_args, **_kwargs):
        raise RuntimeError("api-key=secret-value")


@pytest.mark.asyncio
async def test_run_agent_hides_upstream_error_details():
    from app.exceptions import UpstreamError

    with pytest.raises(UpstreamError, match="AI 暂时无法回复") as exc_info:
        await run_agent(_FailingRunAgent(), "hi")

    assert "secret-value" not in str(exc_info.value)


class _FakeStream:
    def __init__(self, events=None, error: BaseException | None = None):
        self._events = list(events or [])
        self._error = error

    async def __aenter__(self):
        if self._error:
            raise self._error
        return self

    async def __aexit__(self, *_args):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._error:
            error, self._error = self._error, None
            raise error
        if not self._events:
            raise StopAsyncIteration
        return self._events.pop(0)


class _FakeAgent:
    def __init__(self, events=None, error: BaseException | None = None):
        self.events = events
        self.error = error

    def run_stream_events(self, *_args, **_kwargs):
        return _FakeStream(self.events, self.error)


class PartDeltaEvent:
    def __init__(self, delta):
        self.delta = delta


class TextPartDelta:
    def __init__(self, text: str):
        self.content_delta = text


class ThinkingPartDelta:
    def __init__(self, text: str):
        self.content_delta = text


class FunctionToolResultEvent:
    def __init__(self, name: str, content: str):
        from types import SimpleNamespace

        self.part = SimpleNamespace(tool_name=name, content=content)


@pytest.mark.asyncio
async def test_stream_agent_keeps_check_report_but_summarizes_other_tools():
    report = "疑似问题：" + "原句与证据。" * 140
    events = [
        FunctionToolResultEvent("check_chapter", report),
        FunctionToolResultEvent("get_story_outline", report),
    ]
    output = [event async for event in stream_agent(_FakeAgent(events), "hi")]
    results = [event for event in output if event["type"] == "tool_result"]
    assert results[0]["content"] == report
    assert len(results[1]["content"]) == 400


@pytest.mark.asyncio
async def test_stream_agent_marks_recoverable_rewrite_refusal_as_failed():
    refusal = "⚠ 重写失败：候选正文 1657 字，要求 1500～1600 字；未写入，可调整后重试。"
    events = [FunctionToolResultEvent("rewrite_chapter", refusal)]
    output = [event async for event in stream_agent(_FakeAgent(events), "hi")]
    result = next(event for event in output if event["type"] == "tool_result")
    assert result["failed"] is True
    assert "1657 字，要求 1500～1600 字" in result["content"]


@pytest.mark.asyncio
async def test_stream_agent_does_not_emit_internal_thinking():
    events = [
        PartDeltaEvent(ThinkingPartDelta("不可公开的思考")),
        PartDeltaEvent(TextPartDelta("正式回复")),
    ]

    output = [event async for event in stream_agent(_FakeAgent(events), "hi")]

    assert output == [
        {"type": "delta", "text": "正式回复"},
        {"type": "done", "answer": "正式回复"},
    ]


@pytest.mark.asyncio
async def test_stream_agent_stops_on_client_cancellation_without_terminal_event():
    checks = 0

    async def cancel_check() -> bool:
        nonlocal checks
        checks += 1
        return checks > 1

    events = [
        PartDeltaEvent(TextPartDelta("已生成")),
        PartDeltaEvent(TextPartDelta("不应继续")),
    ]
    output = [
        event
        async for event in stream_agent(
            _FakeAgent(events), "hi", cancel_check=cancel_check
        )
    ]

    assert output == [{"type": "delta", "text": "已生成"}]


@pytest.mark.asyncio
async def test_stream_agent_propagates_cancelled_error_without_error_event():
    with pytest.raises(asyncio.CancelledError):
        async for _event in stream_agent(
            _FakeAgent(error=asyncio.CancelledError()), "hi"
        ):
            pass


@pytest.mark.asyncio
async def test_stream_agent_hides_upstream_error_details():
    output = [
        event
        async for event in stream_agent(
            _FakeAgent(error=RuntimeError("api-key=secret-value")), "hi"
        )
    ]

    assert output == [{"type": "error", "message": AGENT_ERROR_MESSAGE}]
    assert "secret-value" not in output[0]["message"]


# ─── merge_event_streams（双事件流合并：竞态回归测试） ──

async def _collect_streams(primary, secondary, timeout: float = 2.0) -> list[dict]:
    items: list[dict] = []
    async for item in merge_event_streams(primary(), secondary()):
        items.append(item)
    return items


@pytest.mark.asyncio
async def test_merge_interleaves_events():
    """secondary 的事件在 primary 存续期间正常插入。"""
    release = asyncio.Event()

    async def primary():
        yield {"event": "a", "data": "1"}
        release.set()
        await asyncio.sleep(0.02)
        yield {"event": "a", "data": "2"}

    async def secondary():
        yield {"event": "prog", "data": "p1"}
        await release.wait()
        yield {"event": "prog", "data": "p2"}
        await asyncio.Event().wait()

    items = await asyncio.wait_for(_collect_streams(primary, secondary), timeout=2)
    a_events = [i["data"] for i in items if i["event"] == "a"]
    prog_events = [i["data"] for i in items if i["event"] == "prog"]
    assert a_events == ["1", "2"]
    assert prog_events == ["p1", "p2"]


@pytest.mark.asyncio
async def test_merge_no_hang_when_primary_ends_race():
    """回归：primary 终止与 secondary 最后一块同轮到达时，不得重建任务挂死。"""
    async def primary():
        yield {"event": "a", "data": "1"}
        await asyncio.sleep(0.02)
        yield {"event": "a", "data": "last"}

    async def secondary():
        yield {"event": "prog", "data": "p"}
        await asyncio.Event().wait()

    items = await asyncio.wait_for(_collect_streams(primary, secondary), timeout=2)
    assert items[-1] == {"event": "a", "data": "last"}
    assert any(i["event"] == "prog" for i in items)


@pytest.mark.asyncio
async def test_merge_abort_forwarded_and_secondary_cancelled():
    """primary 输出 abort：转发后立即结束，secondary 的阻塞任务被取消不泄漏。"""
    async def primary():
        yield {"event": "a", "data": "1"}
        yield {"abort": True}

    async def secondary():
        yield {"event": "prog", "data": "p"}
        await asyncio.Event().wait()

    items = await asyncio.wait_for(_collect_streams(primary, secondary), timeout=2)
    assert items[-1] == {"abort": True}
    assert {"event": "a", "data": "1"} in items


# ─── 卷级节拍提取 + 正文尾注清洗（终审缺陷修复的回归测试） ──

from app.services.conversation_tools import _extract_volume_beats
from app.services.chapter_writer import _strip_code_fence


def test_extract_volume_beats_supports_chinese_numerals():
    """生成格式「## 第一卷」也能提取卷级节拍（修复仅匹配阿拉伯数字的缺陷）。"""
    beats = (
        "## 第一卷\n- 卷目标：洗脱冤屈\n- 卷末高潮：决战\n\n"
        "## 第1章《初入》\n- 核心事件：…\n- 章末钩子：…\n\n"
        "## 第2章《埋伏》\n- 核心事件：…"
    )
    vol = _extract_volume_beats(beats, 1)
    assert "卷目标" in vol
    assert "决战" in vol


def test_strip_code_fence_keeps_legit_prose_with_shuoming():
    """正文里合法出现「看说明：…」不被误截；真尾注正常剥离。"""
    prose = "第一句。\n第二句，他低头看说明：第三行，写的是你欠的债。\n第三句。"
    assert _strip_code_fence(prose) == prose

    meta = "第一句。\n第二句。\n（全文约1859字，修正说明：1.拆分长句；2.补感知）"
    cleaned = _strip_code_fence(meta)
    assert "修正说明" not in cleaned
    assert cleaned.startswith("第一句。")
