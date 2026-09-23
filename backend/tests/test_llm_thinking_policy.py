"""思考参数策略与空正文守卫的回归测试（2026-09-19 新增）。

背景（真实故障，均已复现）：
- 文本端点（火山 /api/coding + glm-5.3-flash）**拒绝** thinking.type=disabled：
  400 InvalidParameter "thinking.type `disabled` is not supported by this model"。
- 而 `disable_reasoning=True` 曾被硬编码在 4 个调用点（含写章节的节拍卡），
  于是每次调用都白付 2~3 轮重试（日志实测单请求 ~100 秒），
  且重试切到「启用思考」后，思考可能吃光输出预算 →
  **客户端收到空正文、HTTP 200、无任何 error 事件**，空章还会被落库
  （已发生：story 69 第 32 章正文 0 字）。

本文件锁住三件事：
1. 能力声明为「不能关思考」的端点，绝不发 disabled；
2. 未探测的端点保持历史行为（不发=行为不变，避免影响其他厂商）；
3. 正文为空必须抛错，不许静默成功。
"""
from __future__ import annotations

from app.services.text_model import (
    EmptyModelResponse,
    TextModelConfig,
    _apply_thinking_policy,
    _assert_text_yielded,
)


def _cfg(**kw) -> TextModelConfig:
    base = dict(
        base_url="https://ark.cn-beijing.volces.com/api/coding",
        model="glm-5.3-flash",
        api_key="test-key",
        protocol="anthropic",
        thinking_budget=2048,
    )
    base.update(kw)
    return TextModelConfig(**base)


def test_cannot_disable_thinking_never_sends_disabled() -> None:
    """该模型不能关思考 → 即使调用方要求关，也不许发 disabled（发了必然 400）。"""
    cfg = _cfg(capabilities={"disable_thinking": False})
    payload: dict = {"max_tokens": 1000}
    _apply_thinking_policy(payload, cfg, disable_reasoning=True, max_tokens=1000)
    assert payload.get("thinking", {}).get("type") != "disabled"


def test_unprobed_endpoint_keeps_legacy_behaviour() -> None:
    """未探测（capabilities 为 NULL）时保持历史行为，避免影响其它厂商端点。"""
    cfg = _cfg(capabilities=None)
    payload: dict = {"max_tokens": 1000}
    _apply_thinking_policy(payload, cfg, disable_reasoning=True, max_tokens=1000)
    assert payload["thinking"] == {"type": "disabled"}


def test_enabled_budget_preserves_text_headroom() -> None:
    """不能关思考时仍要限定预算，且正文预算不被思考吃掉。"""
    cfg = _cfg(capabilities={"disable_thinking": False}, max_output_tokens=8192)
    payload: dict = {"max_tokens": 1500}
    _apply_thinking_policy(payload, cfg, disable_reasoning=True, max_tokens=1500)
    assert payload["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert payload["max_tokens"] == 1500 + 2048


def test_openai_protocol_without_request_does_not_inject() -> None:
    """openai 协议不主动注入 thinking（兼容性差，由调用方显式要求）。"""
    cfg = _cfg(protocol="openai", capabilities=None)
    payload: dict = {"max_tokens": 1000}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=1000)
    assert "thinking" not in payload


def test_empty_text_raises() -> None:
    """正文为空必须抛错 —— 这是「静默空响应」的守门人。"""
    try:
        _assert_text_yielded(_cfg(), False)
    except EmptyModelResponse as exc:
        assert "空正文" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("空正文应抛 EmptyModelResponse")


def test_nonempty_text_passes() -> None:
    _assert_text_yielded(_cfg(), True)  # 不抛即通过


def test_empty_model_response_is_app_error() -> None:
    """必须是 AppError 子类，SSE 层（safe_sse）才会转成 event: error 人话事件。"""
    from shared.exceptions import AppError

    assert issubclass(EmptyModelResponse, AppError)


# ─── 输出上限的写入规则（2026-09-19 自查发现的真实回归） ────────────────
# 事故：探测用 32000 试通，就把端点上限从全局兜底 131,072 覆写成 32,000，
# 而它夹在 _output_cap() 之下 → 长章节被静默截断。规则必须区分「下界」与「上限」。


def test_floor_must_not_lower_existing_cap() -> None:
    from app.services.llm_probe import decide_max_output_tokens

    # 已有 131072，探测只证明「至少 32000 能过」→ 不许调低
    assert decide_max_output_tokens(131072, floor=32000, ceiling=None) == 131072


def test_floor_raises_none_cap() -> None:
    from app.services.llm_probe import decide_max_output_tokens

    assert decide_max_output_tokens(None, floor=262144, ceiling=None) == 262144


