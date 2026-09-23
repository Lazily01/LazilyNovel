"""系统自检的文本 LLM 探测：必须复用共享客户端，别自己拼请求。

现场（2026-09-23）：现网文本端点是 anthropic 原生协议（POST /v1/messages），
而 `_check_text_llm` 自己用 AsyncOpenAI 拼 `/chat/completions` → 404，
自检于是显示「文本LLM 不通」，可写作链路一切正常 —— 一个专门用来判断
「我的配置到底行不行」的工具，在配置正常时报错，比不做检查更坏。

同一个坑还有第二层：自拼请求绕过了 text_model 的思考策略，
20 token 的探测预算会被默认思考吃光，报出假的「返回空内容」。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

import pytest  # noqa: E402

from app.exceptions import MissingApiKey  # noqa: E402
from app.routers import system as system_router  # noqa: E402
from app.services.text_model import build_text_config  # noqa: E402


def _cfg(protocol: str = "anthropic"):
    return build_text_config(
        api_key="sk-test",
        base_url="https://ark.example.com/api/coding",
        model="glm-5.3-flash",
        protocol=protocol,
        thinking_budget=0,
        capabilities={"thinks_by_default": True, "disable_thinking": False},
    )


class _Captured:
    """记录共享客户端收到的配置与参数，并返回指定正文。"""

    def __init__(self, reply: str):
        self.reply = reply
        self.calls: list[dict] = []


@pytest.fixture
def wire(monkeypatch):
    """把自检接到假的共享客户端上（真链路只留一个接缝）。"""
    captured = _Captured("测试成功")

    async def fake_complete_chat(messages, cfg, *, timeout=None, max_tokens=None, **kw):
        captured.calls.append(
            {"messages": messages, "cfg": cfg, "timeout": timeout, "max_tokens": max_tokens}
        )
        return captured.reply

    def fake_factory(user, db, task=None):
        return _cfg()

    monkeypatch.setattr("app.services.text_model.complete_chat", fake_complete_chat)
    monkeypatch.setattr("app.deps.get_text_config_for_task", fake_factory)
    return captured


@pytest.mark.asyncio
async def test_probe_goes_through_shared_client_with_endpoint_protocol(wire):
    """探测必须走共享客户端，并原样带上端点的协议（anthropic 才能命中 /v1/messages）。"""
    result = await system_router._check_text_llm(object(), None)
    assert result.ok is True, result.detail
    assert "glm-5.3-flash" in result.detail

    assert len(wire.calls) == 1, "自检只该发一次最小请求"
    cfg = wire.calls[0]["cfg"]
    assert cfg.protocol == "anthropic"
    assert cfg.base_url.endswith("/api/coding")
    assert wire.calls[0]["max_tokens"] == 20


@pytest.mark.asyncio
async def test_probe_reports_empty_body_as_failure(wire):
    """空正文仍要判失败 —— 只是现在这个判定发生在防御了思考占满预算之后。"""
    wire.reply = "   \n  "
    result = await system_router._check_text_llm(object(), None)
    assert result.ok is False
    assert "空内容" in result.detail


@pytest.mark.asyncio
async def test_probe_survives_missing_endpoint(monkeypatch):
    """没配端点时给一句人话，不是 500。"""

    def raise_missing(user, db, task=None):
        raise MissingApiKey("文本模型")

    monkeypatch.setattr("app.deps.get_text_config_for_task", raise_missing)
    result = await system_router._check_text_llm(object(), None)
    assert result.ok is False
    assert "文本模型" in result.detail


@pytest.mark.asyncio
async def test_probe_never_builds_its_own_http_client():
    """红线：自检不许再出现自拼的 AsyncOpenAI（那正是 404 误报的来源）。

    看 AST 而不是源码文本：这条断言要盯的是代码，别被上面那段解释原因的注释绊倒。
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(system_router._check_text_llm).strip())
    fn = tree.body[0]
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    attrs = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
    assert "AsyncOpenAI" not in names
    assert "completions" not in attrs
