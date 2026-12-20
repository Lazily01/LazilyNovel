# 章节质量链路审计：自动质检/返修为什么越改越差

> 审计日期：2026-11-08  
> 审计对象：LazilyNovel 当前工作区（HEAD `1d63025` + 审计期间出现的未提交质量改动）  
> 审计方式：只读代码、调用链核对、离线样章与本地修订记录复算；本轮未改任何源码  
> 行号口径：以 2026-11-08 16:2x 的本机工作区快照为准；工作区仍有未提交改动时，以函数名/代码片段为准，行号可能小幅漂移。

## 0. 先给结论

“自动监听越改越差”不是单次 LLM 波动，而是三个确定性环节叠加出来的：

1. **写前丢底座**：`_style_sources` 在存在 `style_layer` 时把 `style_note`/`style_profile` 清空；HEAD 里的 `stream_chapter_body` 又在任意 style source 存在时同时禁用 `NARRATIVE_RULES`（叙事架构）与 `STYLE_RULES`（去 AI 味硬规则）。初稿先失去去 AI 味与叙事架构约束，模型自然更容易写成 AI 腔。
2. **检后看不见**：真实写作路径 `writing/modes.py` 显式传 `run_quality_gate=False`，LLM 五维质量门不在主链路；即使走 `_run_quality_gate`，它用 `story_id=0, bp={}, bible={}` 构建空契约，只剩“字数”一项；五维分数也只写日志，不参与“要不要修”。
3. **返修改坏了**：`plan_repair` 只认 hard 项，文风/AI 味问题根本不进入修复；一旦因字数是 hard 项触发修复，`repair_chapter` 和 `_run_quality_gate` 又把所有风格失败消息一并塞给段落补丁模型，而失败消息只有“模板高频词=1”这种汇总数，没有具体命中词/位置。补丁只能整段猜改，验收又只比较 hard/style 条数，不判断“文字是否更像人”，于是“修完更平、更像 AI”可以被接受。

一句话：**当前链路能把“字数修好”，但没有任何一个环节真正负责“文字变好”；而它改动的范围又足够大，足以把原有的语气和句子磨平。**

## 1. 六个疑似根因的核对结果

| # | 疑似根因 | 结论 | 关键证据 | 当前状态 |
|---|---|---|---|---|
| 1 | `_style_sources` 在 `style_layer` 存在时清空 `style_note`/`style_profile` | **确认** | `_context.py:88-89`；`chapter_contract.py:326-337` | 未修 |
| 2 | `stream_chapter_body` 任意 style source 存在时同时禁用 `NARRATIVE_RULES` 与 `STYLE_RULES` | **HEAD 确认；工作区部分修复** | HEAD `chapter_writer.py:1101-1102`；工作区 `chapter_writer.py:1106-1111`；`prompt_presets.py:6-9`；`CHAPTER_QUALITY_PIPELINE.md:83-84` | 工作区未提交 diff 已改为 `NARRATIVE_RULES` 常开；仍有 `style_note` 单标签触发、style pack 丢失的残留 |
| 3 | `_run_quality_gate` 用 `story_id=0`、`bp={}`、`bible={}` 构建空契约 | **确认** | `chapter_writer.py:869`；实际构建结果仅 `[('length','hard')]` | 未修 |
| 4 | `_REVISE_SYSTEM` 第一层要求“补即时情绪和必要身体感” | **文本确认；生产路径未调用；同类问题仍在活跃提示词中** | `chapter_writer.py:516,518`；调用点只在测试；活跃对应 `chapter_writer.py:68,93,324`；`deai_rules.py:84`；`narrative_rules.py:19` | 工作区把 `_REVISE_SYSTEM` 第一层软化了，但 `_BEATS_SYSTEM`/`_WRITER_SYSTEM` 仍要求身体反应 |
| 5 | `plan_repair` 只修 hard 项，style/文风类问题不进入修复 | **确认** | `chapter_repair.py:71-76`；`chapter_repair.py:29-45` 中 hook/story_event/foreshadow/cast/forbidden 全是 style 严重度；`modes.py:167` | 未修；工作区把 `should_repair` 改成默认 hard-only，进一步固化了“style 不自动修” |
| 6 | 质量验收只比较机械项数量，不能判断“文字更好/更像人” | **确认** | `chapter_quality.py:353-393`；`chapter_quality_controller.py:192-257`；`QUALITY_GATE_MIN_TOTAL` 全仓库无使用；`_QUALITY_SYSTEM` 五维无“人味/文风自然度”维度 | 未修 |