def test_ceiling_is_authoritative_and_may_lower() -> None:
    from app.services.llm_probe import decide_max_output_tokens

    # 上游明确拒绝并给出上限 → 权威值，允许下调（避免必然 400）
    assert decide_max_output_tokens(131072, floor=None, ceiling=16384) == 16384
    assert decide_max_output_tokens(None, floor=32000, ceiling=16384) == 16384


def test_unknown_keeps_current() -> None:
    from app.services.llm_probe import decide_max_output_tokens

    assert decide_max_output_tokens(8192, floor=None, ceiling=None) == 8192
    assert decide_max_output_tokens(None, floor=None, ceiling=None) is None


# ─── OpenAI 兼容面的流式收尾（对抗性审查实测发现的 S1 漏洞） ──────────────
# 漏洞：`data: [DONE]` 分支原本直接 return，跳过了用量记录与空正文守卫，
# 于是「HTTP 200 + 0 字 + 无报错」在 OpenAI 端点上原样存活
# ——而正文/修订槽位用的 deepseek-v4-pro 正是走 OpenAI 兼容面。
# 这条测试在修复前会失败（收到空列表而不抛错）。


class _FakeStream:
    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aread(self) -> bytes:
        return b""

    def raise_for_status(self) -> None:
        return None

    @property
    def status_code(self) -> int:
        return 200


class _FakeClient:
    lines: list[str] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def stream(self, *args, **kwargs) -> _FakeStream:
        return _FakeStream(type(self).lines)


def _run_openai_stream(monkeypatch, lines: list[str]) -> list[str]:
    import asyncio

    from app.services import text_model as tm

    _FakeClient.lines = lines
    monkeypatch.setattr(tm.httpx, "AsyncClient", _FakeClient)
    cfg = _cfg(protocol="openai", capabilities=None)

    async def go() -> list[str]:
        out = []
        async for chunk in tm.stream_with_system(
            [{"role": "user", "content": "hi"}], cfg, system_prompt="s", max_tokens=64
        ):
            out.append(chunk)
        return out

    return asyncio.run(go())


def test_openai_done_without_text_raises(monkeypatch) -> None:
    """只有 reasoning + [DONE] → 必须抛错，不能静默成功。"""
    import pytest

    with pytest.raises(EmptyModelResponse):
        _run_openai_stream(
            monkeypatch,
            [
                'data: {"choices":[{"delta":{"reasoning_content":"想"}}]}',
                "data: [DONE]",
            ],
        )


def test_openai_done_with_text_is_fine(monkeypatch) -> None:
    out = _run_openai_stream(
        monkeypatch,
        [
            'data: {"choices":[{"delta":{"content":"正文"}}]}',
            "data: [DONE]",
        ],
    )
    assert "".join(out) == "正文"


# ─── 输出上限的报错解析（对抗性审查实测：原实现会把非上限数字写进库） ──────
# 原实现「抓 4~7 位数字取最小」会把 input_tokens / TPM 限额当上限写库，
# 从而把 _output_cap() 调低、静默截断长章节。现在是白名单式（宁可 None）。


def test_parse_max_tokens_accepts_only_explicit_upper_bounds() -> None:
    from app.services.llm_probe import _parse_max_tokens_from_error as f

    assert f("must be less than or equal to 16384") == 16384
    assert f("supports at most 8192") == 8192
    assert f("maximum allowed is 32768") == 32768
    assert f("max_tokens must be <= 8192") == 8192
    assert f("上限 65536") == 65536


def test_parse_max_tokens_rejects_non_ceiling_numbers() -> None:
    from app.services.llm_probe import _parse_max_tokens_from_error as f

    # 输入 tokens 不是输出上限
    assert f("max_tokens exceeds the limit; input_tokens=2048") is None
    # 限流（TPM）不是单次输出上限
    assert f("max_tokens 262144 exceeds your tier limit 10000 TPM") is None
    assert f("max_tokens field is invalid") is None
    assert f("no numbers here") is None


# ─── 思考吃光正文预算（2026-09-23 真实故障：摘要与打分在现网不可用） ────────
# 现场：文本端点 glm-5.3-flash（火山 /api/coding，anthropic 协议）
#   capabilities: {"thinks_by_default": true, "disable_thinking": false}
#   users.thinking_budget = 0（用户没设思考预算）
# → 策略既不注入 enabled（预算为 0）、也关不掉思考（端点拒绝 disabled），
#   模型照样先思考，而 max_tokens 是「思考 + 正文」的总预算：
#   - 摘要 POST /chapters/{id}/writing-context/summarize 用 max_tokens=300 →
#     实测 4.3s 后抛 EmptyModelResponse，接口把 summary 填成 "" 返回 200，
#     作者点「生成摘要」看到的是「转了一会，什么都没有」；
#   - 五维打分 chapter_quality 用 max_tokens=600 → 同样空正文，
#     接口返回 {"ok": false, "reason": "评估失败，请重试"}。
# 这两个失败都是「200 + 空结果」的静默形态，只能在调用方看出来。
#
# 注意它是**概率**问题不是必然：短提示词下 300 也能过，输入越长思考越长、越容易被吃光。
# 定标（真实章节长度的摘要提示词）：300/600 拿到空正文，1024/1200/1536 各 3/3 正常。
# 抬到地板后必须再来一次「真实请求能出正文」的验收，而不是只看 payload 数字。
# 反向约束同样重要：思考**有**显式预算上限（tb>0）时正文预算本就独立留好，
# 不许白抬（tests/test_text_model_thinking_budget.py 锁着那条 300+2048=2348 的算法）。


