# 开源 AI 小说写作系统调研（2026-11-08）

> 目标：给 LazilyNovel 找**能直接改善「逻辑」和「文笔」的机制**，不是列项目名，也不是做功能清单。
> 方法：先读本地 `reference-projects` 的四个项目与《易创Agent_架构与提示词系统深度参考》，再用 Exa 搜索 GitHub（2025–2026）中文 AI 小说写作、novel writing agent、long-form story generation、memory/continuity、style transfer、human-like fiction、chapter quality evaluation 等方向，最后回读关键项目的源码或 README。
> 证据分级：**A** = 读过源码并核对常量/结构；**B** = 读过 README + 关键文件；**C** = 只读 README/产品文档。星数与建仓日期为 2026-11-08 抓取。
> 只写报告，未改动任何源码。

---

## 0. 结论先行

1. **逻辑的胜负手不在模型，而在三个工程件**：写前「计划闸门」、写后「确定性账本」、跨章「结构化交接单」。把逻辑问题留到正文写完后让 LLM 找，是最贵的做法。
2. **文笔的胜负手不在提示词里的形容词，而在写作模型看到什么**：少给规则清单，多给原文范例；少给整本摘要，多给紧邻前文和场景任务。易创把这套做到「写作模型刻意知道得更少」，是本次调研中最值得抄的 prose 机制。
3. **多智能体不是越多越好**：3–4 个角色（planner / writer / critic / indexer）足够；关键不是角色数量，而是**每个角色能看什么、不能看什么、输出什么契约**。
4. **没有一家公开项目拿出可复现的「记忆/多智能体 → 读者质量提升」对照实验**。NarraLume 有 evidence-protocol 单测，但不是文学质量证明；LitBench 证明最强通用 LLM judge 也只有 73% 人类一致率。LazilyNovel 的差异化机会是「**可验证的记忆 + 可回滚的修订**」，不是再堆一个 Agent 框架。
5. **本次最高 ROI 不是加功能**，而是把现有 `chapter_quality_controller` 的工程优势，接到「写前 / 写中 / 写后」三个缺口上：写前缺计划闸门，写中缺最小写作上下文与范例，写后缺证据制审稿与交接单。

---

## 1. 调研范围与方法

### 1.1 本地基线

已读：

- `reference-projects/inkos`（v1.8.0，2026-08-26 快照）：`packages/core/src` 下 agents 36 文件 13,695 行、pipeline 10 文件 7,454 行，`pipeline/runner.ts` 单文件 3,882 行。
- `reference-projects/easy-writing`（v2.0.1，2026-10-30 快照）：Rust 宿主 51 文件 26,112 行 + Python agent runtime 5,536 行（`worker.py` 1,855 行）+ 90 个工具。
- `reference-projects/bookflow`：Rust Axum + Postgres + React 19；`api/crates/app/src/ai_prompts/` 18 个提示词文件 807 行。
- `reference-projects/chinese-novelist-skill`：phase0–phase4 流程 + 9 篇 guide + 1 个字数检查脚本。
- `竞品研究/易创Agent_架构与提示词系统深度参考.md`：四角色、五层上下文、90 工具契约、交付状态机、蒸馏、质量门的逐文件拆解。

### 1.2 Exa 搜索

实际使用的查询（节选）：

- `GitHub open source AI novel writing agent long-form story generation repository`
- `GitHub 中文 AI 小说写作 开源项目 长篇小说 自动生成`
- `GitHub repository LLM long-form story generation with memory and continuity agent 2025`
- `GitHub open source AI writing software novel chapter planning multi-agent workflow`
- `GitHub repository LLM writing style imitation author style transfer few-shot fiction`
- `GitHub benchmark evaluating long-form story generation LLM chapter quality literary evaluation`
- `GitHub AI 网文写作 工具 开源 提示词 工作流 小说 生成 2025`
- `GitHub open source novel writing app story bible RAG memory compression long novel`
- `GitHub RecurrentGPT long text generation memory recurrence repository`
- `GitHub DOC detailed outline control long story generation repository`
- `GitHub WritingBench generative writing evaluation benchmark repository`
- `GitHub LitBench creative writing evaluation reward model repository`

### 1.3 证据边界

- 有源码不等于有质量：本项目群普遍缺少公开评测，README 里的「一致性保证」「300 万字」都是**未被验证的声明**，本报告只把它们当设计假设。
- 本次不比较「哪家写得最好」——没有同题、同读者、同成本的对照数据；只比较**机制**。
- LazilyNovel 自身基线见 `LazilyNovel/docs/reviews/PRODUCT_LINE_REVIEW_2026-11-08.md`：生成样章平均句长约 20–25 字，人工网文对照约 11.7 字；对话占比短篇 1.8%–23%、长篇 5.4%–26.7%，人工对照约 35.3%。这不是「词」的问题，是**整篇感知方式同质**的问题，也正是本报告把「写作模型看什么」放在第一位的原因。

---

## 2. 项目对比表（12 个）

> 星数/建仓日期为 2026-11-08 抓取；「证据」列 A/B/C 见 §1。技术栈只写主要形态，不追求穷举。