## 2. 根因逐条：证据、影响、建议补丁

### 根因 1：文风源被“互斥清空”，建书文风包实际不生效

**证据**

- `backend/app/services/conversation_tools/writing/_context.py:75-93`：`if style_layer: return "", ""` 位于计算 `style_note/style_profile` 之后。只要作品选了任意 `prompt_templates`，建书时保存的 `style_constraint`（含 `rules`/`params`）整体丢弃。
- `backend/app/services/chapter_contract.py:326-337`：`if getattr(story, "style_constraint", "") and not style_template_active:`，选了文风模板后，连“对话占比/段长/句长/开篇类型/结尾类型”这些可机械验收的 pack 参数也不再进入契约。
- 本地实测：`_style_sources({"tone":"冷峻","rules":["对话30-45%"],"params":{"dialogue_ratio":[0.3,0.45]}}, "【文风模板】冷峻克制")` → `('', '')`；不传 style_layer → `('冷峻', '【文风：冷峻】...【可核对参数】dialogue_ratio=0.3-0.45')`。
- `prompt_presets.py:6-9` 的产品约定是“STYLE_RULES 是题材无关的去AI味硬规则，任何模板下都生效”；`CHAPTER_QUALITY_PIPELINE.md:83-84` 也只说“显式文风存在时，默认的长篇句长、描写比例、随机转折规则不再同时注入”，没有说整个文风包应清空。

**影响**

用户选了文风包、又选模板后，实际只收到模板文本；建书包规则和可核对参数全部消失，`chapter_contract` 也不再检查。这是“文风包不生效”的直接根因，也是初稿变成通用 AI 腔的起点。

**建议补丁**

1. 删除 `_context.py:88-89` 的提前返回；`_style_sources` 始终返回 `(style_note, style_profile)`。
2. `stream_chapter_body` 明确优先级：`style_layer` 主模板，`style_profile` 作为“参考参数/样章配方”追加；冲突时以模板为准。
3. `chapter_contract` 的 style pack 检查不要因为 `style_template_active` 整体跳过；至少保留可机械验收的 `dialogue_ratio/para_max_chars/sentence_max_chars/opening_type/ending_type`，标成“参考/待核”。
4. 增加纯函数测试：同一份 `constraint`，传 `style_layer` 与不传必须返回相同的 `style_note/style_profile`。

### 根因 2：任意 style source 同时禁用叙事架构与去AI味规则（HEAD 已修，工作区部分修复）

**证据**

- HEAD `backend/app/services/chapter_writer.py:1101-1102`：
  `narrative="" if (style_layer or style_profile or style_note) else NARRATIVE_RULES`；`deai_style="" if (...) else STYLE_RULES`。即只要出现一个 style_note（哪怕只是“冷峻”）、style_profile 或 style_layer，整个 `NARRATIVE_RULES`（结尾反模板/情绪混用/因果留缺口等）与整个 `STYLE_RULES`（去AI味硬规则）都不再进系统提示词。
- `prompt_presets.py:6-9`：STYLE_RULES 是“任何模板下都生效”；`prompt_template.py:5-7`：模板“叠加在硬约束与记忆层之上”。`CHAPTER_QUALITY_PIPELINE.md:83-84` 只说取消默认句长/描写比例/随机转折规则，无取消去AI味底线之意。
- 当前工作区未提交 diff 已改为 `narrative=NARRATIVE_RULES`，并且 `deai_style=(STYLE_RULES_BASE if (style_layer or style_profile or style_note) else STYLE_RULES)`（`chapter_writer.py:1106-1111`）；但仍是 `style_note` 单独触发，且 `_style_sources` 仍会清空 profile，修复不完整。

**影响**

初稿失去最有效的去AI味与叙事架构约束，生成阶段先种下 AI 味；后续机械检查只看到“模板词=1、破折号=10”等表层症状，看不到单因果链/情绪全是身体反应/结尾成长和解等架构问题，补丁也无法修架构。这是“生成时种下 AI 味、返修时只擦表面”的典型链路。

**建议补丁**

