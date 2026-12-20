"""NO_PROXY 净化：钉住 `Invalid port: ':1]'` 这个故障不再复发。

2026-11 实测：NO_PROXY 里同时存在 `::1` 和 `[::1]` 时，httpx 的
`get_environment_proxies()` 把带方括号的那项拼成 `all://*[::1]`，
`URLPattern` 解析时把 host 切成 "*["、port 切成 ":1]"，
于是 `httpx.Client()` 构造阶段直接抛 `InvalidURL: Invalid port: ':1]'`——
请求还没发出，所有 LLM 调用一起失败，报错完全不指向根因。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from shared.env_sanitize import normalize_no_proxy_entry, sanitize_no_proxy  # noqa: E402

DIRTY = "localhost,127.0.0.1,192.168.0.0/16,10.0.0.0/8,172.16.0.0/12,.local,::1,[::1]"


def test_bracketed_ipv6_is_unwrapped() -> None:
    assert normalize_no_proxy_entry("[::1]") == "::1"
    assert normalize_no_proxy_entry("[2001:db8::1]") == "2001:db8::1"


def test_truncated_bracket_is_repaired() -> None:
    # 少左括号的写法在真实环境里也出现过
    assert normalize_no_proxy_entry("::1]") == "::1"


def test_plain_entries_are_kept() -> None:
    assert normalize_no_proxy_entry("localhost") == "localhost"
    assert normalize_no_proxy_entry("192.168.0.0/16") == "192.168.0.0/16"
    assert normalize_no_proxy_entry("*.local") == "*.local"


def test_malformed_bracket_is_dropped() -> None:
    assert normalize_no_proxy_entry("[not-an-ip]") is None
    assert normalize_no_proxy_entry("") is None


def test_sanitize_dedupes_and_reports_changes() -> None:
    env = {"NO_PROXY": DIRTY, "no_proxy": DIRTY}
    changed = sanitize_no_proxy(env)
    assert changed == ["NO_PROXY", "no_proxy"]
    expected = "localhost,127.0.0.1,192.168.0.0/16,10.0.0.0/8,172.16.0.0/12,.local,::1"
    assert env["NO_PROXY"] == expected
    assert env["no_proxy"] == expected


def test_sanitize_is_idempotent() -> None:
    env = {"NO_PROXY": DIRTY}
    sanitize_no_proxy(env)
    first = env["NO_PROXY"]
    assert sanitize_no_proxy(env) == []
    assert env["NO_PROXY"] == first


def test_sanitize_leaves_clean_env_alone() -> None:
    env = {"NO_PROXY": "localhost,127.0.0.1"}
    assert sanitize_no_proxy(env) == []
    assert env["NO_PROXY"] == "localhost,127.0.0.1"


def test_sanitize_skips_missing_env() -> None:
    assert sanitize_no_proxy({}) == []


def test_httpx_can_build_client_after_sanitize(monkeypatch: pytest.MonkeyPatch) -> None:
    """回归：污染值下 httpx 构造客户端必须成功（修复前这里抛 Invalid port）。"""
    import httpx

    monkeypatch.setenv("NO_PROXY", DIRTY)
    monkeypatch.setenv("no_proxy", DIRTY)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("ALL_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("all_proxy", raising=False)

    sanitize_no_proxy()

    client = httpx.Client()
    try:
        assert client is not None
    finally:
        client.close()