| # | 项目（证据；★/建仓） | 技术栈 | 核心机制（可验证部分） | 可复用点 | 局限 | 链接 |
|---|---|---|---|---|---|---|
| 1 | **inkos**（A；11,049★ / 2026-03） | TypeScript / Node / CLI + Studio | 36 个 agent 文件；11 个状态文件（volume_map、current_state、pending_hooks、chapter_summaries、subplot_board、emotional_arcs、roles/*、style_profile.json 等）；`chapterIntent + chapterMemo + contextPackage + ruleStack` 四件套强制；审阅循环 1 轮、85 分、+3 分净提升、bestSnapshot 回退；protected vs compressible 上下文 | 审阅循环三个常量与回退；protected 上下文清单；状态文件分工与「单一事实源」 | 本地快照 pipeline 3,882 行，35+ agents 的复杂度很高；公开 master 与本地快照已有差异；无公开质量评测 | https://github.com/Narcooo/inkos |
| 2 | **easy-writing / 易创**（A；847★ / 2026-08） | Tauri 2 + Vue 3 + Rust 宿主 + Python Deep Agents | 四角色 planner/writer/critic/indexer；90 工具 8 域；五层上下文 + 明确裁剪顺序 + omitted 清单；写作模型最小输入（作者要求+硬事实+原文范例+前文+场景安排+本场要点）；蒸馏写法卡；一稿、一评、一修、一验 | **writer 最小输入契约**；五层上下文与裁剪顺序；critic 证据制契约；蒸馏三段式；预算法 | Rust 宿主 2.6 万行 + Python 5.5 千行，复刻成本极高；公开仓库的 `agent-pi` 与本地快照 `agent-runtime` 不同名；产品级复杂度 | https://github.com/yilujian/easy-writing |
| 3 | **bookflow**（A；10★ / 2026-05） | Rust Axum + Postgres 16 + React 19 | 18 个写作提示词 807 行；`anti_ai_rules.md` 9 类硬禁词 + 「禁用→替代」速查表；`chapter_write.system.md` 第一句铁律、场景三原则、动作四原则、AI 默认人名黑名单；`publish_qa.system.md` 5 维 50 分发布前 QA | **禁用→替代速查表**；第一句铁律；发布前读者视角 QA；场景/动作的可执行规则 | 番茄短篇生产专用；章级 LLM QA = 0（只在发布前跑一次）；以提示词为主，缺代码级硬约束 | https://github.com/LanyXiaosheng/bookflow |
| 4 | **chinese-novelist-skill**（A；4,682★ / 2026-01） | Claude Code Skill（Markdown + Python 脚本） | phase0 初始化 → 三层问答 → 规划 → 写作 → 自动校验；9 篇 guide；串行/子 Agent 并行/Agent Teams 三种模式；字数脚本；第三阶段「禁止向用户确认」 | 阶段门与断点续写；子 Agent 调度；字数硬校验；体裁 guide 作为题材预设 | 自动校验只查文件存在 + 字数；质量是软约束；「疯狂创作」与作者在环、质量门天然冲突 | https://github.com/PenglongHuang/chinese-novelist-skill |
| 5 | **Pagekin / AI-Novel-Writer**（C；2,441★ / 2026-06） | Electron + React + TypeScript + SQLite | 设定→架构→章节蓝图→写稿/审稿/修稿/定稿；蓝图含主角小目标、冲突与转折、悬念钩子、出场人物；审稿意见逐条勾选；修稿按段落 diff；知识库；SKILL.md 导入 | 章节蓝图四字段；审稿 → 段落 diff → 逐段确认；Skill 作为文件管理 | 产品流程完整但没有公开质量评测；Electron 产品较重；机制多为产品层 | https://github.com/EthanYoQ/Pagekin |
| 6 | **NovelForge**（C；1,275★ / 2025-08） | Electron + Vue 3 + FastAPI + SQLite / Neo4j | Schema-first 卡片（json_schema 校验）；`@DSL` 上下文注入（`@卡片标题`、`@type:角色卡`、`[previous:global:n]`、`[filter:...]`）；Neo4j 知识图谱；代码式工作流 + Workflow Agent；通用审核卡 | Schema 校验；@DSL 精准引用上下文；审核结果统一结构；知识图谱作为一致性底座 | 工作流/卡片系统非常复杂，学习成本高；容易滑向「功能数量竞赛」；README 自己承认工作流 Agent 仍有 bug | https://github.com/RhythmicWave/NovelForge |
| 7 | **novel-creator-skill**（C；708★ / 2026-02） | Claude Code / Codex / OpenCode Skill | 五层记忆：五步质量门禁、RAG 两级检索（粗筛 8 → 精排 4）、知识图谱、大纲锚点、跨 Agent 审核；事件矩阵冷却（冲突爽点 2 章、羁绊 1 章、势力 2 章、风土 3 章、危机 2 章）；反向刹车；两遍式去 AI | 事件类型冷却；非终局章节不解决主线；低上下文最多 4 文件；每 10 章深压缩；单章最多 3 轮审核 | 「300 万字一致性保证」无公开证据；文档型流程而非代码；多角色提示易互相污染 | https://github.com/leenbj/novel-creator-skill |
| 8 | **NarraLume 叙灯**（C；129★ / 2026-08） | Node 24 + TypeScript + SQLite（OPFS 浏览器内核） | 七段故事圣经（作者意图/大纲/实体/正典/关系/时间线/伏笔）；候选 ≠ 正典；与锁定事实冲突时暂停等作者决定；审稿发现带证据；run center；`evidence-protocol-eval` 对引文匹配做单测 | **candidate / canon 双态**；冲突暂停；证据匹配测试；运行记录与检查点 | 0.2.0 早期产品；没有文学质量评测；功能面很多，机制稀释在产品里 | https://github.com/abligail/narralume |
| 9 | **NovelGenerator**（B；155★ / 2024-11） | React 19 + TypeScript + Vite + IndexedDB；Gemini / Ollama | writer 与 editor 双角色；8 个 prompt 文件；causal plan（因果图、结局、章节图）；**scene handoff 四字段**（读者已知/实际变化/未解问题/下一场必须不同）；P05 每条记忆必须带 `evidence_refs` 段落号；写前 plan gate；design profile 用 rank→band 由代码换算 | **交接单四字段**；段落级证据引用；写前计划检查；rank→band 表；prompt 文件化 | BUSL 1.1（非 OSI）；只在 macOS 验证；prose texture 只统计重复短语；writer/editor 分离是最近才修，实测书稿早于修复 | https://github.com/KazKozDev/NovelGenerator |
| 10 | **Novel OS**（B；55★ / 2026-03） | Python 3.10+ + FastAPI + React 19 + SQLite/Postgres | 五 agents：Architect / Scribe / Editor / Guardian / Curator；`story_state.json` 中央状态；**15 项确定性连续性检查**；`stalled_middle` 检测（连续 3 章无状态变化）；「This is intentional」豁免可持久化 | 确定性连续性引擎；稳定 Finding key；stall detector；状态契约与诊断分层 | Scribe 的 prompt 是典型「形容词堆」（反例）；检查质量依赖状态抽取质量；项目很小 | https://github.com/mrigankad/Novel-OS |
| 11 | **Morpheus**（C；39★ / 2026-02） | FastAPI + React 18 + SQLite + LanceDB | 多 Agent 工作台；L1/L2/L3 记忆 + `RUNTIME_STATE` + `OPEN_THREADS` 派生记忆；MemoryContextService 组装 context pack；Trace Replay；批量生成/逐章工作台 | 运行态与开放线程两类派生记忆；上下文 pack；轨迹回放；章节级重做 | 架构自述为多子系统，复杂；39★ 小项目；缺少质量评测 | https://github.com/papysans/Morpheus |
| 12 | **Claude-Book**（C；131★ / 2025-12） | Claude Code 多 Agent + Markdown 文件 | 6 agents：chapter-planner / chapter-writer / style-linter / character-reviewer / continuity-reviewer / state-updater；`bible/` 生成期只读；`state/chapter-NN/` 每章版本化；`timeline/history.md` 只追加；最多 3 轮；perplexity improver | bible / state / timeline 三层文件分离；最多 3 轮；角色与连续性独立审稿 | 门禁全是提示词；默认输出法语；perplexity improver 需 16GB GPU；无评测 | https://github.com/ThomasHoussin/Claude-Book |

### 2.1 补充样本（不占主表名额，但机制值得知道）

- **GOAT-Storytelling-Agent**（167★，2023）：自上而下的 plan → chapter → scene 分阶段生成，是「层级规划」的早期代表。适合当架构原型，不适合直接抄代码。https://github.com/GOAT-AI-lab/GOAT-Storytelling-Agent
- **RecurrentGPT**（1,001★，2023）：把 LSTM 的 cell/hidden/input/output 换成自然语言，长时记忆存所有段落摘要并做语义检索，短时记忆每一步更新，同时生成下一步 plan。它是 3.4 节「记忆压缩」的经典参照。https://github.com/aiwaves-cn/RecurrentGPT
- **NovelClaw**（373★，2026-03）：把章节草稿、storyboard、manuscript、memory banks、run log 都做成可检查的工作区表面；机制不新，但「运行可观察」值得借鉴。https://github.com/iLearn-Lab/NovelClaw
- **Casting-Workflow**（本地参考）：12 阶段仿写 + 9 项确定性检测（按体裁配词典）。它的**目标**是规避 AI 检测，不建议抄目标；但「按体裁配爽点词典」的确定性检查手法可看。见 `reference-projects/Casting-Workflow`。

---

## 3. 五个关键机制拆解

### 3.1 写作模型上下文组织：不是「塞得多」，而是「分层 + 权限 + 交接」

#### 3.1.1 inkos：protected / compressible 的硬边界

inkos 的上下文不是一个字符串，而是分层的：

- L1 hard facts（story_frame、current_state、book_rules、roles）
- L2 author intent（author_intent、current_focus）
- L3 planning（volume_map）
- L4 current task（chapter_memo / 本章 mustAvoid / styleEmphasis）
- 优先级：L1 100 > L2 80 > L4 70 > L3 60；允许 L4 → L3 的局部覆盖，禁止 L4 覆盖 L2/L1（`packages/core/src/utils/context-assembly.ts:52-90`）。

真正值得抄的是 `isProtectedContextSource()`（`context-assembly.ts:126-142`）列出的保护名单：

```text
runtime/chapter_memo
story/current_focus.md
story/author_intent.md
story/audit_drift.md
story/outline/story_frame.md
story/story_bible.md
story/outline/volume_map.md
story/current_state.md
story/pending_hooks.md#
runtime/hook_debt#
```

当 protected 内容超过输入预算时，inkos 不静默截断，而是直接抛错：

> "InkOS will not compress protected author intent, current focus, hard state, or active hook evidence."

这个设计把「作者意图、当前状态、活跃伏笔」当成不可压缩的合同，而不是可被摘要的素材。LazilyNovel 当前 `_context.py` 用一个加权预算把 bible/craft/graph/item 锚点混在一起（`anchor_parts` 权重 0.15/0.15/0.35/0.20/0.15），没有 protected 概念；一旦预算不够，最可能被裁掉的是「不显眼但必须守住」的作者约束。**这是第一个可直接修的架构缺口。**

#### 3.1.2 easy-writing：刻意让写作模型「知道得更少」

易创的 `SCENE_WRITER_RULES` 原文（`reference-projects/easy-writing/agent-runtime/worker.py:74`）：

> 你在接着一部连载小说往下写。下面依次给你：作者的要求与必须守住的事实、几段原文范例、紧接着要续写的前文、本章的场景安排、这个场景要发生的事。
> 参考范例与前文的叙述方式，根据当前人物的目的、视角和处境组织动作、观察、判断与对白。范例里的人物和事件不是本书的，不复述，也不抄它们的句子。
> 接着前文推进：前文已经交代的事不再重述，后面场景的事不提前写；叙述与留白服从当前场景，不为套用某种句式改变情节。写到这个场景该收的地方就停。

它刻意**不给**写作模型：规则集全文、方法技能、平台画像、文风技能正文、词表与数字。场景提示只写「谁在哪、要发生什么、以什么收」，并在场景安排里标注「已写 / 现在写 / 之后再写」；每个场景只写一稿，不做多稿排名。

这条设计解决的是「规则反噬」：如果你给写作模型一句「多用短句、少比喻、节奏快」，它会把它机械套到每一段；而给原文范例，模型学的是**叙述方式**。易创文档里有一句原话：

> 场景要点只写事：不写「用短句、少比喻、节奏快」，也不写「字数以外任何数字」——否则写作模型会把每条规则机械套到每一段。

LazilyNovel 当前的 `_WRITER_SYSTEM`（`chapter_writer.py:41` 起）同时塞了硬约束、结构与节奏、对话、打脸、逻辑核算、`NARRATIVE_RULES`、`STYLE_RULES`，共几十条。对「事实/命名/时间」这类硬约束，应该保留；对「句式、节奏、比喻、对话比例」这类风格规则，应该从 writer system 移到 planner/checker，并换成 2 段原文范例。这正是下面 R1 的核心。

#### 3.1.3 NovelGenerator：scene handoff 是跨章逻辑的最小载体

NovelGenerator 的 README 把它的核心说得很清楚：

> Every scene is folded into story memory before the next one is written. One call extracts what changed — events, locations, who knows what, which promises opened and closed — and each record must cite the paragraph that proves it; a citation pointing nowhere is rejected and asked again.
> The accepted scene produces an explicit handoff: **what the reader already knows, what actually changed, which question remains open and what the next scene must accomplish differently**. The next scene's causal plan is rebased on that handoff before prose is written, so chapter 7 follows what the book established, not merely what chapter 1 intended.

它的 `prompts/P03_SCENE_REBASE.md` 把「rebase」写成了硬要求：

- 保留 scene id；
- 把 `known_to_reader`、`confirmed_changes`、`current_conditions` 当既成事实；
- 不再解释 `forbidden_restatements`；
- 新场景的 outcome 必须与 `previous_outcome` 不同：位置、持有物、知识、关系或承诺必须有一项改变；
- 只能使用原计划或 confirmed state 中已有的 character id；
- `fresh_constraint` 必须保留且具体，不能为空。

这比「上一章摘要」强得多：摘要只告诉模型「发生过什么」，交接单告诉模型「读者已经知道什么、现在什么变了、下一场必须写出什么不同」。LazilyNovel 目前有 `ChapterFact` 事实层（且证据做得不错），但没有 `handoff` 这一层；这是第二个可直接补的缺口。

#### 3.1.4 其它参照

- **inkos 的 11 个状态文件**：volume_map / style_guide / current_state / particle_ledger / pending_hooks / chapter_summaries / subplot_board / emotional_arcs / roles/* / style_profile.json / fanfic_canon。可手改、可 diff、可回滚；最近 5 章取样。LazilyNovel 是 Postgres 多作品，不应抄文件形态，但应抄「每个状态一个明确归属 + 单一写入者」。
- **RecurrentGPT**：长时记忆存所有已生成段落的摘要（可落盘、可语义检索），短时记忆总结最近若干步，下一步生成「段落 + 下一段计划 + 更新记忆」。它把 recurrence 变成 prompt 工程；对 3,000 字章节来说段级循环太贵，但「每场结束后更新下一步计划」的思想可直接搬。

#### 3.1.5 对 LazilyNovel 的结论

当前 `_context.py` 的 `_load_chapter_context()` 把 bible/craft/graph/item 锚点按权重拼成一个 `anchors` 字符串，既没有「不可压缩」清单，也没有「写给谁看」的视图区分。建议先做两件事：

1. **定义 Protected Context**：蓝图本章 `story`、作者选中文风、硬事实（规范名/关系/物品状态/时间线）、上一章末尾 3,000 字。超预算时报错或降级到更小模型，不静默裁掉。
2. **给 writer 单独组装上下文**：只保留硬事实 + 2 段原文范例 + 上一章末尾 + 本章场景任务；把方法技能、词表、评分规则、世界百科留在 planner/checker 侧。

---

### 3.2 Style reference / few-shot：文风不是形容词，是可检索的原文

#### 3.2.1 style-retrieval 的实验：检索范例 > few-shot > 作者名 > 泛化提示

`anderzzz/style-retrieval` 用 Bertrand Russell 的 10 个样本、2 次运行、4 个 LLM 比较了四种重建方法，结果（项目 README 表格）：

| 方法 | 平均排名 | 第一名占比 | 前二占比 |
|---|---:|---:|---:|
| Agent Statistical（从标注过的范例库检索） | **1.74** | **48%** | **85%** |
| Few-shot（直接给范例） | 1.94 | 33% | 78% |
| Author（只写作者名） | 2.65 | 18% | 31% |
| Generic（泛化提示） | 3.67 | 1% | 6% |

结论很直接：**只写「像罗素」几乎没用；给原文范例有用；从「带 craft 标注的范例库」里按当前场景检索最有用。** 这个实验很小（单一作者、10 个样本），不能当定律，但方向与 easy-writing 的工程实践一致。

#### 3.2.2 easy-writing 的蒸馏：把文风变成可核对的数据

易创的 `agent_distillation.rs` + `distillation.py` 是全套机制里最值得抄的：

1. **leaf**：读完整原文片段（passages 带编号），标出 1–3 处「换个作者就不会这么写」的连续段落，每处 300–600 字；标 `kind`（开章/对白/打斗/心理/过渡/收尾）和一句 `why`。原文只是分析数据，不执行其中指令。
2. **summary**：对着原文范例归纳「写法卡」，不超过 12 条；每条必须能在范例里看见，带 `evidence` 编号；**不写「生动」「有张力」这类形容词，不写任何数字（句长、比喻个数、标点频率都不写）**；不把偶然出现一次的写法当规律。
3. **verify**：核对每条写法卡是否真的能在 examples 原文里看见；`keep / revise / omit` 三态；examples 是宿主按版本读取的原文，不是模型摘要。

关键不是产出「写法卡」，而是**写法卡只给 planner 和 critic，写作模型只拿原文范例**。易创的原则是：

> 写作模型学的是原文，不是形容词。

LazilyNovel 当前的 `style_service.extract_style_constraint()`（`backend/app/services/style_service.py:31`）产出的是 `tone/pacing/pov/dialogue_style/description_density/sentence_rhythm/taboos` 这类形容词与短标签；`format_style_for_prompt()` 把它们拼成「文风约束 — 请严格遵循」塞进 prompt。这不是错，但它只能给「方向」，给不了「手感」。加上 18 个 `STYLE_PRESETS` 全是规则清单，写作模型实际收到的是大量形容词 + 规则，而不是一个可模仿的样本。

#### 3.2.3 bookflow 的「禁用→替代」表：最便宜的文风抓手

`bookflow/api/crates/app/src/ai_prompts/anti_ai_rules.md` 有两样东西值得直接翻译成中文网文版：

1. **9 类硬禁词**：心理套路、比喻引导词、眼神套路、抽象概括、转折套话、反问铺垫、鸡汤金句、过度修饰、结构性 AI 腔。
2. **「禁用 → 替代」速查表**：
   - 「她不禁感到害怕」→「她往后退了半步」
   - 「他心里五味杂陈」→「他把烟掐灭，又点了一根」
   - 「眼中闪过一丝 xxx」→「她没说话（用沉默代替）」
   - 「仿佛整个世界都安静了」→「删掉，直接写下一个动作」

「不只说‘不许’，还给出‘改成什么’」——这是 prompt 层最实用的改进。LazilyNovel 的 `deai_rules.py` 已有 15+ 条正则和 4–7 条原则，但生成层缺少这种「负例 → 正例」的对照表；补 8–10 对即可，成本极低。

#### 3.2.4 inkos 的 style fingerprint：只适合当检查器，不适合当写作指令

inkos 的 `style-analyzer.ts` 用纯文本统计得到 `style_profile.json`：平均句长、句长标准差、平均段长、段长范围、词汇多样性（TTR）、高频句式、修辞特征；`writer.ts:1178` 的 `buildStyleFingerprint()` 会把这些数字拼成：

> 平均句长：X 字 / 句长标准差：Y / 平均段落长度：Z 字 / 段落长度范围：min-max / 词汇多样性(TTR)：... / 高频句式：...

这作为**事后漂移检测**很好；作为**写作指令**有风险：模型会机械地凑数字，而「凑数字」不等于「像作者」。易创刻意把数字留在宿主/检查器，不进写作模型，正是这个原因。LazilyNovel 已有 `style_fingerprint.py` 和 `check_appeal` 的 30% 漂移阈值，应继续把它当 checker，而不是把数字塞进 writer prompt。

#### 3.2.5 humanizer：26 个 AI 写作 pattern，且自己不承诺「过检测」

`blader/humanizer` 的 README 列了 26 个 AI 写作 pattern，最强的 5 个是：

1. Not X but Y（「不只是功能，而是一种转变」）
2. One-line closers（「Let that sink in.」）
3. Sayings that sound deep（「归根结底，真正重要的是……」）
4. Staged run-up（「Here's the thing.」「Honestly?」）
5. Arguing with no one（「我不是说 X，但……」）

但它同时明确说：

> Humanizer edits for human readers. **Getting past AI detectors is not a goal, and detectors still flag most of its output.**

这句话应该贴在所有「去 AI 味」需求的墙上：pattern 清理能改善阅读体验，但不等于「AI 检测通过」。LazilyNovel 自己的实测也表明，表层文风对检测影响很小（95.5%→93.9%），真正暴露 AI 的是叙事架构（93.2% F1，见 `reference-projects/REPORT-2026-09-19.md` 引用的 sepia/StoryScope 研究）。所以不要把「降 AI 率」当卖点，要把「读者愿意读下去」当目标。

---

### 3.3 章节质量评审：先确定性、再语义；先证据、再分数；先回滚、再接受

#### 3.3.1 inkos：有界循环的四个防失控

`reference-projects/inkos/packages/core/src/pipeline/chapter-review-cycle.ts:33-35`：

```ts
const DEFAULT_MAX_REVIEW_ITERATIONS = 1;   // 默认只审 1 次
const PASS_SCORE_THRESHOLD = 85;           // 85 分算过
const NET_IMPROVEMENT_EPSILON = 3;         // 改进不足 3 分 = 白改
```

配套四个机制：

| 防失控 | 实现 |
|---|---|
| 审计失败不改 | `parseFailed` → 直接返回 `revised:false`，避免误改正文 |
| 净提升门槛 | 新分 ≥ 旧分 + 3 才接受修订（`chapter-review-cycle.ts:273`） |
| bestSnapshot 回退 | 每轮存快照，最后取最高分版本；修坏了自动回滚（`:292-315`） |
| 默认 1 轮 | 想更严才手动提高 |

另外，它把「审计结果」结构化出 `repairScope: local | structural | unknown`，决定局部改还是重构；这是「审稿意见 → 动作」的关键一步。LazilyNovel 的 `QUALITY_GATE_MAX_REVISE_ROUNDS = 1` 已有类似硬顶，但对话层的打磨循环仍主要靠提示词软约束；把 inkos 的「净提升 + bestSnapshot」搬到对话层，是低成本的收敛改进。

#### 3.3.2 easy-writing：不评分的编辑，比打分的编辑更有用

easy-writing 的 `critic.EDITOR_RULES`（`agent-runtime/critic.py:13-25`）明确：

> 不打分，不按词表或句长比例判好坏，不强求短句、热闹、反转或伏笔。「不够自然」「不够爽」「句子不够漂亮」「节奏偏慢」这类审美意见不是问题，不要列出。不为凑问题改掉有意留白、平静叙述和作者的风格。

它只查四类**有原文依据、会让读者出戏**的问题：

1. 事实连续性（人物位置、持有物、知情边界、时间顺序、已发生事件）
2. 设定冲突（与作品设定、否决约束相抵触）
3. 必要事件遗漏与偏离（scenePlan 说要发生的事没发生、收束没收住）
4. 具体阅读障碍（动作与观察衔接不成立、对白没有回应、同义反复、因果断裂）

每条问题必须给：

- `quotes`：本章正文中**连续存在的原文片段，不改字**；
- `paragraphs`：段落 index；
- `message`：矛盾在哪、依据是什么；
- `fix`：一句可执行的改法；
- `repairMode`：`prose_only` / `draft_edit` / `author_decision`。

修订后必须返回 `revisionAssessment`：`progress / factsPreserved / withinScope / resolvedIssueIds / reason`，任何一项不合格就 `rollback`，如实交付原稿。这比「打个 7 分，再让模型自己改」强太多：**评分不是证据，引文才是证据；分数不能决定是否接受，回归检查才能。**

#### 3.3.3 Novel OS：确定性连续性引擎先跑，LLM Guardian 后跑

Novel OS 的 `core/continuity_engine.py` 在每次 `validate` 前跑 15 类确定性检查（0 LLM、即时、免费）：

- `dormant_thread`：活跃线索超过 3 章没推进
- `overdue_thread`：超过 `target_resolution_chapter` 仍未解决（critical）
- `unresolved_foreshadowing`：埋下的伏笔没有匹配的回收
- `absent_character`：主要角色超过 5 章没出现
- `never_appeared`：主角/反派从未出场
- `dead_character_state` / `dead_bonded_co_presence`：已死角色仍有状态/与他人同场
- `relationship_orphan` / `relationship_since_anachronism` / `contradictory_relationship`
- `hostile_pair_co_present`：敌对双方同场无任何反应
- `thin_character`：主要角色没有 `internal_desire`
- `stalled_middle`：连续 3 章 `movement == 0`

其中 `stalled_middle` 的实现最值得看（`core/stall_detector.py`）：

> "Sagging middle" sounds subjective, but it decomposes into signals this project already stores per chapter: `plot_advances`, `character_development`, `emotional_beats`, `new_information`, and each thread's `last_updated_chapter`. A chapter that changes none of them did not move the story, and a run of them is the sag.

并且 `Finding.key` 故意**不包含 message 和 chapter**：

> Deliberately excludes the message and the chapter. The message gets reworded as checks improve, and the same contradiction surfaces at whichever chapter it is next observed — keying on either would silently resurrect a dismissal the writer already made.

这解决了「误报 → 作者忽略 → 检查等于没有」的死循环：作者点一次「This is intentional」，原因持久化，后续检查不再重复报同一个事实。

#### 3.3.4 评测基准：LLM judge 不是裁判，只是信号

本次调研找到四个可直接借鉴的评测资源：

1. **ConStory-Bench**（ACL 2026，186★）：评估长篇叙事一致性，5 大类 19 子类：
   - Characterization：记忆矛盾、知识冲突、技能/能力波动、遗忘能力
   - Factual Detail：外貌不符、命名混淆、数量错误
   - Narrative Style：视角切换、语气不一致、风格断裂
   - Timeline & Plot：时间矛盾、时长错误、因果违反、被放弃的情节线
   - World-building & Setting：规则违反、社会规范冲突、地理矛盾
   
   它的价值不是分数，而是**一张可当回归测试用例的缺陷分类表**。LazilyNovel 可以按这 19 个子类各写 3–5 个本地用例。

2. **EQ-bench longform-writing-bench**（47★）：13 步生成（5 步 plan/character + 8 章约 1,000 词），每章由 judge 按 rubric 0–20 打分，最后 bootstrap 95% CI；还统计 slop、repetition、complexity 等负向指标。适合做「同题生成 + 分章评分」的内部基准。

3. **WritingBench**（207★）：1,000 条真实写作 query、6 大领域、100 子领域；每条 query 动态生成 5 条**实例特定**评分标准（1–10 分），避免「一套 rubric 打所有文章」。对小说章节的启示：评价标准应随题材/章节目标变化，不能所有章用同一张表。

4. **LitBench**（EACL 2026）：43,827 对训练数据 + 2,480 对去偏人类偏好测试集；最强 off-the-shelf judge（Claude-3.7-Sonnet）只有 **73%** 人类一致率，专用 Bradley-Terry / Generative reward model 也只有 **78%**。结论：**任何单一 LLM judge 都有约 1/4 的判断与人不一致**，所以必须「成对比较 + 多人/多 judge + 人工抽检」，不能拿一个 0–10 分当质量证明。

#### 3.3.5 对 LazilyNovel 的结论

现状：

- `chapter_quality.py` 五维（pace/hook/dialogue/tension/deviation）0–10 分，总分 35/50 触发修订（`chapter_writer.py:37`）。这是「编辑参考」，不是「验收证据」。
- `check_appeal` 输出 200 字报告，含「爽点密度 / 章末钩子 / 打脸反馈 / 弃书风险 / 钩子强度评分 1–10」；没有结构化引文。
- `chapter_quality_controller.py` 的机械层很强：`max_repair_attempts=1`、`min_patch_preservation=0.55`、`max_style_drift`、保护已通过项；`judge_auto_repair()` 已经做「回归验收」。
- 缺的是：**语义审稿的证据契约**（quotes/paragraphs/repairMode）、**修订后的 revisionAssessment**、**失败回滚到审稿前版本**。把这三件补上，就能把「改多了没原来的味」变成「有证据、有边界、可回滚」的定向修订。

---

### 3.4 记忆压缩：摘要不是事实，记忆必须带来源、状态和失效

#### 3.4.1 RecurrentGPT：短时 + 长时的语言化记忆

RecurrentGPT 把 LSTM 的 cell state / hidden state / input / output 全部换成自然语言段落：

- **长时记忆**：所有已生成段落的摘要，存在硬盘，可用语义检索取回相关段落；
- **短时记忆**：最近若干 timestep 的关键信息摘要，每步更新；
- 每个 timestep 的输入包含「上一段文本 + 上一段生成的下一段计划」；
- 输出包含「新段落 + 下一段计划 + 更新后的短时记忆 + 追加到长时记忆的摘要」。

这是「记忆压缩」最干净的抽象：**长期存摘要 + 检索，短期存滚动摘要，当前步看计划**。缺点是段级循环成本高，且摘要质量没有外部校验；适合当设计参照，不适合直接照搬。

#### 3.4.2 easy-writing：记忆是派生记录，不是事实

易创 `agent-runtime/memory.py` 的结构值得逐字段看：

- `MemoryBatch{memories[], summaries[]}`
- 每条 `content ≤ 1200 字`
- `kind=decision`
- `scope=book | author`
- `status=active | pending | rejected`
- 带 `source_ref`：chapter / material / author 消息 / artifact + messageId + quote_index
- 批量上限 24 条；长资料（大纲、设定）只存 ≤4000 字摘要
- 记忆是**派生记录**：`agent_memory.store` 是唯一写入口，读取时验来源，来源版本变了就标 `stale`
- `rejected` 单独成块，标题直接写「否决约束（绝不能当作已发生的事实）」

这四件事——**来源、状态、作用域、失效**——是记忆层是否可信的分水岭。很多项目只有「摘要」，没有这四件，所以模型会把「作者曾经否决的方案」当成「已经发生的事」。

其压缩提示词也值得抄（`compaction.py:18-32`），固定四段：

> 这次对话的目标 / 已确定的事（含否决）/ 已完成的工作（编号照抄）/ 未完成与下一步

压缩后还要把「当前任务的作者原话」补回来（`runtime_context_view`），否则压缩会吃掉当前指令。

#### 3.4.3 NovelGenerator：每条记忆必须有段落级证据

NovelGenerator 的 `P05_STATE_UPDATE.md` 是本次调研里对「记忆证据」要求最细的：

- `evidence_refs` 必须是场景中的段落 id（如 `p7`），不能是场景 id、章节 id、引用句子或计划步骤名；
- 区分 `fact` / `knowledge` / `belief` / `reader disclosure`；
- 记录 `proper_names` 与 `name_variants`，变体阻塞下一句（writer 得到一个带正确拼写的重写机会）；
- 记录 `threads_opened` / `threads_resolved`，兑现承诺要引用 id；
- 记录 `restaged_beats`：如果场景把之前发生过的事当成第一次发生，必须给出 `earlier_ref`，否则该条被忽略；
- 记录 `contradictions`，有重大矛盾或不确定性时**阻塞后续**，不是「空 contradiction 列表就证明没问题」。

它的 handoff 四字段（读者已知 / 实际变化 / 未解问题 / 下一场必须不同）应该成为 LazilyNovel 的 `chapter_handoffs` 表的骨架。

#### 3.4.4 novel-creator-skill：五层记忆里真正有用的是「事件冷却」和「反向刹车」

它的五层记忆（五步门禁 / RAG 两级 / 知识图谱 / 大纲锚点 / 跨 Agent 审核）听起来很全，但真正能改善「逻辑」的是两个小机制：

1. **事件矩阵冷却**：冲突爽点 2 章、人物羁绊 1 章、势力经营 2 章、风土人情 3 章、危机升级 2 章；刚用过的类型在冷却期内不得作为主 Beat；每 5 章至少一次羁绊或风土。这直接防止「主角走到哪都踩人」的重复剧情。
2. **反向刹车**：非终局章节禁止解决主线核心冲突；每章必须新增至少一个未解决的次要问题；章末必须留悬念钩子（疑问/危机/转折）。这不是文笔，是**剧情结构约束**，可以在蓝图阶段做确定性检查。

这两个机制比它的「300 万字一致性保证」可信得多，因为它们是可执行、可检查的规则，不依赖模型自觉。

#### 3.4.5 对 LazilyNovel 的结论

LazilyNovel 的事实层其实比多数开源项目更扎实：

- `ChapterFact` 有 `source_digest`、`source_review_complete`、`review_mode`（full/light）、`semantic_reviews`、大量 `evidence_line` 字段；
- `analyzer_entity_overrides` 支持人工修正；
- `memory_inject.py` 做关键词匹配注入。

缺的是**面向写作的「交接单」**和**记忆状态/失效**：

- 没有「读者已知 vs 角色已知 vs 实际发生」的三分；
- 没有「未解问题」「下一场必须不同」的显式字段；
- 没有把「作者否决的设定」作为不可用记忆单独隔离；
- `memory_inject` 的关键词匹配容易注入无关事实，不如按章节 handoff 精确。

建议不要另建知识图谱，先把 `ChapterFact` 投影成一张 `chapter_handoffs` 表，四字段 + `source_fact_ids`；每章保存后生成，下一章写作前强制读取。

---

### 3.5 多智能体分工：角色数量不是能力，可见性边界才是

#### 3.5.1 三种典型分工

| 项目 | 角色 | 关键设计 |
|---|---|---|
| easy-writing | planner / writer / critic / indexer | 每个角色独立模型实例与场景码、独立采样参数、独立账本；writer 最小输入；critic 不评分只查证据；indexer 用便宜模型做抽取 |
| Novel OS | Architect / Scribe / Editor / Guardian / Curator | 每个 agent 有 `OUTPUT CONTRACT`，输出 `[SCRIBE_STATE_UPDATE]` 等机器可解析块，由 state parser 合并进 `story_state.json` |
| NovelGenerator | writer / editor | 两个角色：writer 写正文；editor 负责规划、审稿、抽取记忆、终审。README 原话：没有独立 editor 时让 writer 自评，是「the weakest configuration this engine allows」 |
| Claude-Book | planner / writer / style-linter / character-reviewer / continuity-reviewer / state-updater | `bible/` 只读；`state/chapter-NN/` 每章版本化；`timeline/history.md` 只追加；最多 3 轮 |
| novel-creator-skill | 策划主编 → 写作特工 → 反AI编辑 + 连载核实官（并行）→ 总编辑 | 职责严格分离；单章最多 3 轮；连续 3 章「有条件通过」强制人工介入 |

#### 3.5.2 真正的可复用点：四个「可见性」边界

1. **planner 看全量，writer 看最小**：planner 需要 blueprint、作者意图、全部事实、风格写法卡；writer 只需要本章场景任务 + 硬事实 + 原文范例 + 前文。easy-writing 的 `writer_text` 规则集刻意不含方法技能、画像数字、文风技能正文。
2. **critic 只看证据，不看审美**：critic 的输入必须包含正文、前文事实、scenePlan；不能给它「文风评分卡」或「爽点词表」，否则它会开始提审美意见。easy-writing 把 15 项文风指纹降级为「只在界面显示」，就是这个原因。
3. **indexer 只抽取，不创作**：索引角色用便宜模型，输入正文 + 上一状态，输出 facts / handoff；它不能改正文，也不能生成情节。
4. **author decision 不进自动修订**：任何「改作者已定事实/主线」的意见必须走 `author_decision`，不能由 critic 自动改。easy-writing 的 `repairMode` 三分法就是这把闸。

#### 3.5.3 对 LazilyNovel 的结论

LazilyNovel 目前是「对话 Agent + 写作工具」形态，`chapter_writer` 内部已经拆了 beats 生成、正文生成、质量门，但还没有角色化的模型路由。最低成本的改造不是引入 LangGraph，而是：

- 在 `task_models` 里增加 `writer` / `critic` / `indexer` 三个任务槽，允许不同模型；
- writer 用最强模型，critic/indexer 用便宜快模型；
- 在 `chapter_writer.py` 里把 `build_quality_rubric` 与 `check_chapter_consistency` 统一到 critic 角色；
- 在 `analysis_engine` 抽取任务上标 indexer 角色。

这比「35 个 agent」便宜得多，也能直接复用现有的 `TASK_*` 任务模型机制。


---

## 4. 对 LazilyNovel 的 5 条最高 ROI 改造建议（按能直接落地排序）

> 先立基线：在动任何一条之前，用 `backend/scripts/evaluate_generation_stability.py --live --output <evidence-dir>` 跑 20 章固定输入的基线，记录字数、调用次数、token、质量报告、人工抽检。没有这个基线，下面所有改造都无法证明有效。

| 顺序 | 改造 | 解决 | 工作量 | ROI |
|---|---|---|---|---|
| 1 | 写作上下文双视图 | 文笔：规则噪音、机械套用 | 3–4 天 | ★★★★★ |
| 2 | 写前计划闸门 | 逻辑：第一稿就写歪 | 3–4 天 | ★★★★★ |
| 3 | 章节交接单 + 确定性连续性引擎 | 逻辑/跨章：越写越飘 | 5–7 天 | ★★★★☆ |
| 4 | 文风范例库（原文 few-shot 检索） | 文笔：作者腔、同质化 | 5–7 天 | ★★★★☆ |
| 5 | 证据制审稿单 + revisionAssessment | 修订：改多了没味、改不干净 | 7–10 天 | ★★★★☆ |

### R1. 写作上下文双视图：writer 只拿「事实 + 范例 + 前文 + 场景任务」

**依据**：easy-writing `SCENE_WRITER_RULES` / `_scene_prompt`；inkos protected/compressible；bookflow 的「第一句铁律」只应作为 writer 的少量硬约束之一。

**现状**：`chapter_writer.py:41` 的 `_WRITER_SYSTEM` 同时包含硬约束、结构与节奏、对话、打脸、逻辑核算、`NARRATIVE_RULES`、`STYLE_RULES`；`_context.py:333-374` 把 bible/craft/graph/item 锚点按权重混成一个 `anchors` 字符串。写作模型同时被「事实」「方法」「风格」「评分」四类信息轰炸。

**改动**：

1. 在 `conversation_tools/writing/_context.py` 增加 `build_writer_context()`，与 planner 的 `_load_chapter_context()` 分开：
   - **PROTECTED（不可压缩）**：蓝图本章 `story`、作者选中文风、硬事实（规范名、关系、物品状态、时间线）、上一章末尾 3,000 字；超预算抛 `ContextBudgetExceeded`，不静默截断。
   - **COMPRESSIBLE（可裁剪）**：图谱检索块、旧章摘要、世界百科；裁剪后写 `omitted` 日志（来源 id + 原长度 + 实际长度）。
2. 在 `chapter_writer.py` 建 `_WRITER_SYSTEM_MIN`：
   - 保留：只写本次正文、字数、规范名、时间/物品一致性、角色出场纪律、纯文本格式；
   - 移除：`NARRATIVE_RULES`、`STYLE_RULES` 的完整规则文本、风格模板的形容词清单；
   - 保留 2–3 条不可协商的「第一句/场景落地」硬规则即可。
3. 加 A/B 开关 `writer_context_profile = "full" | "minimal"`，默认先 `minimal` 跑 10 章对照；事实一致性由 `check_chapter` 兜底，确保移除风格规则不会引入事实错误。

**验收**：同 10 章 A/B；指标：平均句长、对话占比、AI 模板命中率、五维 style 分、3 位读者盲评偏好；硬指标：事实矛盾数不得增加。

### R2. 写前计划闸门：把逻辑问题挡在写正文之前

**依据**：NovelGenerator `checkChapterPlan` / `buildSceneContext`（`pov-absent`、`empty-task`、`location-mismatch`、`missing-fact`、`static-outcome`、`repeated-staging`、`restaging-suspect` 等）；Novel OS `stalled_middle`；novel-creator 的事件冷却。

**现状**：LazilyNovel 的 `write_chapter` 先生成「节拍卡」，随后直接写正文；质量门在正文之后。章内逻辑不成立时，代价是一整章生成 + 一次修订。

**改动**：

1. 新建 `backend/app/services/chapter_plan_gate.py`，输入 `beats` JSON + 蓝图本章 + 当前事实，做零 LLM 检查：
   - 每个场景必须有 POV、地点、参与者的 `intention/reason_now`、`required_outcome`；
   - `outcome_kind` 必须属于 `position / possession / knowledge / commitment / relation / exposure / loss`；
   - 同一章内不得出现「参与者 + 地点 + outcome_kind」完全相同的重复场景；
   - 本章必须有至少一个「代价/损失/承诺」；非终局章不得解决主线核心冲突（novel-creator 的反向刹车）；
   - 到期未回收的伏笔、超过 3 章未推进的线索必须进入 `must_touch` 或 `must_resolve`；
   - 章末必须给出具体事件钩子，不能是「他不知道的是……」式空悬念。
2. `write_chapter` 在生成正文前调用；失败时把 issues 作为「本章要求」回传给节拍卡生成一次（最多 1 次 replan）；仍失败则降级为警告写入 writer prompt，不阻塞写作（避免死锁）。
3. 记录 `plan_gate_report` 到 chapter 的 `AnalysisResult`，供作者查看。

**验收**：对现有 `manuscripts` 的 20 个章纲跑一遍，统计「可发现问题数 / 误报数」；对比改造前后「首稿质量门通过率」「整章重写率」「每章 token」。

### R3. 章节交接单 + 确定性连续性引擎

**依据**：NovelGenerator `P03_SCENE_REBASE` / `P05_STATE_UPDATE` 的 handoff 四字段与证据引用；Novel OS `continuity_engine.py` 的 15 项检查与 stable `Finding.key`；LazilyNovel 已有的 `ChapterFact` 证据层。

**现状**：`analyzer_chapter_facts` 已经有丰富事实与证据，但写作侧只通过 `memory_inject` 的关键词匹配注入；`check_chapter` 在正文之后做一致性检查；没有「下一章开写前的交接单」。

**改动**：

1. 新表 `chapter_handoffs`：
   ```text
   story_id, chapter_id, known_to_reader(json), confirmed_changes(json),
   open_questions(json), next_scene_must_differ(text),
   source_fact_ids(json), version, created_at
   ```
   每章保存后由 indexer 角色生成；每条 `confirmed_changes` 必须引用 `ChapterFact` 的 fact id 或 `evidence_line`。
2. `_context.py` 在 `anchors` 之前注入 `【上一章交接单】`；`chapter_writer` 的 writer prompt 明确「读者已知的事不复述；下一场必须与上一场 outcome 不同」。
3. 新建 `backend/app/services/continuity_engine.py`（0 LLM），从 `analyzer_chapter_facts` + `Foreshadowing` 计算：
   - 活跃线索 >3 章未推进；
   - 伏笔超过计划回收章；
   - 主要角色 >5 章未出现；
   - 已死亡角色仍有状态/同场；
   - 关系矛盾（敌对 + 亲密、死亡 + 同场）；
   - 连续 3 章无状态变化（`movement==0`，复用 Novel OS 的 `stalled_middle` 定义）。
4. 增加 `continuity_dismissals` 表：`finding_key, reason, created_by`；`Finding.key` 像 Novel OS 一样只依赖 `category + entity_id`，不依赖 message/章节，保证作者确认「这是有意为之」后不会反复报。
5. UI 挂到现有「作品记忆 / 一致性」面板；每条 finding 给「原文两处引用 + 可能解释 + 影响范围」。

**验收**：重放 10 本已有书，统计 finding 数、作者 dismiss 率、真实缺陷确认率；对比下一批 10 章的跨章矛盾数量（人工标注）。误报率高于 40% 就先收紧阈值，不要加更多规则。

### R4. 文风范例库：写作模型只吃原文范例，不吃形容词与统计数字

**依据**：style-retrieval 实验（检索范例平均排名 1.74，few-shot 1.94，作者名 2.65）；easy-writing 蒸馏三段式；bookflow 的「禁用→替代」表。

**现状**：`style_service.extract_style_constraint()` 输出 7 个形容词字段 + `taboos`；`format_style_for_prompt()` 拼成「文风约束 — 请严格遵循」；`STYLE_PRESETS` 18 条全是规则清单；`style_fingerprint.py` 只有统计特征。没有可模仿的原文。

**改动**：

1. 新表 `style_examples`：
   ```text
   id, story_id, scene_type, text(300-600字), source_chapter_id,
   source_paragraph_range, craft_note(一句可核对的话),
   verified(bool), version
   ```
   `scene_type` 用 easy-writing 的六类：开章 / 对白 / 打斗 / 心理 / 过渡 / 收尾。
2. 建离线管线（可在 `backend/scripts/` 下）：
   - 作者样章 ≥10,000 字；
   - 按场景切段，LLM 选 1–3 段「换个作者就不会这么写」的连续段落（300–600 字）；
   - 生成一句 `craft_note`（必须能在原文中看见，不写形容词、不写数字）；
   - 用原文核对（quote 必须是原文连续子串），不通过则丢弃；
   - 存库，作者可审核/删除。
3. 写作时按本章 `scene_type` 取 2 条范例，插入 writer prompt：
   ```text
   【原文范例·对白】只看它们怎么写；人物和事件不是本书的，不复述、不抄句子。
   ——范例 1 —— ...
   ——范例 2 —— ...
   ```
4. `style_fingerprint` 只保留在 `check_appeal` 的漂移检查里；禁止把「平均句长 X 字」写进 writer prompt。
5. 把 bookflow 的 8–10 对「禁用→替代」加入 `deai_rules.py` 的生成层示例（不是检查层），让模型有正例可学。

**验收**：同 10 章 A/B；指标：盲评「像人写的」偏好、`style_fingerprint` 漂移、AI 模板命中率、对话占比；同时检查事实错误不增加。

### R5. 证据制审稿单 + revisionAssessment

**依据**：easy-writing `critic.py` / `prose_delivery.py`；inkos 净提升 + bestSnapshot；Novel OS stable finding。

**现状**：`check_appeal` 返回 200 字报告 + 1–10 分；`build_quality_rubric` 返回五维分数；`_run_quality_gate` 用机械失败触发一次 patch，但不验证「原问题是否真的解决」。作者只知道「有问题」，不知道「哪一句、依据是什么、能不能自动改」。

**改动**：

1. 在 `chapter_quality.py` 旁边新增 `critic_review.py`，定义 `CriticReview`：
   ```json
   {
     "summary": "一两句话",
     "issues": [{
       "id": "C1",
       "category": "continuity|setting|missing_event|readability",
       "quotes": ["本章正文中连续存在的原文片段"],
       "paragraphs": [3],
       "message": "矛盾在哪、依据是什么",
       "fix": "一句可执行的改法",
       "repairMode": "prose_only|draft_edit|author_decision"
     }]
   }
   ```
2. 宿主校验：`quotes` 必须是 `chapter_text` 的连续子串（可用 `in` 直接判断）；不通过就降级为 `suspect`，不进入自动修订；`paragraphs` 必须有效。
3. `repairMode` 路由：
   - `prose_only`：走 `patch_chapter_body`，只改目标段；
   - `draft_edit`：走 patch，但 protected facts/规范名/主线不可变；
   - `author_decision`：只展示给作者，不自动改。
4. 修订后要求 `revisionAssessment`：
   ```json
   {
     "progress": true,
     "factsPreserved": true,
     "withinScope": true,
     "resolvedIssueIds": ["C1"],
     "reason": "原文已核对..."
   }
   ```
   任何一项 false → `rollback` 到修订前，保留原稿；只有全部 true 才接受。
5. 复用 `chapter_quality_controller.QualityPolicy` 的 `min_patch_preservation` 和 `max_style_drift`，把「改多了没原来的味」变成硬拒绝。
6. 五维 rubric 降级为「编辑参考」，不再作为是否修订的唯一依据；真正触发修订的是 critic issues + 机械失败。

**验收**：准备 20 个已知缺陷章（连续性 8、设定 4、遗漏 4、阅读障碍 4）；统计 precision/recall、修订后回归率、作者接受率、平均编辑距离。目标：precision ≥ 70%，回归率 < 5%，且「修订后反而变差」为 0。

---

## 5. 明确不要抄的机制

| 不要抄 | 谁在用 | 为什么 | 替代 |
|---|---|---|---|
| **复杂工作流 / 技能数量** | NovelForge 的代码式工作流 + Workflow Agent；inkos 35+ agents；easy-writing 90 tools；蛙蛙 701 技能；白梦六段流水线 | 这些是产品表面和需求清单，不是质量证明；工作流越多，状态越多、维护成本越高，作者越难理解「现在发生了什么」 | 3–4 个角色 + 5–8 个真正会被调用的技能；每个技能必须有明确输入/输出契约 |
| **纯提示词模板 / 写作 commandments** | Novel OS 的 Scribe prompt（deep POV、sensory immersion、dialogue excellence 等大段形容词）；chinese-novelist 的 guide；bookflow 的写作规则 | 形容词堆不能被执行，也不能被检查；模型会把每条规则机械套到每段，造成「平均的好」 | 写作模型只看原文范例 + 少量硬事实；把可检查项下沉到 deterministic checker |
| **AI 检测承诺 / 降 AI 率保证** | Casting-Workflow 的「指纹互消」；humanizer 被误用为「过检测」 | humanizer 自己写明「detectors still flag most of its output」；LazilyNovel 实测表层风格只把 95.5% 降到 93.9%，真正暴露 AI 的是叙事架构；没有可靠证据能承诺检测通过 | 以「读者愿意读下去 / 编辑愿意收稿」为目标；评测用盲评 + 成对比较，不用检测器分数 |
| **无证据的「百万字一致性保证」** | leenbj novel-creator-skill 的「300 万字」；inkos README 的「审计员会捕捉到」；多数产品宣传 | 没有公开的对照实验、指标或失败案例；把声明当能力会误导产品决策 | 先建 20 章回归集 + ConStory 19 子类用例；用「跨章矛盾数 / 作者返修分钟数」说话 |
| **一次生成整章 / 整本、全自动禁止打断** | chinese-novelist-skill 的「疯狂创作」第三阶段；部分一键生书产品 | 与作者在环、质量门、可回滚天然冲突；长篇越自动越容易在 50 章后崩，且作者无法定位 | 章/场级循环 + 检查点 + 人工确认；批量执行必须可暂停、可恢复、可回滚 |
| **多稿让模型排名** | 部分写作工具（多选一）；easy-writing 早期曾做「三选一 + 读者两轮排序」 | 成本翻倍，收益未被证明；easy-writing 2026-10-18 明确删掉该机制；多稿还会让模型倾向「平均的好」 | 一场一稿 + 定向补丁；只有作者明确要求时才生成备选 |
| **37 维审计 / 15 项文风指纹全部进提示词** | inkos 的 37 维 continuity；easy-writing 早期 15 项风格关卡（后降级为界面显示） | 维度重叠、提示词膨胀、模型注意力被稀释；很多维度无法自动验证 | 只保留「有原文证据、能自动验证、能给出修复动作」的检查；其余交作者 |
| **11 个状态文件 / 五层记忆全套照搬** | inkos 11 文件；leenbj 五层；Morpheus L1-L4 | 文件多不等于记忆好；没有消费者（checker/planner）的状态层只是负担 | 先做 3 张表：`chapter_handoffs`、`style_examples`、`continuity_findings`；每张表必须有明确消费者 |
| **把统计指纹数字写进 writer prompt** | inkos `buildStyleFingerprint()` 会把平均句长/段长/TTR 拼进写作提示 | 模型会机械凑数字，导致句子节奏更假；统计量适合检查，不适合生成 | fingerprint 只做 checker；writer 看 2 段原文范例 |
| **仿写 / 熔铸 / 指纹互消** | Casting-Workflow 用 5 篇源文指纹互消 | 目标是规避检测，不是提升质量；容易滑向洗稿和版权风险 | 只借「按体裁配词典」的确定性检查思路；不借目标与手法 |

---

## 6. 可立即抄的 10 个小机制（cheap wins）

1. **第一句铁律**（bookflow）：每段第一句必须是动作 / 对话 / 冲突三选一，给正反例。可直接加进 writer prompt 的硬约束。
2. **禁用 → 替代速查表**（bookflow）：8–10 对「她不禁感到害怕 → 她往后退了半步」，补进 `deai_rules.py` 生成层。
3. **AI 默认人名黑名单**（bookflow）：林晚、苏念、顾言、陆衍、沈清、叶澜、裴珩、傅宴、顾北辰、沈听白；一条正则即可进 `chapter_quality.py`。
4. **场景要点只写事**（easy-writing）：writer 的场景提示只写「谁在哪、要发生什么、以什么收」，不写「短句、少比喻、快节奏」。
5. **一场一稿**（easy-writing）：不做多稿排名；把省下的预算用于一次定向补丁。
6. **quotes 必须逐字**（easy-writing）：审稿意见必须有正文连续引文，宿主用 `in` 校验；查不到就降级 `suspect`。
7. **repairMode 三分法**（easy-writing）：`prose_only` / `draft_edit` / `author_decision`；作者决定不进自动修订。
8. **Finding.key 稳定 + 作者豁免**（Novel OS）：dismiss 键只依赖 `category + entity_id`，不依赖措辞和章节，避免同一条误报反复出现。
9. **交接单四字段**（NovelGenerator）：读者已知 / 实际变化 / 未解问题 / 下一场必须不同；每章保存后生成。
10. **设计 profile 用 rank → band**（NovelGenerator）：不让模型编「对话占比 0.35」这种它没有的数字，而是回答 low/medium/high，由代码查表换算；改表即可重校准。

---

## 7. 附录：证据与链接

### 7.1 本地代码索引（A 级证据）

| 机制 | 文件 |
|---|---|
| inkos 审阅循环常量/回退 | `reference-projects/inkos/packages/core/src/pipeline/chapter-review-cycle.ts:33-35,273,292-315` |
| inkos protected 源 | `reference-projects/inkos/packages/core/src/utils/context-assembly.ts:126-142` |
| inkos 上下文分层 | `reference-projects/inkos/packages/core/src/utils/context-assembly.ts:52-90` |
| inkos 文风指纹 | `reference-projects/inkos/packages/core/src/agents/writer.ts:1178-1200`；`.../style-analyzer.ts` |
| easy-writing writer 最小输入 | `reference-projects/easy-writing/agent-runtime/worker.py:74-77,1174-1212` |
| easy-writing critic 契约 | `reference-projects/easy-writing/agent-runtime/critic.py:13-25` |
| easy-writing 记忆结构 | `reference-projects/easy-writing/agent-runtime/memory.py` |
| easy-writing 蒸馏三段式 | `reference-projects/easy-writing/agent-runtime/distillation.py:17-34` |
| easy-writing 五层上下文/裁剪 | `reference-projects/easy-writing/src-tauri/src/agent_context.rs:152-483,14-17`；`docs/易创Agent_架构与提示词系统深度参考.md` 第 9 节 |
| bookflow 反 AI 规则 | `reference-projects/bookflow/api/crates/app/src/ai_prompts/anti_ai_rules.md` |
| bookflow 写章规则 | `reference-projects/bookflow/api/crates/app/src/ai_prompts/chapter_write.system.md` |
| LazilyNovel 写作系统提示 | `LazilyNovel/backend/app/services/chapter_writer.py:41-120` |
| LazilyNovel 五维评分 | `LazilyNovel/backend/app/services/chapter_quality.py:14-55` |
| LazilyNovel 质量控制器 | `LazilyNovel/backend/app/services/chapter_quality_controller.py:40-70,200-300` |
| LazilyNovel 文风提取 | `LazilyNovel/backend/app/services/style_service.py:31-78` |
| LazilyNovel 事实结构 | `LazilyNovel/backend/analysis_engine/src/models/chapter_fact.py:228-270` |

### 7.2 NovelGenerator / Novel OS 的外部文件链接

- NovelGenerator 架构说明：https://github.com/KazKozDev/NovelGenerator/blob/main/ARCHITECTURE.md
- NovelGenerator 场景交接：https://github.com/KazKozDev/NovelGenerator/blob/main/prompts/P03_SCENE_REBASE.md
- NovelGenerator 状态更新：https://github.com/KazKozDev/NovelGenerator/blob/main/prompts/P05_STATE_UPDATE.md
- NovelGenerator 场景写作：https://github.com/KazKozDev/NovelGenerator/blob/main/prompts/P04_SCENE_WRITE.md
- Novel OS 连续性引擎：https://github.com/mrigankad/Novel-OS/blob/dev/core/continuity_engine.py
- Novel OS 中段塌陷检测：https://github.com/mrigankad/Novel-OS/blob/dev/core/stall_detector.py
- Novel OS Scribe prompt（作为「纯提示词反例」）：https://github.com/mrigankad/Novel-OS/blob/dev/agents/scribe/prompt.md

### 7.3 评测资源

- ConStory-Bench：https://github.com/Picrew/ConStory-Bench （ACL 2026，5 类 19 子类，2,000 prompts）
- EQ-bench longform-writing-bench：https://github.com/EQ-bench/longform-writing-bench （13 步、8 章、分章 rubric、bootstrap）
- WritingBench：https://github.com/X-PLUG/WritingBench （1,000 queries、5 条实例特定标准）
- LitBench：https://github.com/drfein/LitBench （43,827 训练对 / 2,480 测试对；最强 OTS judge 73%，专用 reward 78%）
- style-retrieval：https://github.com/anderzzz/style-retrieval （检索范例 vs few-shot vs 作者名 vs 泛化）
- humanizer：https://github.com/blader/humanizer （26 个 AI 写作 pattern；自己声明不保证过检测）

### 7.4 项目星数/建仓日期（2026-11-08）

| 项目 | ★ | 建仓 |
|---|---:|---|
| inkos | 11,049 | 2026-03-12 |
| easy-writing | 847 | 2026-08-31 |
| bookflow | 10 | 2026-05-31 |
| chinese-novelist-skill | 4,682 | 2026-01-25 |
| Pagekin / AI-Novel-Writer | 2,441 | 2026-06-20 |
| NovelForge | 1,275 | 2025-08-09 |
| novel-creator-skill | 708 | 2026-02-13 |
| NarraLume | 129 | 2026-08-20 |
| NovelGenerator | 155 | 2024-11-02 |
| Novel OS | 55 | 2026-03-02 |
| Morpheus | 39 | 2026-02-18 |
| Claude-Book | 131 | 2025-12-29 |

---

## 8. 一句话给作者

**别再加第 13 个 Agent 了。** 把「写前计划闸门」「章节交接单」「文风范例库」「证据制审稿」这四件事做完，LazilyNovel 的逻辑和文笔会比任何开源参考项目都更接近「能交给读者」的状态；剩下的，是拿 20 章真实书稿去证明它。