1. 保留当前 `NARRATIVE_RULES` 常开 + `STYLE_RULES_BASE` 兜底的方向，但条件收窄为 `style_layer or style_profile`，不要把 `style_note`（tone 标签）当完整文风。
2. `STYLE_RULES_BASE` 作为“与模板叠加的底线”，不要替换 `STYLE_RULES` 的配比/分段条款；AI 指纹条款必须保留。
3. 添加 prompt 断言测试：任意 style 组合下，系统提示词必须包含 `【叙事架构` 与 `【去AI味` 的核心关键词。

### 根因 3：`_run_quality_gate` 使用空契约，质检看不到真实故事上下文

**证据**

- `backend/app/services/chapter_writer.py:869`：`contract = build_chapter_contract(story_id=0, chapter_number=1, bp={}, bible={}, target_words=target)`。
- 本地直接构建结果：`build_chapter_contract(story_id=0, chapter_number=1, bp={}, bible={}, target_words=2000).items` → `[('length', 'hard')]`。
- 因此 `evaluate_chapter_quality(body, contract=contract)` 只能检查字数 + 机械正则；无法检查 `hero_name/story_event/foreshadow_*/hook/cast/forbidden/pov` 与 style pack 项。
- `chapter_writer.py:879-885` 调用 `build_quality_rubric`，但 `QUALITY_GATE_MIN_TOTAL = 35`（第 37 行）与 `QUALITY_GATE_MAX_REVISE_ROUNDS = 1`（第 39 行）全仓库无使用；五维分数只进 `report["rubric"]`，`_log_quality` 只写日志（920-937 行），`should_repair(snapshot)`（888 行）不看 rubric。

**影响**

只要 `run_quality_gate=True`，质量门看起来存在，但对真实交付清单几乎全盲；没有 target 时空契约连字数都没有。主写作路径 `writing/modes.py:105` 又显式 `run_quality_gate=False`，五维门在生产主链路本来就不运行；任何直连/脚本路径启用它会得到“已质检”的假安全感。

**建议补丁**

1. 给 `_run_quality_gate` 增加 `contract: ChapterContract | None = None` 参数；`stream_chapter_body` 增加可选 `contract` 参数；`writing/modes.py:82-106` 把真实 `contract` 传下去。
2. 没有真实 story/bp/bible 时明确 `report["contract"] = "missing"`，不要声称质量通过；`QUALITY_GATE_MIN_TOTAL` 要么接入决策（低分→报告/人工复核，不自动改文风），要么删除。
3. 增加测试：mock `build_chapter_contract`，断言传入的 `story_id/chapter_number/bp/bible` 来自真实上下文，而不是 0/1/{}。

### 根因 4：身体反应/“补情绪”提示词与去AI味目标相互打架

**证据**

- `chapter_writer.py:516`（HEAD 原文；工作区已部分软化）：第一层要求“为核心事件补即时情绪和必要身体感”；第 518 行第二层又要求“保留上一层补入的感知与情绪”——先强制补身体反应，再要求去AI时保留。
- 活跃的同类提示词：`chapter_writer.py:68` “危险先写身体反应，再写解释”；`chapter_writer.py:93` 节拍卡 `key_senses` 要求“2-3 处具体身体感”；`chapter_writer.py:324` 补写提示词要求“必要感官”。
- 相反的产品规则：`deai_rules.py:84`（工作区新版）“模板身体反应每章最多 1 次，只给情绪最高点”；`narrative_rules.py:19` “情绪全是身体反应”是 AI 指纹；`chapter_quality.py:171` 的 `SOFT_RULES` 却把 `body_feeling` 设为 `ge 3`（≥3 才算“好”）。
- 实测（`quality_benchmark.py`）：人工基线 `小说文章/AB测试/基线_家宴文_检测器100%人工.txt` 身体反应 0 次、平均句长 10.91、段落中位 21、对话 38.5%；候选 `deliverables/generation-stability-20261102/manuscripts/short/01.txt` 身体反应 5 次、平均句长 18.35、段落中位 37、对话 20.5%。候选正是“身体反应多、句子长、段落长”的 AI 画像，但提示词和部分指标仍朝这个方向推。

**影响**

生成时被要求“每章 2-3 处身体感”，初稿身体反应密度高于真人基线；后续修稿第一层再补、第二层保留，越修越像模板。若 `body_feeling` 软规则未来被调用，它还会奖励身体反应多，方向反了。