def _thinking_default_cfg(**kw) -> TextModelConfig:
    """现网那条端点的真实能力声明：默认思考、且关不掉。"""
    caps = {"thinks_by_default": True, "disable_thinking": False, "thinking_enabled_ok": True}
    return _cfg(thinking_budget=0, capabilities=caps, **kw)


def test_tight_budget_on_thinking_default_endpoint_is_raised_to_floor() -> None:
    """摘要的 300 token 预算必须被抬到正文地板，否则正文一个 token 都剩不下。"""
    cfg = _thinking_default_cfg()
    payload: dict = {"max_tokens": 300}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=300)
    assert payload["max_tokens"] == 1500
    # 关不掉思考就不许发 disabled（发了必然 400）
    assert payload.get("thinking", {}).get("type") != "disabled"


def test_tight_budget_raised_for_quality_rubric_too() -> None:
    cfg = _thinking_default_cfg()
    payload: dict = {"max_tokens": 600}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=600)
    assert payload["max_tokens"] == 1500


def test_generous_budget_is_left_alone() -> None:
    """调用方已经给够了就不动它（长章节正文生成走的就是这条）。"""
    cfg = _thinking_default_cfg()
    payload: dict = {"max_tokens": 9000}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=9000)
    assert payload["max_tokens"] == 9000


def test_plain_model_keeps_tight_budget() -> None:
    """不思考的端点不许白涨预算：连通性探测那类「回一个词」的调用要的就是小预算。"""
    cfg = _cfg(capabilities={"thinks_by_default": False, "disable_thinking": False}, thinking_budget=0)
    payload: dict = {"max_tokens": 20}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=20)
    assert payload["max_tokens"] == 20


def test_unprobed_capability_keeps_tight_budget() -> None:
    """未探测的端点维持历史行为（没证据就不改预算）。"""
    cfg = _cfg(protocol="openai", capabilities=None)
    payload: dict = {"max_tokens": 30}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=30)
    assert payload["max_tokens"] == 30


def test_successfully_disabled_thinking_keeps_tight_budget() -> None:
    """真关掉了思考 → 预算全归正文，调用方的紧预算照旧（300 够写 2-3 句话）。"""
    cfg = _cfg(capabilities={"thinks_by_default": True, "disable_thinking": True})
    payload: dict = {"max_tokens": 300}
    _apply_thinking_policy(payload, cfg, disable_reasoning=True, max_tokens=300)
    assert payload["thinking"] == {"type": "disabled"}
    assert payload["max_tokens"] == 300


def test_capped_thinking_keeps_caller_text_budget() -> None:
    """思考有显式预算上限时不许抬：正文预算本来就独立留好了（300 就是 300 的正文）。"""
    cfg = _cfg(
        thinking_budget=2048,
        capabilities={"thinks_by_default": True, "disable_thinking": False},
    )
    payload: dict = {"max_tokens": 300}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=300)
    assert payload["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert payload["max_tokens"] == 300 + 2048


def test_raised_budget_never_exceeds_endpoint_output_cap() -> None:
    """端点输出上限很小时不许抬超（防严格网关 400）。"""
    cfg = _thinking_default_cfg(max_output_tokens=1024)
    payload: dict = {"max_tokens": 300}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=300)
    assert payload["max_tokens"] == 1024


def test_thinking_injectable_false_still_gets_text_room() -> None:
    """端点连 enabled 都拒（thinking 全不发）也照样会思考 → 同样要留正文余量。"""
    cfg = _cfg(
        thinking_budget=0,
        capabilities={
            "thinks_by_default": True,
            "thinking_enabled_ok": False,
            "disable_thinking": False,
        },
    )
    payload: dict = {"max_tokens": 300}
    _apply_thinking_policy(payload, cfg, disable_reasoning=True, max_tokens=300)
    assert "thinking" not in payload
    assert payload["max_tokens"] == 1500


def test_reserve_text_room_does_not_touch_total_that_is_none() -> None:
    """调用方没给预算（max_tokens=None）时不动 payload，交给下游默认值。"""
    cfg = _thinking_default_cfg()
    payload: dict = {}
    _apply_thinking_policy(payload, cfg, disable_reasoning=False, max_tokens=None)
    assert "max_tokens" not in payload
