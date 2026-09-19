# LLM 思考（thinking）策略与端点配置

> 2026-09-19 落定。起因：写作链路上「有时返回空正文、改一章十多分钟」。
> 本文是这件事的**唯一说明处** —— 以后再遇到「要不要开思考」，看这里，不要重新推演。

## 一句话结论

**思考参数不是「开关」，是「这个模型答不答应」的问题。** 所以策略必须是
「先问端点能力，再决定发不发」——而不是全局打开或全局关闭。

## 你为什么会懵（以及当时的代码在干什么）

同一个概念被写了两遍，而且两遍行为不一致：

| 位置 | 旧行为 |
|---|---|
| `complete_chat`（非流式） | `disable_reasoning and not is_anthropic` → 发 disabled |
| `chat_stream_with_system`（流式） | `disable_reasoning` → **不管协议都发 disabled** |

再加上 `disable_reasoning=True` 被**硬编码在 4 个调用点**
（`ai.py:153` 对话、`chapter_writer.py:350` 节拍卡、`market.py:154/212`），
其中「节拍卡」是**每写一章都要跑**的一步。

## 实测事实（同一个 key、同一个模型 `glm-5.3-flash`，火山 /api/coding）

| 组合 | 结果 |
|---|---|
| anthropic + 不带 thinking 参数 | ✓ 200（模型**默认仍然先思考**） |
| anthropic + `thinking:{type:disabled}` | ✗ **400** `thinking.type 'disabled' is not supported by this model` |
| openai + `/api/v3`（同 key） | ✗ 401（这个 key 只被授权在 coding 面） |
| openai + `/api/coding` | ✗ 404（该路径没有 OpenAI 兼容面） |

**三条硬结论**：
1. 这个模型**不能关思考**——发 disabled 必然 400。
2. 因此**不能靠「换成 OpenAI 格式」解决**：那要换套餐/换 key，不是改下拉框。
3. 关不掉的思考会**吃掉输出预算**；而思考增量按设计「不下发」，
   于是可能出现「HTTP 200 + 无内容 + 无报错」的静默空响应。

## 策略（按任务分级，不是一刀切）

| 任务类型 | 思考 | 理由 |
|---|---|---|
| 抽取 / 结构化 JSON（ChapterFact、审计） | **开**（限额 2048） | 思考能提升 JSON 结构与判断质量 |
| 写正文 / 写节拍卡 / 对话问答 / 润色 | **希望关，关不掉就限额** | 散文不需要推理；思考只增加延迟与 token，且会把正文挤空 |
| 向量化（embedding） | 不适用 | 另一个端点（本地 Ollama BGE-M3） |

**预算算术**（anthropic 的 `max_tokens` 同时包含思考与输出）：
```
payload["max_tokens"] = min(业务输出上限 + 思考预算, 端点输出上限)
```
必须给正文留住独立余量，否则「思考写完，正文没了」。

## 现在的实现（唯一注入点）

- `shared/llm/quirks.py`：`disable_thinking` 语义收紧
  `True`=可关 / `False`=**不能关，必须省略该参数** / `None`=未探测按历史行为。
  且**不再按 host 猜**（原来 `"volces.com" in url → True` 是把 doubao 的规则套在了 GLM 上）。
- `app/services/text_model.py`：`_apply_thinking_policy()` 是**全仓唯一**注入点，
  非流式与流式共用；`_thinking_controllable()` 读端点 `capabilities`（数据优先）。
- 空正文守卫：`_assert_text_yielded()` + 非流式的三处 return，正文为空一律抛
  `EmptyModelResponse`（`UpstreamError → AppError` 子类，于是 `safe_sse` 会把它
  转成 `event: error` 人话事件，而不是静默 `done`）。
- 落库守卫：`_commit_chapter_html()` 拒绝空正文（与 `tool_append` 的
  「正文为空，未写入。」同一约定）。
- 回归测试：`backend/tests/test_llm_thinking_policy.py`（7 条）。

## 当前端点配置（务必保持）

| 端点 | 值 | 说明 |
|---|---|---|
| id=8 文本 | `protocol=anthropic`，`model=glm-5.3-flash`，`capabilities={"disable_thinking": false}` | 该模型不能关思考 |
| id=10 向量 | `protocol=openai`，本地 Ollama `bge-m3` | 与文本端点无关，不用统一 |

⚠️ **文本与向量用不同协议是正常的**，不是「没统一」。要统一的不是协议，是**任务到模型的映射**。

## 加新端点时的检查清单

1. 用 `/api/users/me/llm-endpoints/test-connection` 连通；
2. **实测三件事**：不带 thinking 参数能否出正文、发 disabled 是否 400、发 enabled 是否被接受；
3. 把结论写进 `capabilities`（例：`{"disable_thinking": false}`）——
   **不要**往 `quirks.py` 里加 host 猜测，那里只放跨端点成立的规则；
4. 跑 `pytest tests/test_llm_thinking_policy.py`。

## 不要再做的三件事

1. **不要再按 base_url 猜模型能力**（这是本次故障的起因）。
2. **不要再在两个地方各写一套 thinking 注入**（用一个 `_apply_thinking_policy`）。
3. **不要靠「空回复就重试」兜底**——先让它报错、看得见，再谈重试；
   静默空响应会被写进数据库（story 69 第 32 章就是这么来的）。