**建议补丁**

1. `_BEATS_SYSTEM` 的 `key_senses` 改为可选且最多 1 处，明确“优先动作/物件/空间细节，不写模板化身体反应”。
2. `_WRITER_SYSTEM:68` 改为“危险先写动作与判断，身体反应只在一处情绪最高点”；`_EXPAND_SYSTEM:324` 改为“必要的动作、物件细节（身体反应最多一处）”。
3. `_REVISE_SYSTEM:516` 删除“补即时情绪和必要身体感”，改为“补动作、对话、场景细节”；第 518 行删掉“感知”。
4. `chapter_quality.SOFT_RULES:171` 的 `body_feeling` 改为 `le 1` 或仅展示；添加 prompt 字符串回归测试。

### 根因 5：`plan_repair` 只修 hard，style 问题绕过修复；hard 修复又顺手把 style 提示塞给补丁

**证据**

- `chapter_repair.py:71-76`：`hard = [r for r in failed if r.severity == SEVERITY_HARD]; if not hard: return RepairPlan(kind="none", reason="no-hard-failure", ...)`。纯 style 问题不修。
- `chapter_repair.py:29-45` 的 `_INSTRUCTION_BY_ITEM` 包含 `story_event/foreshadow_setup/foreshadow_payoff/hook/cast/forbidden`，但这些契约项在 `chapter_contract.py:236-243、260-272、391-408、436-446` 全部是 `SEVERITY_STYLE`，永远进不了 hard 分支，等于死配置。
- `modes.py:167` 的 `should_repair(best_snapshot)` 现在默认 hard-only；style-only 章节连自动修复门槛都进不去。
- 反向问题：`chapter_repair.py:453-461` 在 hard 修复时传 `[r.detail for r in failed]`（全部失败项，不只是 hard）给 `patch_chapter_body`；`chapter_writer.py:871` 在 `_run_quality_gate` 也是 `failures = [item.message for item in snapshot.items]`（全部项）。一旦长度等 hard 项触发修复，style 提示也塞给补丁模型，容易顺手重写风格段落；而 `deliverables/generation-stability-20261102/README.md:34` 写的是“字数等硬伤优先修，不顺便重写所有风格提示”。

**影响**

纯 style/AI 味章节：`plan_repair` 返回 `no-hard-failure`，按钮“修这一章”实际不修，用户觉得“质检发现问题但返修没反应”。同时有字数硬伤 + style 问题：补丁收到大量 style 失败信息，整段重写，原本好的语气/句子被磨平——这是“越改越差”的直接路径。

**建议补丁**

1. `repair_chapter` 只把 `plan.item_ids` 对应的 `r.detail` 传给 `patch_chapter_body`；`_run_quality_gate` 用 `repairable_items(snapshot)` 或 hard-only 列表构造 `failures`，不要用 `snapshot.items` 全量。
2. `plan_repair` 对 style-only 返回新的 `kind="report-only"`（带 item_ids + 建议），UI 明确显示“需人工改稿/整段重写”，不要把 `none` 当“没问题”。
3. 若产品确实要“自动修文风”，另建 `style_revise` 路径：整段/整章重写，带 `style_baseline` 和作者样章，不要复用 `patch_chapter_body` 的逐段机械补丁。
4. 测试：hard 修复时补丁入参只含 hard item detail；style-only 时 `RepairPlan.kind == "report-only"`。

### 根因 6：验收只比较 hard/style 条数，无法判断“文字更好/更像人”

**证据**

- `chapter_quality.py:353-393` `accept_revision`：第 373-374 行 `if hard_c < hard_u: return True, "hard-improved"` —— 硬伤减少就直接接受，完全不管 style 是否变多（docstring 第 365 行还明确写“哪怕表达层变多”）；`test_revise_acceptance.py:118-128` `test_hard_improved_wins_over_style_regression` 把这个行为固化成测试。
- `chapter_quality_controller.py:192-196` `_new_failure_codes` 只比较 code 集合差，不比较同 code 的条数变化；候选把“模板高频词=1”变成“模板高频词=5”不会被当成新失败。
- `chapter_quality.py:15` `DIMENSIONS=("pace","hook","dialogue","tension","deviation")` 五维没有“文风自然度/人味/句子质感”；`build_quality_rubric` 的 `_QUALITY_SYSTEM`（17-29 行）也没有。`QUALITY_GATE_MIN_TOTAL`（`chapter_writer.py:37`）全仓库无引用；`_log_quality`（920-937 行）只写日志；`writing/modes.py` 根本没有调用 `build_quality_rubric`。
- 本地 `var/revise_trace.jsonl` 3113 条记录中，1206 条有修订轮次；被接受的 651 条里 `length-closer` 351、`hard-improved` 287、`style-improved` 仅 13。自动返修绝大多数在修字数/规范名，几乎不在修文风。

