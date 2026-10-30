# 分层事实抽取（tiered extraction）设计与取舍

## 一、为什么要分层

写后事实抽取原先对每一章都跑完整 grounding：主抽取 + 全章 delta 复核 + 7 段原文复核
（participant / event / scene / relationship / item / state / source_support），
其中 source_support 内部还要按 claim 类型分批再问。

实测（书 166 第 2 章）：**17 次 LLM 调用、136s，其中 134s 花在 grounding 复核**，
即约 98% 的抽取耗时与费用换来的是一致性复核，而不是这一章的事实本身。

对连载写作来说，这个比例不合理：多数章节的读者价值在于“事实被记住”，
逐句复核的边际收益主要在少数关键章（开篇、卷末、重抽）。

## 二、现在怎么分层

判定在 `pipeline._should_deep_review()`：

| 场景 | 是否跑完整 grounding | 说明 |
|---|---|---|
| 首章 / 末章（本章任务的 `chapter_start`、`chapter_end`） | 是 | 开局和收束最容易出设定矛盾 |
| `chapter_num % EXTRACTION_GROUNDING_EVERY == 0`（默认每 5 章） | 是 | 定期兜底，避免复核长期缺位 |
| `force=True` 的全书/按卷同步 | 是 | 作者主动要求重抽，按全量质量跑 |
| 写后逐章同步（`deep_review=False` 显式传入） | **否** | 每章都是 `force=True` 的单章任务，若只看 force 会永远全量 |
| 其余章节 | 否（`review_mode="light"`） | 只跑主抽取 + delta / 伏笔回收复核 |

`EXTRACTION_GROUNDING_EVERY` 可用环境变量调整；设为 1 等价于恢复旧的全量行为。

## 三、轻量事实怎么被下游消费

轻量章的事实标记 `review_mode="light"`，`source_review_complete` 为假，但**不会被
`verified_only` 读路径丢弃**：

- `entity_aggregator/chapter_facts.py`：`is_light` 的事实跳过“未复核即过滤”的分支，
  并且**不做语义投影**——语义投影会按 not_reviewed 把字段全部剥掉，轻量章就白抽了。
- 事实仍然要过 `source_digest` 校验：正文改过、还没重抽的章，旧事实照样从锚点里消失。

所以写作锚点（`anchors.py`、`memory_inject.py`）拿到的轻量事实是主抽取的原始结果，
质量低于复核过的章节，但语义完整。前端在记忆面板把这类章显示为「轻量记忆」，
而不是「已同步」，让作者能看出哪些章只做了主抽取。

## 四、取舍

**换来的**：按默认每 5 章复核一次估算，全书调用次数约降到原来的 1/3～1/4；
写后逐章同步的单章耗时从分钟级降到主抽取本身（实测基线 136s 中省掉 ~134s 的复核段，
剩主抽取 + delta + 伏笔回收）。

**代价**：

1. 轻量章之间的人物状态、关系、道具归属只经过一次抽取，没有逐句原文复核，
   长链上的小偏差可能在多章之后才被发现。
2. `semantic_review` 相关的修订记录（`fact_revision_store`）在轻量章不产生，
   记忆勘误/升级面板看到的历史更少。
3. 复核密度是全局常量，不感知“这一章到底写了多少新设定”。事件密集的章
   可能落在轻量档上。

缓解手段：`MemoryUpgradePanel` 可以对指定章 `force=True` 重抽（会跑完整 grounding）；
手动单章「同步」也是 `force=True`。

## 五、怎么验证

1. **埋点**：抽取管线每章进入 `usage` scope（`purpose='extract'`），每次 LLM 调用
   记 `chapter_id`。查询接口 `GET /api/stories/{id}/extraction-metrics` 按章返回
   调用次数 / token / 耗时 / 失败数。
2. **对比方式**：同一本书，先记录若干章的全量基线，再把
   `EXTRACTION_GROUNDING_EVERY` 设为 1 重抽同一批章，然后恢复默认值重抽，比较每章
   的 `calls` 与 `duration_ms`。
3. **回归测试**：`backend/tests/test_tiered_extraction.py`（判定规则）、
   `backend/tests/test_extraction_metrics.py`（埋点聚合）。

> 现状：本机 `.env` 未配置可用的模型 API key，分层后的耗时/调用数下降尚未做线上实测，
> 基线数据来自配置 key 时的历史记录（书 166 第 2 章）。配置 key 后按上面第 2 步补测，
> 把结果追加到本文。
