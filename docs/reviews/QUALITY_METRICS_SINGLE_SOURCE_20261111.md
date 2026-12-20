# 质量指标单一来源（2026-11-11）

## 结论

质量指标、文风粗分、七维盲评各自只保留**一份实现**：

| 层 | 唯一实现 | 谁在用 |
|---|---|---|
| 文本体征 | `backend/app/services/quality_metrics.py` → `analyze_text()` | 基准 CLI、生产门禁 `inspect_text()`、`/api/quality/score` |
| 文风粗分 | `backend/app/services/quality_scoring.py` → `style_quality_score()` | 候选重写择优、评分接口 |
| 七维盲评 | `backend/app/services/quality_scoring.py` → `score_with_llm()` | `/api/quality/score`、`build_quality_rubric()`、盲评文档 |
| 基准 CLI | `backend/scripts/quality_benchmark.py` | 只做文件读取/对比/渲染，指标全部 import 自 `quality_metrics` |

`chapter_quality.py` 不再定义第二套正则或第二套 rubric，只保留：
门禁规则（`HARD_RULES`/`SOFT_RULES`）、严重度、修订验收判据；
`inspect_text()` 是 `analyze_text()` 的兼容包装。

## 收口前的问题

同一章正文曾同时存在四套数：

| 指标 | 生产 `inspect_text` | 文档 `quality_benchmark` | 差异原因 |
|---|---:|---:|---|
| 对话占比 | 23.3% | 19.4% | 生产把引号本身也算进对话字数 |
| 平均句长 | 16.2 | 12.6 | 生产只按 `。！？…` 切句，漏了 `；;!?` |
| 比喻 | 0 | 9 | 生产正则只认“像+量词”，漏掉“像在听”；基准把“录像”误判成比喻 |
| 身体反应 | 2 | 0 | 生产把“冷风”的“冷”算成身体反应 |

此外还有两套 LLM rubric：生产五维（pace/hook/dialogue/tension/deviation），
盲评七维（开篇/对话/人物声音/场景/章末/一致性/人味）。同一条正文的分数不可比。

## 统一后的口径（v1.1）

- **字数**：去空白后的字符数（含标点）
- **对话占比**：引号内文字 / 全文字数，**不含引号本身**
- **句长**：按 `。！？!?；;…` 切句后的去空白字符数
- **段落**：按换行切自然段，忽略空行与 `====` / `----` 分隔线
- **短段占比**：≤20 字的自然段 / 非空自然段
- **比喻密度**：含比喻词的句子数 / 千字；排除图像、影像、偶像、画像、像素、好像、录像、摄像、塑像、雕像
- **身体反应**：部位 + 反应词或固定搭配 / 千字；不用单字“冷/疼”这类会误报的词
- **模板词 / AI 味词**：复用 `deai_rules` 同一份清单
- **七维盲评权重**：开篇 15%、对话 20%、人物声音 15%、场景 15%、章末 15%、跨章一致性 10%、人味 10%

`analyze_text()` 同时输出 canonical 键（`char_count`/`dialogue_ratio`/`avg_sentence_len`…）
和 legacy 键（`word_count`/`dialogue_pct`/`avg_sentence`/`body_feeling`…）。
legacy 键只为既有门禁与测试平滑迁移；新代码一律用 canonical 键。

## 迁移说明

- 旧代码 `from app.services.chapter_quality import inspect_text` 仍可用，结果与 `analyze_text` 完全一致。
- 旧代码 `from app.services.chapter_quality import style_quality_score` 仍可用，定义已移到 `quality_scoring`。
- `needs_style_retry` 已删除（见下方对抗评审结论）。
- `build_quality_rubric()` 保留原签名，但返回七维分数（含 `weighted`、`summary`、`one_line`），不再返回五维。
- `quality_benchmark.py` 版本升到 **1.1.0**；`analyze_text` / `evaluate_flags` / `split_*` 仍从脚本模块可 import，实际定义在 `quality_metrics`。
- 门禁的 `word_count` 仍会被 `check_chapter_quality_items()` 用编辑器口径 `count_draft_words(html)` 覆盖；`char_count` 是纯文本口径。两者用途不同，不要互相替代。

## 对抗评审结论（2026-11-12，四个实验）

| 实验 | 设计 | 结果 | 结论 |
|---|---|---|---|
| T1 人锚过门 | 《许三观卖血记》《家宴文》等公认好文过机械线 | 许三观粗分 **1.1/10**、软规则 11 条挂 7；软规则通过数与盲评几乎不相关（S12 与书191各章同为 8/11） | 分布项当门槛会把真正的文学拒之门外 |
| T2 Goodhart | 同一章按硬指标优化后盲选 | 机械分 5.9→6.89，顺手修好了对话挤行；但两个 LLM 评委盲选都选原稿，其中之一的理由却在夸优化版（判词自相矛盾） | 追指标既不明好也不明坏，评委根本分不出差别 |
| T3 多评委 | 4 个评委盲评同一批文本 | 同文本分差 0.4–1.6；deepseek 同文本隔天 7.0→9.0；排序仅 1/3 评委复现 | 绝对七维分噪声 ±1.5，任何 7.0 及格线都是掷骰子 |
| T4 记忆消融 | 审 ch3（写时无 ch2 记忆）与既定信息冲突 | deepseek 报零冲突但漏掉段内自相矛盾（"从来没坐过/隔三差五坐"）；人工复查还发现幽灵时间线混乱、ch2 钩子在第 3 章失踪 | 评委连找硬冲突都不可靠；短篇 3 章尺度下记忆缺失未造成硬冲突，但掉线索真实存在 |

**据此执行：**

1. **删除整章文风候选重写**（`modes.py` + `needs_style_retry`）。实证：它唯一一次真实触发（书191 ch3，0.84→4.07）产出的是被字数门整章拒收、草稿丢失的稿子；三篇过 7.0 的章全部没有经过它。
2. **保留**：指纹类硬规则（模板词/Markdown/重复段落/字数门）+ 文风体检人话报告 + `/api/quality/score` 仪表盘。
3. **降级**：七维盲评只做 A/B 对比与 3 次取中位，不设自动及格线；文风粗分只用于候选对比，永不展示为质量分。
4. **不做**：短篇自动事实抽取（成本 5–8 分钟/章 vs 40 秒写一章，既有产品决策维持）；不为"达标率"新增任何机制。

## 已知边界

1. **文风粗分不是文学分**。`style_quality_score` 只用于候选排序，满分 10 也不代表可发布。
2. **LLM 评委有波动**。同一段正文两次七维盲评实测 7.6 / 8.3；需要不同模型或多次取中位，不能拿单次当定论。
3. **外部检测器不进这把尺**。SynthID 是生成时水印，只能验证“是否由带该水印的模型生成”，不是通用 AI 文本检测器；第三方检测分数应单独存字段，不混进本指标。
4. **指标只描述文本体征**，不判断剧情好坏。剧情/连续性仍靠契约、记忆和人工/LLM 审稿。