**影响**

一个候选可以“字数修好但更像 AI”，仍被 `hard-improved` 接受；一个候选“文风更像人但多一条破折号”可能被拒绝。质量门无法回答“这段文字是否更好”，这直接解释用户观感：机械项少了，但读起来更平、更像 AI。

**建议补丁**

1. `accept_revision` 的 hard-improved 分支要求 `style_c <= style_u` 且 `cand_template_count <= cur_template_count`；若允许用 style 换字数，必须标 `needs_human_review`，不能静默入库。
2. `judge_auto_repair` 的 `_new_failure_codes` 改为 `failure_counts: dict[code,int]`，比较同 code 条数。
3. 给 `DIMENSIONS` 增加 `voice`/`human`（内心吐槽、作者闲笔、对话毛边、句式自然度）；可用 `quality_benchmark.py` 的离线指标做报告型评分，不直接自动改稿。
4. 若保留 LLM 五维，低分至少作为 `needs_review` 报给作者，不要只写日志。
5. 加回归测试：hard 改善但 template 词/风格条数明显增加时，候选必须拒绝或标人工复核。

### 附加根因 A：主写作链路根本没有 LLM 质量评分；机械检查是唯一“质检”

- `modes.py:82-106` 调用 `stream_chapter_body(... run_quality_gate=False)`（105 行）；`stream_chapter_body` 的 1144-1145 行直接返回 `raw_body`，不进入 `_run_quality_gate`。
- `modes.py:133` 只调用 `evaluate_chapter_quality`（零 LLM），不调用 `build_quality_rubric`；后者只在 `chapter_writer._run_quality_gate` 和测试出现。
- 影响：主路径“自动质检”实际 = 正则模板词 + 少量硬规则 + 字数/契约；五维质量门是未接线后台代码，无法阻止“越改越平”。
- 建议：成本允许时在 `modes._ProseMode.write` 最终稿后加一次“报告型” `build_quality_rubric`（不自动改稿），记录到 `quality_note`/账本；不要打开 `run_quality_gate=True` 触发第二次修订。成本不允许则明确文案“本链路只有机械检查”。

### 附加根因 B：失败反馈粒度太粗 + 补丁范围太宽，天然把文字改平

- `chapter_quality.check_chapter_quality_items` 293-300 行只生成 `模板高频词=1（要求 ≤0）`、`AI味词密度/500字=2.8（要求 ≤1）` 这类汇总消息，没有具体命中词、段落号或原文位置。
- `chapter_writer.patch_chapter_body:275` 直接把这些 message 作为 failures；`_PATCH_SYSTEM:138-155` 不含 `deai_rules` 清单，也没有“只改具体命中句”的要求。
- `chapter_writer.apply_chapter_patch:234` 允许 `operations > max(40, len(paragraphs)//2)` 才拒绝，即 20 段章节最多可做 40 个操作（可重写全文）；`QualityPolicy.min_patch_preservation=0.55` 允许替换近一半段落。
- `expand_chapter_body:339-353` 没有 `style_baseline` 参数，短稿补写拿不到本书句长/对话/段落基线。
- 影响：模型只能靠猜，整段重写，原有口吻/节奏/句子被磨平；验收只看条数和漂移，55% 段落保留率又给了足够破坏空间。
- 建议：`QualityItem` 增加 `evidence`（命中词、段落 id、前后 20 字）；`patch_chapter_body` 增加 `max_operations`/`max_changed_paragraphs`（如段落数 20% 且 ≤8）；自动修复 `paragraph_preservation` 阈值从 0.55 提到 0.75；`expand_chapter_body` 增加 `style_baseline` 参数并在 `modes.py:204-218`、`_run_quality_gate:894-898`、`chapter_repair:437-445` 传入。

