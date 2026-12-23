"""端点能力探测：把「每个模型都不一样」的东西变成**数据**。

背景（2026-09-19 实测得出）
----------------------------
同一个 base_url + 同一个 Key，只换模型名，行为就完全不同：

| 模型                  | `thinking:{type:disabled}` |
|-----------------------|----------------------------|
| glm-5.3-flash / glm-5.3 / kimi-k2.6 / kimi-k2.7-code | **400 拒绝** |
| deepseek-v4-* / doubao-seed-* / minimax-m3 / ark-code-latest | 200 接受 |

这类事实以前散落在：① 用户手填的表单字段（接口协议 / 结构化提取模式 /
最大输出 tokens / 思考预算）② `quirks.py` 里的 base_url 字符串猜测
（曾把 doubao 的规则套在 GLM 上，造成每次调用白付 2~3 轮 400 重试）。

现在的方向（`llm_endpoints.capabilities` 注释早就写明）：**模型事实存数据，
不写死在 if 分支里**。本模块负责「探测」，`shared/llm/quirks.resolve_quirk`
负责「读取」，`text_model._apply_thinking_policy` 负责「据此决定发不发参数」。

探测成本：4~5 个微型请求（max_tokens 很小、提示词是 "ping"），秒级完成。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.core.logging import get_logger
from shared.constants import LONG_FORM_MAX_TOKENS
from shared.llm.errors import extract_error_reason

logger = get_logger("services.llm_probe")

_TIMEOUT = 20.0
_PING = [{"role": "user", "content": "ping"}]
# 探测「单次最大输出」时用**产品真正会要的量**去试，而不是一个随手拍的小数字。
# 教训（2026-09-19 自查发现）：最初这里写的是 32000，一次探测 200 通过就把
# `max_output_tokens` 落成 32000 —— 而它夹在 `_output_cap()` 之下，等于把输出上限
# 从全局兜底 131,072 砍到 32,000，**长章节会被静默截断**。
# 因此规则收紧为：
#   · 只有「上游明确拒绝」才把解析出的数字当**上限**（权威，可下调）；
#   · 「200 通过」只能证明**至少这么大**（下界），绝不允许据此把上限调低。
_MAX_OUTPUT_PROBE = LONG_FORM_MAX_TOKENS




def _openai_url(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/chat/completions"


def _headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}


def _extract_blocks(data: dict) -> list[str]:
    """取出响应里的 block / 消息类型序列（用于判断是否先思考）。"""
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        if msg.get("reasoning_content"):
            return ["thinking"]
    return ["text"]


def _first_text(data: dict) -> str:
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        return (choices[0].get("message") or {}).get("content") or ""
    return ""


async def _post(client: httpx.AsyncClient, url: str, payload: dict, headers: dict):
    resp = await client.post(url, json=payload, headers=headers)
    try:
        body = resp.json()
    except ValueError:
        body = None
    return resp.status_code, (resp.text or ""), body


def _parse_max_tokens_from_error(err_text: str) -> int | None:
    """从上游 400 报错里解析出**输出上限**——只认明确的上界措辞。

    对抗性审查实测到的坑（2026-09-19）：最初的「抓 4~7 位数字取最小」会把
    `input_tokens=2048`、`tier limit 10000 TPM` 这类**非输出上限**当成权威上限写库
    → `_output_cap()` 变小 → 长章节被静默截断。

    现在的偏置是**宁可返回 None（回退全局兜底）也不写坏**：
    - 只接受「上界措辞 + 紧邻数字」的形态（less than or equal to / at most / maximum /
      must be <= / 上限 …）；
    - 出现限流词（TPM/RPM/rate limit/quota）时整条判为「不是输出上限」；
    - 解析值 <1024 不认。
    """
    low = err_text.lower()
    if any(w in low for w in ("tpm", "rpm", "rate limit", "ratelimit",
                              "tokens per minute", "requests per", "quota")):
        return None
    for pat in (
        r"(?:less than or equal to|no more than|at most|must be <=|must be less than|"
        r"maximum(?: is| allowed| permitted)?|上限|最大(?:值)?(?:为|是)?)\D{0,12}(\d{4,7})",
    ):
        m = re.search(pat, low)
        if m:
            val = int(m.group(1))
            if val >= 1024:
                return val
    return None


def decide_max_output_tokens(
    current: int | None,
    *,
    floor: int | None,
    ceiling: int | None,
) -> int | None:
    """决定端点该写什么「单次最大输出」上限。

    这是本模块最容易犯错的点，所以单独抽出来并加测试：

    - `ceiling`（上游**明确拒绝**后从报错解析出的数字）是权威值 → 可上调也可下调；
    - `floor`（只是「200 通过了这么大」）只是下界 → **只允许往上抬，绝不允许把上限调低**。
      反例（2026-09-19 实际发生过）：探测用 32000 试通，就把 131,072 的上限覆写成
      32,000，导致长章节被静默截断。

    返回 None 表示「不写」，走全局兜底上限。
    """
    if ceiling:
        return ceiling
    if floor and (current is None or current < floor):
        return floor
    return current


async def probe_text_endpoint(
    *,
    base_url: str,
    model: str,
    api_key: str,
    protocol: str = "openai",
) -> dict[str, Any]:
    """探测文本端点的模型能力，返回能力字典 + 人话说明。

    返回的 `capabilities` 直接可写入 `llm_endpoints.capabilities`。
    `max_output_tokens` 单独返回（对应独立列）。
    不抛异常：任何单项探测失败都只标 None，不阻断其它项。
    """
    caps: dict[str, Any] = {}
    notes: list[str] = []
    url = _openai_url(base_url)
    if protocol != "openai":
        raise ValueError("仅支持 OpenAI 兼容格式")
    headers = _headers(api_key)

    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        # ── 探测 1：基础连通 + 基线首响应耗时 + 是否「默认先思考」 ──
        t_base = time.monotonic()
        try:
            status, err, data = await _post(
                client, url, {"model": model, "max_tokens": 64, "messages": _PING}, headers
            )
            caps["baseline_latency_ms"] = max(0, int((time.monotonic() - t_base) * 1000))
        except Exception as exc:  # 网络层失败
            return {
                "ok": False,
                "capabilities": {"probe_status": "failed"},
                "notes": [f"探测失败：{exc}"],
                "max_output_floor": None,
                "max_output_ceiling": None,
                "max_output_tokens": None,
            }
        if status != 200:
            # 只带上游自述原因，不回显响应体：base_url 是用户填的任意地址，
            # 回显等于把内网服务的返回内容读给调用方（同 llm_endpoints 的约束）。
            reason = extract_error_reason(err) or "上游未返回标准错误信息"
            logger.warning("基础连通探测失败 HTTP %s: %s", status, err[:200])
            return {
                "ok": False,
                "capabilities": {"probe_status": "failed"},
                "notes": [f"基础调用未通过（HTTP {status}）：{reason}"],
                "max_output_floor": None,
                "max_output_ceiling": None,
                "max_output_tokens": None,
            }
        blocks = _extract_blocks(data or {})
        caps["thinks_by_default"] = "thinking" in blocks
        if caps["thinks_by_default"]:
            notes.append(f"该模型默认会先输出思考块（基线耗时 {caps['baseline_latency_ms']}ms）")
        else:
            notes.append(f"基线响应耗时 {caps['baseline_latency_ms']}ms")
        if not _first_text(data or "").strip():
            notes.append("基础调用返回了空正文（模型可能把预算全花在思考上）")

        # ── 探测 2：能否关闭思考（含行为核对，防网关 200 静默忽略） ──
        try:
            payload = {"model": model, "max_tokens": 128, "messages": _PING,
                       "thinking": {"type": "disabled"}}
            status, err, resp_data = await _post(client, url, payload, headers)
            if status == 200:
                resp_blocks = _extract_blocks(resp_data or {})
                if caps.get("thinks_by_default") and "thinking" in resp_blocks:
                    msg_r = ((resp_data or {}).get("choices") or [{}])[0].get("message") or {}
                    r_len = len(str(msg_r.get("reasoning_content") or msg_r.get("reasoning") or ""))
                    if r_len > 64:
                        caps["disable_thinking"] = False
                        caps["disable_thinking_silent_ignore"] = True
                        notes.append("上游返回 200 但仍输出了思考内容（静默忽略 disabled）")
                    else:
                        caps["disable_thinking"] = True
                        notes.append("可以关闭思考（会发 thinking:disabled）")
                else:
                    caps["disable_thinking"] = True
                    notes.append("可以关闭思考（会发 thinking:disabled）")
            elif status == 400 and ("thinking" in err.lower() or "reasoning" in err.lower()):
                caps["disable_thinking"] = False
                notes.append("**不能关闭思考**（发 disabled 会 400）→ 代码将省略该参数并保留限额")
            else:
                caps["disable_thinking"] = None
                notes.append(f"关闭思考探测结果不明（HTTP {status}）")
        except Exception as exc:
            caps["disable_thinking"] = None
            notes.append(f"关闭思考探测异常：{exc}")

        # ── 探测 2b：是否接受 `enabled` + `budget_tokens`（max_tokens 必须严格 > budget_tokens） ──
        try:
            status, err, _ = await _post(
                client,
                url,
                {"model": model, "max_tokens": 1536, "messages": _PING,
                 "thinking": {"type": "enabled", "budget_tokens": 1024}},
                headers,
            )
            if status == 200:
                caps["thinking_enabled_ok"] = True
                caps["reasoning_budget_supported"] = True
                notes.append("支持 thinking.budget_tokens 显式思考预算上限")
            elif status == 400 and (
                "thinking" in err.lower() or "budget" in err.lower()
            ):
                caps["thinking_enabled_ok"] = False
                caps["reasoning_budget_supported"] = False
                notes.append("连 enabled/budget 也被拒 → 该端点不能带 thinking 参数，代码会一律省略")
            else:
                caps["thinking_enabled_ok"] = None
                caps["reasoning_budget_supported"] = None
                notes.append(f"enabled/budget 探测结果不明（HTTP {status}）")
        except Exception:
            caps["thinking_enabled_ok"] = None
            caps["reasoning_budget_supported"] = None

        # ── 探测 2c：是否接受 OpenAI 兼容的 `reasoning_effort` 参数（顺便测 medium/high） ──
        try:
            status, err, _ = await _post(
                client,
                url,
                {"model": model, "max_tokens": 256, "messages": _PING,
                 "reasoning_effort": "low"},
                headers,
            )
            if status == 200:
                caps["reasoning_effort_supported"] = True
                efforts = ["low"]
                for level in ("medium", "high"):
                    try:
                        st_lv, _, _ = await _post(
                            client,
                            url,
                            {"model": model, "max_tokens": 256, "messages": _PING, "reasoning_effort": level},
                            headers,
                        )
                        if st_lv == 200:
                            efforts.append(level)
                    except Exception:
                        pass
                caps["reasoning_efforts"] = efforts
                notes.append(f"支持 reasoning_effort 档位：{' / '.join(efforts)}")
            elif status == 400 and ("reasoning" in err.lower() or "effort" in err.lower()):
                caps["reasoning_effort_supported"] = False
                caps["reasoning_efforts"] = []
            else:
                caps["reasoning_effort_supported"] = None
        except Exception:
            caps["reasoning_effort_supported"] = None

        # 诚实汇总探测完整度：仅记录事实，不自动猜参数或升档推理强度。
        if any(
            caps.get(k) is None
            for k in ("disable_thinking", "thinking_enabled_ok", "reasoning_effort_supported")
        ):
            caps["probe_status"] = "degraded"
        else:
            caps["probe_status"] = "ok"

        # ── 探测 3：单次最大输出（只发大 max_tokens、不要大输出） ──
        # 语义必须分清：200 = 至少这么大（下界）；400 = 真正的上限（权威）。
        max_output_floor: int | None = None
        max_output_ceiling: int | None = None
        try:
            status, err, _ = await _post(
                client,
                url,
                {"model": model, "max_tokens": _MAX_OUTPUT_PROBE, "messages": _PING},
                headers,
            )
            if status == 200:
                max_output_floor = _MAX_OUTPUT_PROBE
                notes.append(f"接受 {_MAX_OUTPUT_PROBE:,} → 单次最大输出不低于此值")
            else:
                parsed = _parse_max_tokens_from_error(err)
                if parsed:
                    max_output_ceiling = parsed
                    notes.append(f"单次最大输出上限 {parsed:,}（上游报错解析得出）")
                else:
                    notes.append("单次最大输出未确定（沿用全局兜底）")
        except Exception:
            notes.append("单次最大输出探测异常（沿用全局兜底）")

        # ── 探测 4：模型列表是否可拉 ──
        try:
            list_url = f"{base_url.rstrip('/')}/models"
            resp = await client.get(list_url, headers=headers)
            caps["list_models"] = resp.status_code == 200
            if resp.status_code != 200:
                notes.append(f"模型列表不可拉（HTTP {resp.status_code}）→ 只能手填模型名")
        except Exception:
            caps["list_models"] = False

        # ── 探测 5：结构化输出等级（仅 OpenAI 兼容面有 response_format） ──
        level = "prompt"
        for mode in ("json_schema", "json_object"):
            try:
                rf: dict[str, Any] = {"type": mode}
                if mode == "json_schema":
                    rf["json_schema"] = {
                        "name": "probe",
                        "schema": {
                            "type": "object",
                            "properties": {"ok": {"type": "boolean"}},
                            "required": ["ok"],
                            "additionalProperties": False,
                        },
                        "strict": True,
                    }
                status, _, body = await _post(
                    client,
                    url,
                    {"model": model, "max_tokens": 256, "messages": _PING,
                     "response_format": rf, "stream": False},
                    headers,
                )
                if status == 200:
                    try:
                        parsed = json.loads(_first_text(body or ""))
                        if parsed.get("ok") is True:
                            level = mode
                            break
                    except (ValueError, TypeError, AttributeError):
                        pass
            except Exception:
                continue
        caps["structured_output"] = level
        notes.append(f"结构化输出支持等级：{level}")

    caps["probed_at"] = __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc
    ).isoformat(timespec="seconds")
    return {
        "ok": True,
        "capabilities": caps,
        "notes": notes,
        # 语义分离：ceiling 才可当上限写库；floor 只表示「至少这么大」
        "max_output_floor": max_output_floor,
        "max_output_ceiling": max_output_ceiling,
        "max_output_tokens": max_output_ceiling or max_output_floor,
    }
