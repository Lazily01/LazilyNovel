# ADR-0003：写作主链单一化与架构边界门禁

**Status: ✅ Implemented — 2026-12-14**
**决策人：lazily**

---

## 1. 背景

2026-12 的大批次改版（世界观改版、读后访谈、批量连写、质量收口）之后，代码里出现了「同一件事有多份实现 / 多处注入」：

1. **提示词规则三处重复**：`chapter_writer._WRITER_SYSTEM` 逐字复述了 `deai_rules.STYLE_RULES_*` 的短段/对话/人味规则，
   调用时又把 `STYLE_RULES_BASE/STYLE_RULES` 作为 `{deai_style}` 再拼一遍；`text_model.py` 给选区动作（含 summarize）
   塞整份长篇规则；`prompt_presets.render_style_layer` 再拼一次且无任何调用点。
   已经出现漂移：`STYLE_RULES_BASE` 的对话配比没有「短篇/模板优先」例外，与 `_WRITER_SYSTEM`、文风包参数不一致。
2. **HTML 去标签 7 份实现**：`shared/plain_text.py` 已是 canonical，但各模块仍在复制 `re.sub` 版本，
   12 月新写的 `post_write_interview._strip_html` 又加了一份。
3. **写作后处理两套**：`modes.py::_ProseMode.write`（565 行单方法）与 `chapter_writer._run_quality_gate`
   各自维护确定性修复顺序与质量判定，只能靠 `run_quality_gate=False` 避免双重修订。
4. **架构事故只能靠记忆防**：引擎反向 import `app.*`、路由直连引擎 `src.*` 曾经反复出现，CI 没有自动门禁。
5. **质量改动无法离线回归**：所有评审结论散在 `docs/reviews/`，没有固定样本的指标基线。

## 2. 决策

1. **提示词规则单一来源**：`deai_rules.py` 是去AI味规则的唯一维护点。
   - `style_rules_for_action(action)` 统一选区动作的规则注入：`summarize` 不注入创作规则；
     `continue/expand/rewrite/polish` 只注入通用底线 `STYLE_RULES_BASE`。
   - `chapter_writer._WRITER_SYSTEM` 只保留章节结构/逻辑/交付要求，通用规则通过 `{deai_style}` 注入一次。
   - 删除无调用点的 `prompt_presets.render_style_layer`。
2. **文本去标签唯一实现**：`shared/plain_text.html_to_plain`；`chapter_text.html_to_text` 仅做转发。
   删除 `routers/analysis.py`、`post_write_interview.py`、`consistency_service.py` 里的本地实现。
   `writing_context.html_to_plain` 不再绕分析引擎。
3. **确定性后处理收口到 `chapter_postprocess.py`**：
   `normalize_and_evaluate()` 固定顺序（去重 → 砖头段 → 手机段 → 引号 → 破折号 → 可选契约纠偏 → 重新评估），
   `modes` 主链与 `chapter_writer._run_quality_gate` 共用；不再允许各自手写。
4. **写作主链按阶段拆分**：`modes._ProseMode` 拆为 `_draft` → `_quality_pass` → `_semantic_pass` →
   `_final_chapter_pass`，`write` 只做编排、预算/守卫、落库与回执。阶段边界即测试与诊断边界
   （`chapter_run.record_stage` 的 deterministic / repair / semantic / commit 仍保持原顺序与语义）。
5. **架构边界脚本化**：`backend/scripts/check_architecture.py` + CI `Architecture boundaries` 步骤：
   - `shared` 禁止 import `app.*` / `src.*`；
   - `analysis_engine/src` 禁止 import `app.*`（3 个既有桥接点显式 allowlist）；见 [ADR-0001](ADR-0001-decouple-analysis-engine.md)
   - `app/routers` 禁止直接 import 引擎 `src.*`（5 个迁移中路由 allowlist）；
   - HTML 去标签不再允许出现 `re.sub` 版实现。
6. **黄金样本离线回归**：`backend/evals/golden/`（5 份固定语料 + `baseline.json`）
   + `scripts/quality_golden.py --check` 进入 CI（`Golden corpus metrics` 步骤）。
   仅使用 `quality_metrics.analyze_text` 的客观指标，零 LLM / 零网络；预期变更才 `--update`。
7. **大函数/大组件拆出纯函数与子组件**：`post_write_interview.py` 抽出大纲/人物/伏笔归一化纯函数；
   关系页抽出 `relationsGraphUtils.ts` 与 `RelationsHubToolbar.tsx`。

## 3. 数据/约定变化

| 项 | 变化 |
|---|---|
| `STYLE_RULES_BASE` | 对话配比补「短篇或模板另有约定以模板为准」 |
| `text_model` 选区规则 | 由整份 `STYLE_RULES` 改为 `style_rules_for_action()`；summarize 不再注入 |
| 选区动作 prompt | 少约 600 字规则文本（每次调用） |
| `chapter_postprocess` | 新增正式模块；`modes` / `chapter_writer` 共同依赖 |
| CI | 新增 `Architecture boundaries`、`Golden corpus metrics` 两步 |
| `_ProseMode` | 单方法 565 行 → 4 个阶段方法 + 编排 `write` |

## 4. 仍待后续（本次不做）

- `chapter_writer._run_quality_gate` 仍作为直连/脚本路径保留（生产链 `modes` 已不调用）；
  若要彻底单一，需要把直连路径也接入同一 orchestrator 后再删除。
- `memory_facts.py`（2190 行）按「记忆读取 / 纠错 / 世界状态 / 抽取任务」拆包。
- 同一作品写操作（写章/修复/连写）的串行化队列与可恢复任务状态机。
- 前端其余巨型组件（`MarketFlow.tsx` 2192 行、`GenWizardModal.tsx` 1513 行等）按域拆分。
- 真实 LLM 录制回放与浏览器端 E2E 冒烟（当前仅确定性单测 + 离线黄金样本）。
