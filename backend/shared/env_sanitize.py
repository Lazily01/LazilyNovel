"""环境变量净化：修掉会让 httpx 在**构造阶段**直接抛异常的 NO_PROXY 写法。

背景（2026-11 故障；用户可见症状：「拆解任务已失败 / Invalid port: ':1]'」）：
系统代理工具会把 IPv6 回环同时写成两种形式塞进 NO_PROXY：

    NO_PROXY=localhost,127.0.0.1,...,::1,[::1]

httpx 的 `get_environment_proxies()` 用 `ipaddress.IPv6Address` 判定 IPv6，
而 ipaddress **不接受**方括号写法 → "[::1]" 判定失败 → 落到最后的 else 分支拼成
"all://*[::1]"。`URLPattern` 解析该 pattern 时 host 被切成 "*["、port 被切成
":1]"，于是抛 `InvalidURL: Invalid port: ':1]'`。

该异常发生在 `httpx.Client()/AsyncClient()` **构造函数**里——请求还没发出去就炸；
所有 LLM 调用（扫榜拆解、事实抽取、写作）一起挂，而异常文本完全不指向根因。
这里在进程启动、config 第一次被 import 时把 NO_PROXY 规范成 httpx 认的裸 IPv6，
并丢弃残留的畸形项。

注意：只清洗 NO_PROXY，不动 http_proxy/https_proxy/ALL_PROXY——代理本身仍生效。
"""
from __future__ import annotations

import ipaddress
import os

_KEYS = ("NO_PROXY", "no_proxy")


def normalize_no_proxy_entry(entry: str) -> str | None:
    """单个 NO_PROXY 项 → httpx 可解析形式；无法修复的返回 None（调用方丢弃）。"""
    token = entry.strip()
    if not token:
        return None
    if token.startswith("[") or token.endswith("]"):
        inner = token.strip("[]").strip()
        try:
            ipaddress.IPv6Address(inner)
        except ValueError:
            return None
        return inner
    return token


def sanitize_no_proxy(environ: dict[str, str] | None = None) -> list[str]:
    """就地把 NO_PROXY / no_proxy 规范成 httpx 可解析形式，返回被改动的变量名。

    幂等：清洗过的值再次调用不会变化。
    """
    env = os.environ if environ is None else environ
    changed: list[str] = []
    for key in _KEYS:
        raw = env.get(key)
        if not raw:
            continue
        seen: set[str] = set()
        items: list[str] = []
        for entry in raw.split(","):
            item = normalize_no_proxy_entry(entry)
            if item is None or item in seen:
                continue
            seen.add(item)
            items.append(item)
        cleaned = ",".join(items)
        if cleaned != raw:
            env[key] = cleaned
            changed.append(key)
    return changed