### 附加根因 C：质量阈值与生成目标、人工基准彼此不一致

- `deai_rules.py:81-82`（工作区新版）要求平均句长 8-15 字、对话 30-45%；`chapter_quality.py:165` 的 `HARD_RULES` 却把对话下限定为 0%（`range (0,75)`），1.8% 的纯叙述稿也会通过“对话占比”检查；`chapter_quality.py:176` 的 `SOFT_RULES` 把平均句长范围设为 14-32 字（与 8-15 相反）；`soft_warnings`（395-402 行）全仓库没有调用点。
- 实测 `quality_benchmark.py --baseline 基线_家宴文 --candidate manuscripts/short/01.txt`：平均句长 10.91 vs 18.35、段落中位 21 vs 37、对话 38.5% vs 20.5%、身体反应 0 vs 5；`check_chapter_quality_items` 对该候选没有报“对话占比”失败（0-75 全过）。
- 影响：质量门对 AI 腔最明显的指标没有约束；若启用 SOFT_RULES，14-32 还会把接近真人 8-15 的稿判“低于参考”。返修只能围着模板词/破折号打转，无法拉向真人基线。
- 建议：以 `deai_rules.STYLE_RULES` 和作者风格包为单一事实源生成 HARD/SOFT 阈值；dialogue 下限改 20-25%（或按 style pack `dialogue_ratio`）；avg_sentence 改 8-16、avg_paragraph 参考 15-30；body_feeling 改上限；把 `soft_warnings` 接入作者报告或删除。

## 3. 修复顺序（最小可执行）

### P0（先止血）

1. **停止 hard 修复误伤 style**：`chapter_repair.py:448-461` 只传 `plan.item_ids` 对应的 `r.detail`；`chapter_writer.py:869-871` 用 `repairable_items(snapshot)` 或 hard-only 列表；`patch_chapter_body` 增加 `max_changed_paragraphs`。
2. **让质量门使用真实契约**：`chapter_writer.py:846-917` + `stream_chapter_body:940-963` + `modes.py:82-106` 增 `contract` 参数并传递；空上下文标 `report["contract"]="missing"`；删除或接线 `QUALITY_GATE_MIN_TOTAL`/`QUALITY_GATE_MAX_REVISE_ROUNDS`。
3. **修复文风源**：删除 `_context.py:88-89` 的 `if style_layer: return "", ""`；`chapter_contract.py:326-337` 不要因 `style_template_active` 整体跳过 pack 参数；BASE 判断只看 `style_layer or style_profile`。
4. **统一身体反应规则**：`chapter_writer.py:68,93,324,516,518` + `chapter_quality.py:171`：删除“2-3处具体身体感”“危险先写身体反应”，`body_feeling` 改 `le 1` 或仅展示；补 prompt 回归测试。

### P1（验收与返回质量）

5. **修 acceptance**：`chapter_quality.py:353-393` + `chapter_quality_controller.py:192-257`：hard-improved 不得无条件接受 style 回退；`_new_failure_codes` 改计数比较；增加 `voice/human` rubric 作为报告型 veto；更新 `test_revise_acceptance.py:118-128`。
6. **修反馈粒度**：`chapter_quality.py:293-300` + `chapter_writer.py:275`：`QualityItem` 增加 `evidence`；补丁只允许针对 evidence 段落最小改动。
7. **补 style baseline 到补写路径**：`chapter_writer.py:339-353` + `modes.py:204-218` + `chapter_repair.py:437-445`。

### P1（指标单一事实源）

8. **统一质量阈值**：`chapter_quality.py:153-179` + `deai_rules.py:78-100`：dialogue 下限、平均句长、段落中位、身体反应上限从 STYLE_RULES/style pack 派生；`soft_warnings` 接入报告或删除；用 `quality_benchmark.py` A/B 回归。

### P2（代码卫生）

9. `chapter_quality.py:84-118` 合并重复定义（`SIMILE_PATTERN`/`ENUM_PATTERN` 各两次，`from dataclasses import dataclass` 位于模块中部）。
10. 当前工作区 `chapter_quality.py:214,216` 的 `re.sub(r"s", "", s)` 应为 `re.sub(r"\s", "", s)`（英文 s 会被误删，句长/段长统计偏差）。
11. `chapter_contract.py:455-456` 的 `_WRITER_ORDER` 无引用；`chapter_quality.py:395-402` 的 `soft_warnings` 无调用；`chapter_writer.py:37,39` 两个常量无引用——删除或接线。

