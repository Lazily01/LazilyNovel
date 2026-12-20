"""SSRF 信息泄露回归：上游响应体不得回显到客户端可见的报错里。

背景：端点的 base_url 由用户填写、可指向任意地址。此前错误路径直接把
上游响应体切片塞进返回给前端的 message（`f"HTTP {code}: {resp.text[:200]}"`），
于是把 base_url 指向内网服务（如 127.0.0.1:8080 的管理页、云元数据地址）时，
错误信息就把内网返回的 HTML/纯文本原样带了出来——一条现成的读取通道。

约定：对外只报「状态码 + 上游 JSON 里自述的原因」，完整响应体只写服务端日志。
"""
import json

import httpx

from shared.llm.errors import extract_error_reason


def _resp(status: int, text: str, content_type: str = "application/json") -> httpx.Response:
    return httpx.Response(
        status_code=status,
        text=text,
        headers={"content-type": content_type},
        request=httpx.Request("POST", "http://gateway.internal/v1/chat/completions"),
    )


# ─── extract_error_reason：只取人话原因 ────────────────


def test_extracts_reason_from_openai_shape():
    body = json.dumps({"error": {"message": "Incorrect API key provided", "code": "invalid_api_key"}})
    assert extract_error_reason(body) == "Incorrect API key provided"


def test_extracts_reason_from_nested_error_shape():
    body = json.dumps({"type": "error", "error": {"type": "invalid_request_error",
                                                 "message": "max_tokens: must be greater than 0"}})
    assert extract_error_reason(body) == "max_tokens: must be greater than 0"


def test_extracts_reason_from_flat_and_string_shapes():
    # 各类中转网关形状不一：扁平 {message} / {detail} / 纯字符串 error
    assert extract_error_reason(json.dumps({"message": "余额不足，请充值后重试。"})) == "余额不足，请充值后重试。"
    assert extract_error_reason(json.dumps({"detail": "Not Found"})) == "Not Found"
    assert extract_error_reason(json.dumps({"error": "upstream timeout"})) == "upstream timeout"


def test_non_json_body_yields_nothing():
    """内网服务返回 HTML / 纯文本时不得被提取——这正是 SSRF 读取的目标内容。"""
    html = "<!doctype html><html><head><title>Kibana</title></head><body>internal</body></html>"
    assert extract_error_reason(html) == ""
    assert extract_error_reason("OK") == ""
    assert extract_error_reason("") == ""


def test_reason_truncated():
    long_msg = "x" * 1000
    assert len(extract_error_reason(json.dumps({"message": long_msg}), limit=50)) == 50


# ─── 探针端点：message 不得包含原始响应体 ───────────────


def test_probe_message_hides_html_body():
    """base_url 指向内网 HTML 服务时，报错只能给状态码与 content-type。"""
    from app.routers.llm_endpoints import _upstream_failure_message

    secret = "<title>internal-admin</title>"
    msg = _upstream_failure_message(_resp(403, f"<html>{secret}</html>", "text/html"))
    assert secret not in msg
    assert "<html>" not in msg
    assert "403" in msg
    assert "text/html" in msg


def test_probe_message_hides_plaintext_body():
    from app.routers.llm_endpoints import _upstream_failure_message

    msg = _upstream_failure_message(_resp(502, "root:x:0:0:root:/root:/bin/bash"))
    assert "root:x:0:0" not in msg
    assert "502" in msg


def test_probe_message_keeps_actionable_upstream_reason():
    """正常的网关报错仍要能看懂，否则这个改动就把可用性换成了安全。"""
    from app.routers.llm_endpoints import _upstream_failure_message

    body = json.dumps({"error": {"message": "Invalid API key", "code": "invalid_api_key"}})
    msg = _upstream_failure_message(_resp(401, body))
    assert msg == "HTTP 401: Invalid API key"