## 4. 验证清单

1. **质量门契约测试**：mock `build_chapter_contract`，断言 `_run_quality_gate` 使用真实 `story_id/chapter_number/bp/bible`，且 `hero_name/story_event/hook` 失败能进入 `failures`。
2. **文风源测试**：`_style_sources(constraint, "模板")` 必须仍返回 `style_note/style_profile`；`stream_chapter_body` 的 system prompt 在 `style_layer` 存在时仍包含 `NARRATIVE_RULES` 与 `STYLE_RULES_BASE`。
3. **Prompt 约束测试**：断言 `_BEATS_SYSTEM`/`_WRITER_SYSTEM`/`_EXPAND_SYSTEM` 不再含“2-3处具体身体感”“危险先写身体反应”等；`_REVISE_SYSTEM` 第一层不再要求补身体感。
4. **Acceptance 回归**：hard 改善 + style 条数从 1 增至 3 + template 词不降 → 必须拒绝或标人工复核；现有 `test_hard_improved_wins_over_style_regression` 需要反向改写。
5. **Repair 路由测试**：style-only `plan_repair` 返回 `report-only`；hard 修复的 `patch_chapter_body` 入参只含 `plan.item_ids` 对应 detail。
6. **离线质量回归**：
   ```bash
   cd LazilyNovel/backend
   .venv/bin/python scripts/quality_benchmark.py \
     --baseline '../../小说文章/AB测试/基线_家宴文_检测器100%人工.txt' \
     --candidate '../../deliverables/generation-stability-20261102/manuscripts/short/01.txt' \
     --format summary
   ```
   修改前后对比平均句长/段落中位/对话占比/身体反应/比喻密度；要求向人工基线靠近，而不是只降模板词。
7. **现有回归**：
   ```bash
   cd LazilyNovel/backend
   .venv/bin/python -m pytest -q \
     tests/test_quality_gate_wiring.py tests/test_chapter_quality_controller.py \
     tests/test_revise_acceptance.py tests/test_chapter_quality.py \
     tests/test_chapter_repair.py tests/test_writing_modes.py
   ```
   本轮已跑前 4 个文件：67 passed（仅代表当前工作区，不代表修复后）。

## 5. 与 Lead 已改代码的衔接

审计时工作区已有未提交质量改动，标注如下，避免把修复中的代码误判为旧 bug：

- `chapter_writer.py`：已改为 `NARRATIVE_RULES` 常开、`STYLE_RULES_BASE` 兜底，并新增 `style_baseline` 注入（1035-1036、1106-1111）。方向正确；但 `style_note` 单标签仍触发 BASE，`_style_sources` 残留未修。
- `chapter_quality_controller.py`：`should_repair` 已加 `allow_style=False`（132-142），默认只修 hard；能止住旧 style-only 自动补丁伤害，但没有补 style 修复路径。
- `deai_rules.py`：新增 `STYLE_RULES_BASE`（93-100），扩写人味/句长/对话规则（78-89）；方向正确，但与 `_BEATS_SYSTEM` 冲突。
- `chapter_quality.py`：工作区改了句长/段长统计（208-247），但存在 `re.sub(r"s", "", s)` typo；`soft_warnings` 仍无调用点。
- 未修改关键文件：`chapter_repair.py`（仍 hard-only）、`chapter_contract.py`（style pack 仍被 template 跳过）、`_context.py`（`_style_sources` 仍清空）。

> 结论：若这些未提交修复保留，根因 2 可算“已部分修复”；根因 1、3、5、6 仍成立。根因 4 需要同时改 `_BEATS_SYSTEM`/`_WRITER_SYSTEM`，否则只是软化了 `_REVISE_SYSTEM` 文字，生成时仍会生产身体反应。

## 6. 一句话给决策层

**不要再加“自动修文风”的 prompt，先把“真实契约 + 真实文风源 + 人味验收”接进链路；在验收能判断“文字更好”之前，style-only 自动补丁应保持关闭，否则每修一次都可能把作者的声音磨掉一层。**
