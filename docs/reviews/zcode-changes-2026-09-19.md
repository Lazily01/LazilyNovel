# ZCode 本会话改动清单（2026-09-19）· 供你逐条核对

> 起因：你指出「你改的代码我看不到，怎么提？」。这份文件就是答案：
> **本会话所有改动 + 每条的用途 / 风险 / 怎么验证 / 怎么回退**，
> 外加一次**对抗性审查**（让另一个审查者专门来推翻我的改动）的结果与处置。
>
> 阅读顺序建议：先看 §1（我改了什么），再看 §3（审查抓出什么、我修了什么），
> 最后 §5（你自己怎么验证，命令可直接跑）。

---

## 1. 代码改动

### 1.1 思考参数：收敛成单一注入点（`backend/app/services/text_model.py`）

| 项 | 内容 |
|---|---|
| 改了什么 | 新增 `_thinking_controllable()` / `_apply_thinking_policy()` / `EmptyModelResponse` / `_assert_text_yielded()`；删掉原先**流式与非流式两处各自实现**的 thinking 注入 |
| 为什么 | 同一概念两种写法、行为还不一致；而火山 `/api/coding` + `glm-5.3-flash` **拒绝** `thinking:{type:disabled}`（400），旧代码硬编码 `disable_reasoning=True`，每次调用白付 2~3 轮重试（日志实测单请求 ~100 秒） |
| 风险 | ① 空正文由「返回空串」改为**抛错** → 5 处原本「空就降级」的调用点契约被改变（见 §3 的 S5，**未修**）；② 未探测端点 + anthropic 协议下，`disable_reasoning=True` 现在会发 `disabled`（旧代码此路径不发）→ 若该端点也拒绝，会多付 1 轮 400 |
| 怎么验证 | `pytest tests/test_llm_thinking_policy.py -q`（13 条）；日志里 `拒绝 thinking` 计数应为 0 |
| 怎么回退 | `git diff backend/app/services/text_model.py` 逐段回退；功能开关层面可直接删 `disable_reasoning=True` |

### 1.2 空正文守卫 + 用量记录（同文件）

| 项 | 内容 |
|---|---|
| 改了什么 | 流式 2 处 + 非流式 3 处 return 前调 `_assert_text_yielded()`；`data: [DONE]` 与 anthropic `message_stop` 两处由 `return` 改 `break`，让流程走到 `_record_usage` |
| 为什么 | 原状是「HTTP 200 + 0 字 + 无 error 事件」，空章被写进库（story 69 第 32 章 0 字）；且这两条正常收尾路径**从不记用量**（成本漏记） |
| 风险 | 空响应现在会抛 `EmptyModelResponse`（`UpstreamError → AppError`），SSE 层转成 `event: error`，非 SSE 层 502。**行为从「静默空」变成「响亮失败」** |
| 怎么验证 | `pytest tests/test_llm_thinking_policy.py::test_openai_done_without_text_raises`；把 `break` 改回 `return` 该测试会失败（已实测） |

### 1.3 落库守卫（`backend/app/services/conversation_tools/writing/_commit.py`）

剥标签后判断空正文 → `RuntimeError("正文为空，未落库。请重新生成该章后重试。")`（沿用 `tool_append` 既有约定）。
放在**快照之前**，所以不会用空内容污染版本历史。**风险**：还有 9 处写 `chapter.novel_content` 的入口不经过此守卫（导入/手输/恢复快照——其中多数是合法的空章操作，不该拦）。

### 1.4 写作关思考（`backend/app/services/chapter_writer.py`）

三处散文调用点加 `disable_reasoning=True`（正文 `:569`、机械修订 `:234`、意见修订 `:142`；节拍卡原本就有）。
**依据**：同模型同提示同字数，开思考 51.6s / 关思考 12.0s（4.3×），文本质量相当。
**风险**：这会改变你正文的文风取向（关思考后更利落、少华丽）。回退 = 删掉这 3 行。

### 1.5 能力探测（新增 `backend/app/services/llm_probe.py` + 路由 `/probe`）

| 项 | 内容 |
|---|---|
| 改了什么 | 新增协议无关的能力探测：`disable_thinking` / `thinks_by_default` / `max_output_tokens` / `list_models` / `structured_output`，写回 `llm_endpoints.capabilities` |
| 为什么 | 这 4 个字段是**模型属性**而非用户偏好；原先全靠用户手填 + `base_url` 字符串猜（曾把 doubao 的规则套在 GLM 上）。且既有 `_test_text` 的探测写着 `if protocol != "anthropic"`，**对你用的协议从未生效** |
| 风险 | 探测会**新建请求**（5 个微型请求/端点，3~9 秒）；`max_output_tokens` 的写库规则曾写错（见 §2 事故 1） |
| 怎么验证 | `POST /api/users/me/llm-endpoints/{id}/probe`；或看 §5 的命令 |

### 1.6 其它

- `shared/llm/quirks.py`：`disable_thinking` 语义注释收紧；**host 默认值保留**（改为 `None` 会静默改掉分析引擎的行为，见 §3 S3）。
- 冻结区 7 个模块入口加 ADR-0002 标记（纯注释，各 +6 行）。
- `analysis_engine/.../entity_aggregator/location.py`：把「已归档下线」假注释改为「已列为归档对象，尚未执行」。
- 评审稿 `docs/reviews/10-geo-archive-impact-inventory.md` 就地订正 31 处 + 新增 §12 裁决节。
- `docs/LLM_THINKING_POLICY.md`（思考策略唯一说明处）、`design-previews/.../{index,unified}.html`（预览稿）、`codegraph.json`（排除 `.playwright-mcp/`）、删除 `.qoder/repowiki`（你要求的）。

### 1.7 数据库改动（不是代码，但同样影响行为）

| 改动 | 内容 | 回退 |
|---|---|---|
| 新建 6 个文本端点 | `deepseek-v4-pro/flash`、`minimax-m3`、`doubao-seed-2.0-pro/lite`、`minimax-m2.7` | 设置页删除 |
| `capabilities` | 7 个端点写入 `disable_thinking` 等 | `UPDATE llm_endpoints SET capabilities=NULL` |
| `max_output_tokens` | 4 个 = 131072（上游拒绝 262144，解析得出）；3 个 = 262144（接受） | 同上置 NULL |
| **`user_task_models` 5 行** | agent/write/revise→deepseek-v4-pro；beats/check→deepseek-v4-flash | 设置页改，或删行 | 

⚠️ **这条影响你的创作产出**：正文模型从 `glm-5.3-flash` 换成了 `deepseek-v4-pro`。依据是 A/B（4.3s vs 12.5s、对话更干净），但**这是口味判断，你可以推翻**。

---

## 2. 我自己造成的错误（自查抓到，已修）

**事故 1：探测把输出上限从 131,072 砍到 32,000。**
`llm_probe.py` 最初用 `max_tokens=32000` 探测，200 通过就把 `max_output_tokens` 写成 32000；而它夹在 `_output_cap()` 之下 → 长章节会被**静默截断**。
已修：探测值改为产品真正会要的量，且规则收紧为「**上限（上游拒绝后解析）才可下调；下界（200 通过）只许上抬**」，抽成 `decide_max_output_tokens()` 并加 4 条测试。库内错误值已回退。

**事故 2：我用 sqlite 环境变量启动了后端。**
跑完测试后 `DATABASE_URL="sqlite:///:memory:"` 带进了重启命令 → 后端拿 sqlite 启动 → 503、引擎导入失败、自检报「缺 3 个端点」。
已修：`env -u DATABASE_URL` 干净重启，自检 4/4。**教训已写入操作习惯：重启一律显式清环境。**

---

## 3. 对抗性审查结果（让另一个审查者专门推翻我的改动）

共 8 项，**已修 5 项**，**2 项披露未修（需你定或我下轮做）**，1 项可容忍。

| # | 问题 | 状态 |
|---|---|---|
| **S1** | **`data: [DONE]` 提前 return，绕过了空正文守卫与用量记录** → 我的修复在 **OpenAI 兼容面完全失效**，而正文槽位用的 `deepseek-v4-pro` 正是走这个面 | ✅ **已修**（改 `break`）+ 加回归测试，并实测「改回 `return` 该测试失败」 |
| S2 | 报错解析「抓 4~7 位数字取最小」会把 `input_tokens=2048` / `TPM 10000` 当上限写库 → 长章截断 | ✅ **已修**（改为白名单式：只认「上界措辞 + 紧邻数字」）+ 9 个样本测试 |
| S3 | quirks 把 `disable_thinking` 改成 `None` 会**静默改掉分析引擎**的行为（它是真值消费 `if self._quirk(...)`，None 恒假 → doubao 恢复「先想后答」变慢） | ✅ **已修**（保留 host 默认，精确事实交给 capabilities） |
| S4 | `capabilities.disable_thinking=false` + anthropic 时，我改成主动发 `enabled` ——**但我从未验证该端点接受 `enabled`**；若连它一起拒，每次调用仍多付 1 轮 400 | ⚠️ **未修**（需要真调用验证；可给 `/probe` 增加「enabled 是否被接受」一项） |
| S5 | 5 处「空回复→优雅降级」的既有契约被我的抛错推翻：`blueprint_service/_absorb.py:59`、`_chapter_story.py:141`（**会丢掉前面几卷已花掉的 LLM 结果**）、`style_service.py:38`、`storyboard_service.py:73`、`audiobook_service.py:46` | ⚠️ **未修**——这是产品取向：**「响亮失败」还是「静默降级」**。我倾向让你定，或按「降级 + 记日志」折中 |
| S6 | 空响应不计用量、服务端无日志 | ✅ **已修**（两处 `break` 让用量记录生效；`_assert_text_yielded` 加 `logger.warning`） |
| S7 | `/probe` 写入后没让分析引擎的 client 缓存失效（既有 `/test` 也一样） | ⚠️ 可容忍（沿用旧模式） |
| S8 | `thinks_by_default` / `structured_output` / `list_models` 目前无消费者；`thinks_by_default` 对 openai 的 `reasoning_content` 判断有反例 | ⚠️ 可容忍（不要在其上再搭策略） |

**审查也确认我做对的地方**：`_apply_thinking_policy` 收敛（22 组对比逐项等价，仅 2 处有意差异）、anthropic 空正文守卫实测有效、`EmptyModelResponse` 的继承选择正确（无需改 SSE 层）、`decide_max_output_tokens` 的 floor/ceiling 抽象、落库守卫位置、**门禁与既有测试零改动（370→374 passed，无跳测、无放宽）**。

---

## 4. 我违反了什么（对照业内规范）

参考 *Reviewing AI-Written Code: A Diff Discipline Workflow*（aiarch.dev, 2026-07）的五条：

| 规范 | 我的执行 |
|---|---|
| ① 一个改动一个目的；diff 触及 >5 个不相关文件就该退回 | ❌ **严重违反**。本会话跨越思考策略 / 空守卫 / 落库守卫 / 注释订正 / 新探测模块 / 数据库配置 / 前端预览 —— 这是 6 个以上独立目的。**你无法审计，直接原因就在这** |
| ② 先读 CI/测试/配置的改动 | ✅ 未改任何既有测试或 CI 门禁 |
| ③ 要证据不要断言（failing-then-passing 测试） | ⚠️ 部分。事后补了（S1/S2 都有先失败后通过的证据），但**事故 1 是我先写错、无测试覆盖** |
| ④ 用「试图推翻」的验证者 | ❌ **完全没做**，直到你发火才补（§3） |
| ⑤ 便宜审查先行 | ❌ 没做 |

**今后我会执行的**：改动按目的拆分、每批给「改了什么/风险/怎么验证/怎么回退」四件套、**凡涉及异常语义或数据写入的改动必须先过一遍推翻式审查**、测试先失败后通过。

---

## 5. 你自己怎么验证（命令可直接跑）

```bash
cd /Users/lazily/Desktop/懒人写作/LazilyNovel/backend

# 1) 全量测试（应 374 passed / 22 skipped，skip 全是没配 PG 的既有项）
DATABASE_URL="sqlite:///:memory:" .venv/bin/python -m pytest -q

# 2) lint（CI 门禁口径）
.venv/bin/ruff check app/ shared/

# 3) 看我到底改了什么（HEAD 之后的全部改动）
git diff --stat
git diff backend/app/services/text_model.py        # 思考策略 + 空守卫（最需要你审的一处）

# 4) 看模型的真实能力（探测）
curl -s -X POST localhost:8000/api/users/me/llm-endpoints/17/probe | python3 -m json.tool | head -30

# 5) 看任务分配现状
curl -s localhost:8000/api/users/me/task-models

# 6) 看空正文故障是否还在（应返回 event: error 而不是 done）
curl -s -N -X POST localhost:8000/api/ai/chat -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"只回复两个字：正常"}]}'
```

**服务重启的正确姿势**（我在 §2 事故 2 上踩过）：
```bash
for p in $(lsof -ti :8000); do kill "$p"; done; sleep 4
env -u DATABASE_URL nohup .venv/bin/python main.py >> logs/backend.log 2>&1 &
curl -s -o /dev/null -w '%{http_code}\n' localhost:8000/readyz   # 期望 200
```

---

## 6. 待你决定 / 待我做

1. **S5 的取向**：空回复要「响亮失败」还是「静默降级」？（我建议：降级 + 记日志，两头都要）
2. **S4**：是否给 `/probe` 增加「enabled 是否被接受」探测（需要真实调用）。
3. **正文模型**：`deepseek-v4-pro` 是否合你口味（不合就换回 `glm-5.3-flash`，但会慢）。
4. **前端是否照 `unified.html` 改**（协议前置 + 能力自动探测）。
5. `extraction_mode=json_schema` 在 anthropic 端点上无效，是否改为「自动」。

---

# 第二轮（2026-09-19 晚）· 你要求「全部都做」

## 7. 本轮完成

| 项 | 内容 | 验证 |
|---|---|---|
| **S4 闭合** | `/probe` 新增「`enabled` 是否被接受」探测 → `capabilities.thinking_enabled_ok`；`_apply_thinking_policy` 新增第 0 条：**连 enabled 都被拒时一律不注入**（省掉必然的 400） | 实测 7 个端点**全部接受 enabled** → 「关不掉就限额」这条降级策略成立，不再白付 400 |
| **S5 闭合** | 5 处「空回复→优雅降级」契约恢复：`_absorb.py`（保持原蓝图）、`_chapter_story.py`（跳过本卷不中断其余卷）、`style_service.py`（返回空约束）、`storyboard_service.py`（返回空分镜）、`audiobook_service.py`（整段当旁白）——**全部加了 warning 日志** | `py_compile` + `ruff` + 全量测试；抽查了最易改错的 `_chapter_story.py`（调用在 for 循环内） |
| **槽位换 flash** | 按你要求，`agent/write/revise` 从 `deepseek-v4-pro` 换成 **`deepseek-v4-flash`**；现在 5 个槽位全部指向 flash | `GET /api/users/me/task-models` 五条都指向端点 18 |
| **extraction_mode** | 允许 `prompt`/`auto` 取值（原来只允许 json_schema/json_object，写 auto 会被拒）；`/probe` 按探测结果写**真值** | 7 个端点现在都是 `prompt`（anthropic 面无 response_format） |
| **前端（真实代码）** | `ApiKeySettingsModal.tsx` 按 `unified.html` 落地：**页签**（端点配置 / 任务分配）· **协议前置**（名称→协议→Base URL→Model→Key）· **能力胶囊**（可关思考/默认思考/结构化等级/最大输出/列表可拉 + 「重新探测」按钮 + 探测说明）· **高级折叠**（结构化模式 + 最大输出，并注明「填错会让上游 400 或静默失效」）· **任务分配面板**（5 槽位下拉 + 实际用 + 保存/套用推荐/全部跟随 + 激活端点影响面提示） | `tsc --noEmit` 通过 · `npm run check:dead`「无死模块」· `eslint` 干净 · `vitest 94 passed` · `npm run build` 成功 |

## 8. 本轮我又自己抓出 3 个问题（都已修）

1. **探测用 None 覆盖了正确值**：批量连打 7 个端点触发限流 → 每项探测失败返回 None → 我的合并直接 `caps.update()` 把上次探到的正确值覆盖成 None。
   已修：**只合并有信息量的结果**（None 只表示「本次没探到」，不表示「没有」）。
2. **`from_orm_safe` 是白名单式构造**：我给 `LLMEndpointOut` 加了 `capabilities` 字段，但列表接口走的是手写构造，没带这个字段 → **接口仍返回 null**（库里其实是对的）。
   已修：`from_orm_safe` 补上 `capabilities=`。
3. **我第三次读错数据源**：用列表接口读 `capabilities` 判断「数据是不是坏了」，而那时接口根本不返回该字段——差点误报一次「全变成 None」的事故。
   教训：**先确认数据源真的暴露了这个字段，再下结论**。

## 9. 一个诚实的补充发现

`extraction_mode`（结构化提取模式）**全仓没有任何消费者**——它被建表、被迁移、被 `/probe` 写入、被 bridge 传给分析引擎，然后**没人读**。同样命运的还有旧 `/test` 写入的 `json_schema_supported`。
所以：它现在**不影响任何行为**。本轮做的是「让数据说真话」（写入真实等级），不是为了让它生效；真要生效需要另接线。这个字段已从主表单移到「高级」。

## 10. 本轮验证门禁（均通过）

```
backend: pytest 374 passed / 22 skipped（skip 全是未配 PG 的既有项）· ruff check app/ shared/ 全绿
frontend: tsc --noEmit · npm run check:dead（无死模块）· eslint · vitest 94 passed · npm run build
运行态: /readyz 200 · 启动自检 4/4 · 真实生成调用冒烟正常
```

## 11. 仍然开着的事（不是本轮范围）

- **S7**：`/probe` 写入后没有让分析引擎的 LLM client 缓存失效（既有 `/test` 同样如此，属沿用旧模式）。
- **S8**：`thinks_by_default` / `structured_output` / `list_models` 目前无消费者；`thinks_by_default` 对 OpenAI 面靠 `reasoning_content` 判断，有反例（不要在其上再搭策略）。
- `_commit.py:68` 的 docstring 还写着「空章也快照」，与新增的空正文守卫语义相反（注释未同步）。

---

# 第三轮（2026-09-19 深夜）· P1「让修改不再毁文风」

## 12. 先纠正一个前提：文风指纹**早就有了**，缺的是接线

- `app/services/style_fingerprint.py`（**2026-08-19 就建好了**）：`compute_fingerprint` 算 11 维
  （句长均值/标准差、短句长句占比、标点密度、对话占比、段落均值、汉字 TTR）。
- `extract_style_profile`（LLM 配方 + 统计指纹）→ 存在 `story.style_constraint.style_profile`。
- `tool_check_appeal.py:70` 已在做漂移检查——但**只比 2 个维度**（平均句长 >30%、对话占比 >0.3），
  **只在「商业验收」时跑一次，只打印一句 ⚠️ 警告，不影响任何行为**。

⚠️ 我一开始准备新建一个指纹模块，被 Write 工具拦下（文件已存在）才发现这点 ——
**差一步就重复造轮子**。这是本会话第三次「先查现状再动手」救回损失的例子。

## 13. 关键实测：用你的真实书校准口径

**跨章比较（AI 章节 vs 人类基准）——不能当门槛：**

| 样本 | 距离 |
|---|---|
| 书 69 的 4 章 AI 生成 vs 30 章人工导入基准 | 0.100 / 0.136 / 0.196 / 0.228 |
| **对照组：人工章节自身 vs 同一基准** | 中位 **0.135**，范围 0.082~0.235 |

**AI 的漂移完全落在人工章节的自然波动内** —— 该指标混入了内容差异（对话多的章 vs 动作多的章本来就不同）。
若按原计划拿它当硬门槛，**会拒绝掉合理的修订**。是这次测量拦住了这个错误设计。

**配对比较（同一章修订前后）——可以当门槛（8 组真实修订史校准）：**
```
最小 0.001 / 中位 0.051 / 最大 0.168     → 阈值取 0.18（略高于实测最大值）
```

## 14. 本轮实现（全部复用既有结构，未新建指纹模块）

| 改动 | 内容 |
|---|---|
| **新增 `app/services/style_baseline.py`** | ① 判断基准是否存在；② **不存在就从该书已有章节自动建**（只统计 `content_source != 'chat'`——AI 写的章不能当标准），≤12 章、样本不足则拒建；③ 持久化进 `style_constraint`；④ `paired_drift()` 配对距离 |
| **`_context.py`** | `info` 增加 `style_baseline`（写作与修订共用同一份标准） |
| **`chapter_writer.py`** | `revise_chapter_body` / `revise_with_feedback` 新增 `style_baseline` 参数并注入提示词 —— **此前修订提示词里完全没有文风标准**，只被告知「去掉模板句、补字数」，所以只能往「更规范、更平均」改。**这就是「改多了没原来的味」的机制。** |
| **`modes.py`** | 机械自检修订循环新增**配对漂移门槛**：`mechanical_ok and drift_ok` 才采纳；因漂移被拒时保留原稿并在结果里如实说明距离 |
| **`tool_revise.py`** | 作者意见修订路径同样注入基准（这条路以前只有作者一句话意见） |
| **修既有 metric bug** | `compute_fingerprint` 的段落按**空行**切，而 `html_to_text` 段落间只给**单换行** → 整章算 1 段，`para_len_avg` 实际等于章节长度（书 69 报 2401 字/段）。改为按任意换行切分后：书 69 = **22.3 字/段**、书 96 = **44.7 字/段**（均合理） |

## 15. 真实书验证（基准已建好并入库）

| 书 | 字数（采样） | 句长均值 | 短句占比 | 对话占比 | 段落均值 |
|---|---|---|---|---|---|
| 69《长生医武诀》（网文） | 28,818 | 17.33 | 30% | 22% | 22.3 |
| 96《许三观卖血记》（余华） | 34,610 | **32.25** | 21% | **44%** | 44.7 |
| 84《夜间循环》 | — | — | — | — | 样本不足，**正确拒建** |

指纹确实能区分书的文体（网文 vs 严肃文学差一倍以上）。

## 16. 注入文本实样（写进写作与修订提示词）

```
【本书文风基准（由该书已有章节统计得出，请贴近它）】
- 平均句长约 17.33 字；短句（≤10字）占 30%，长句（>30字）占 11%
- 对话占比约 22%（引号内文字占全文比例）
- 标点习惯（每百字）：逗号 7.47 · 感叹 0.12 · 问号 0.5
- 平均段落 22.3 字
贴法：句长节奏、对话密度与标点习惯向它靠；**不要**为了「更规范/更有文采」
把短句统一拉长、把口语改书面语、把对话改叙述。
```

## 17. 验证门禁

```
backend : pytest 381 passed / 22 skipped（新增 7 条文风基准测试）· ruff 全绿
运行态  : /readyz 200 · 启动自检 4/4 · 写作链路可取到基准文本（210 字符）
```

---

# 第四轮 · P2 收尾 + 评测量尺入库

## 18. P2：那个从未运行过的 LLM 质量门（已修）

**bug**：`chapter_writer.py` 里 `build_quality_rubric(chapter_title, body, "", target)` 漏传必填的
`cfg`（真实签名 5 个参数）→ **必然抛 TypeError** → 被 `except Exception` 吞成 warning →
**LLM 五维质量门从未真正运行过**，即使调用方传 `run_quality_gate=True` 也一样。
单测全绿是因为没人测这条调用。

**已修**：补上 `cfg`（新增注释说明这次踩坑）。**注意**：写作路径的 `run_quality_gate=False`
是**有意为之**（`modes.py:70` 注释：本层已有 best-of-2 机械修订闭环，再开 writer 内质量门会双重修订烧 token），
本次不动它 —— 修的是「一旦启用就必然崩」这个潜在 bug。

**新增守卫测试** `tests/test_quality_gate_wiring.py`（2 条）：
用 AST 断言调用点的实参个数 ≥ 签名必填数 —— 这类「签名改了、调用没跟上」的 bug 以后会直接变红。
另一条把「默认开、写作路径显式关」这个有意决定固化，防止后人误当 bug 改回去。

**顺手同步**：`_commit.py` 的 docstring 原写「空章也快照」，与新增的空正文守卫语义相反，已改为
「快照的是**旧**内容……新正文为空会被拒绝」。

## 19. 线③：抽取质量量尺入库（此前只有别名文件在 git 里）

- `.gitignore` 原先只放行 `*_aliases.json` → 其余 13 个量尺文件（characters / locations /
  relations / spatial / spot_check / hierarchy_tree + 标注指南）**从未入库**，
  全新 clone 拿不到量尺 = 无法评测，且没有任何测试会因此变红。
- 已扩白名单并**提交**（commit `e415d3f`，21 个文件、约 1.3MB，含 `archive/v069-round1/` 复核存档）。
- **排除** `archive/garbage/`（14 个文件名被写坏的按对审核产物、824K）：内容有效但与正典不同源，
  且体量占四成。**文件仍在磁盘**，如需入库：`git add -f backend/analysis_engine/data/review/archive/garbage/`。

**新增 `tests/test_golden_set_integrity.py`（11 条，不调 LLM、CI 可跑）**：结构自洽（`_total` 与实际条数）、
总量非平凡（人物 ≥50 / 地点 ≥300 / 关系 ≥50 / 空间 ≥300 / spot_check 正好 5 章）、
假阳性标注与 `correct_parent/correct_tier` 仍在、地点交叉命中 ≥90%、人物交叉命中落在实测区间。

⚠️ **一条重要的实测口径（已写进测试 docstring 防止误用）**：
`*_characters.json` 是**人工审核过的子集**（80 条），`*_spot_check.json` 是**逐章穷举答案**；
spot_check 期望的人物只有 76%（红楼）/51%（西游）出现在 characters 清单里，别名解析后仍如此
（未命中多为次要角色：李守中 / 门子 / 木德星君…）。**所以人物交叉命中率不是召回率**，
本测试只把它当「量尺是否被重新生成坏了」的区间哨兵。

## 20. 本轮验证

```
backend : pytest 394 passed / 22 skipped（本轮新增 13 条）· ruff check app/ shared/ + 新测试文件 全绿
提交    : e415d3f（仅 21 个量尺文件，已核对全部位于 data/review/ 下）
```

**未做且不做假的**：真实抽取评测仍须 `scripts/eval_extraction_golden.py --run`
（要真实 LLM + 库里躺着对应原著），**CI 跑不了**。本轮的成果是「量尺不会丢、不会被悄悄弄坏」，
不等于「CI 已在评测抽取质量」。

**顺带发现（未动，不是我的文件）**：`tests/test_pg_aggregation.py:37` 与
`tests/test_script_quality.py:7` 有未使用的 import（F401）。CI 只 lint `app/` 与引擎的 F821，
所以一直没暴露 —— 要不要清由你定。

---

# 第五轮 · 世界观归档（用户批准「全部都搞」）· 进度检查点

## 21. ① 抽取优先（已做，已用真实端点逐字验证）

**改动（2 处，让两条路径口径一致）**
- `entity_aggregator/location.py`：parent 从「ws 优先」改为「**抽取优先、ws 只补空缺**」；
  siblings 与 parent 保持**同源**（先按抽取反推，抽不到再用 ws）。
- `visualization_service/map.py:833`：ws 从「**无条件覆盖**」改为「**只补空缺**」。

**为什么**：实测 3 个样本里 ws 全错、抽取全对，没找到反例 ——
书 96 胜利饭店 ws=五星桥（饭店在桥里）vs 抽取=城里；书 69 别院 ws=深城 vs 翡翠湾；
书 69 深城 ws=翡翠湾（城市在湾里）vs 老城区。评审稿把这两组数据当「保留理由」，实际是错例。

**验证**（`scripts/geo_archive/probe_api_locations.py` 走真实 HTTP 端点 before/after diff）：
```
书 96 胜利饭店: parent 五星桥 → 城里 ✓      siblings 1 → 25（改从抽取反推）
书 69 别院:     parent 深城 → 翡翠湾 ✓      siblings 24 → 2（同父级，口径一致）
书 96 城里:     无变化
```

## 22. ② 归档 · 第 1/5 步：抽出地图依赖的 175 行（已做，已证明等价）

归档 `world_structure_agent/` 的前置：`map.py` 只用它的两个纯函数。已抽成
**`services/geo_tiering.py`（471 行 = 8 张数据表 243 行 + 4 个函数，原为 3,167 行模块）**，
枚举 `LocationTier/LocationIcon` 从 `models/world_structure.py` 取（**不在冻结区**）。

**两份证据**
1. **等价性实测**：归档前用真实书的全部地点比对旧路径（`WorldStructureAgent._classify_tier/_classify_icon`）
   与新路径 —— **868 组（地名 × 类型）tier 与 icon 逐组完全相同**。
2. **永久守卫** `tests/test_geo_tiering_parity.py`（3 条）：黄金样本
   `tests/fixtures/geo_tiering_golden.json`（294 组，含 structure 三字段与每例 llm_tier，
   归档前抓取）逐组断言；另有一条断言 `map.py` 不再 import 冻结区。

`map.py` 现在对 `world_structure_agent` 的 import 数 = **0**（地图读路径已与冻结区脱钩）。

## 23. 参照基线（归档剩余步骤都对着它验）

`backend/scripts/geo_archive/snapshots/reference-pre-archive-2026-09-19.json`：
```
书 96: map sha=3a7bb9ecfd6082f9 (61 地点 / 39 带 parent)  encyclopedia total=187
书 69: map sha=8c7a9ffb32a25d3a (81 地点 / 80 带 parent)  encyclopedia total=224
```

## 24. 归档剩余 4 步（**未做**，每步改行为、需各自验证）

| 步 | 内容 | 影响 |
|---|---|---|
| ②-2 | 删 `pipeline.py` 内联的 v1 重建块（671-724）+ 分析尾 `_auto_rebuild_hierarchy` / `_auto_spatial_completion` | **省掉每章一次条件 LLM + 分析尾调用**；消除「两套实现背靠背互相覆盖同一份数据」 |
| ②-3 | 删 6 个端点 + `routes.py:68` 程序化注册；`startup_selfcheck` 的目标改为 `_check_engine_importable`(112/114) | 5 个端点前端零调用；自检不再因缺目录静默漏检 |
| ②-4 | `git mv` 5 个模块（geo_skills / world_structure_agent / hierarchy_consolidator / spatial_completion_agent / rebuild.py 等）到 `archive/geo-hierarchy-chain/`（Python 路径之外） | 引擎 −10,177 行；漏改的引用会**启动即报错**而不是静默降级 |
| ②-5 | 前端：去掉「智能重绘」按钮 + 编辑器入口；删 `WorldStructureEditor.tsx`(328) + `worldStructureEditor/`(877) + `RebuildProgressDialog`；裁剪 `world.ts` | 世界工作台少两个入口，三视图不变 |

**当前状态**：397 测试通过 / ruff 全绿 / readyz 200 / 启动自检 4/4 / 地图与百科输出与参照基线一致。

---

# 第五轮（续）· 归档本体完成（②-2 ~ ②-5）

## 25. 已完成并验证

| 步 | 内容 | 结果 |
|---|---|---|
| ②-2 | 删 `pipeline.py` 内联 v1 重建块 + 分析尾层级增强块 + 两个自动任务；删 `post_analysis.py`(132 行) 与 `PostAnalysisMixin`；`world_agent` → `world_structure_store` 直读 | pipeline 854 → **734 行**；`world_agent` 引用 **0** |
| ②-3 | 删 6 个端点 + `routes.py:68` 程序化注册；`startup_selfcheck` 去掉 GeoSkill 接线检查与两条必失败的 import 检查 | routes.py 467 → **86 行**；自检 308 → **229 行**，仍 3 项全过 |
| ②-4 | `git mv` 10 项到 `archive/geo-hierarchy-chain/`（+3 个只覆盖它的测试文件） | 引擎 **42,649 → 31,114 行**（归档 **11,377 行**，−27%） |
| ②-5 | 前端去掉「智能重绘」「编辑世界」两个入口；删编辑器 1,205 行 + 连带 5 个不可达组件 719 行；`world.ts` 删 7 个死函数 | `WorldHubPage` 1375 → **1297 行**；`world.ts` 176 → **76 行**；`check:dead` 262 → **248 文件，零死模块** |

## 26. 验证证据（全部实测）

| 项 | 结果 |
|---|---|
| 地点档案（真实端点 parent/children/siblings，`probe_api_locations.py` 前后 diff） | ✅ **逐字一致** |
| 地图 tier/icon（**用地图真实 loc_type** 逐个比对旧路径 vs `geo_tiering`，两本书全部地点） | ✅ **0 差异**（另有 294 组黄金样本永久测试） |
| 地图地点集合 / 带 parent 数 | ✅ 61/39、81/80 不变 |
| 百科 `total` | ✅ 187 / 224 不变 |
| 端点行为 | ✅ 保留 4 个 200；删掉的 6 个 404 |
| 后端测试 | ✅ **386 passed / 22 skipped**（搬走 11 条只覆盖归档代码的测试；**未跳过或放宽任何一条**，skip 数仍 22） |
| 门禁 | ✅ `ruff app/ shared/` · `ruff analysis_engine --select F821` · `npm run build`(tsc -b) · `eslint` · `check:dead` · `vitest 94` |
| 启动自检 | ✅ 3/3 |

## 27. 我自己犯的两个错（都在本轮内自查修掉）

1. **用错了类型门禁**：`npx tsc --noEmit -p tsconfig.json` 对 WorldHubPage 的**语法错误静默退出 0**
   （该 tsconfig 不覆盖这个文件）。真实门禁是 `npm run build`（`tsc -b`）—— 换门禁后立刻抓出 6 个错误。
2. **删函数时写错游标逻辑**：`world.ts` 第一版删除把「要删的」和「要留的」弄反（跳过中间项时游标没推进）。
   已 `git checkout` 回滚重做（改用正则整块删除 + 断言每处只替换 1 次）。

## 28. 一个必须记下的验证方法教训

我原先用「整个 `/map` 响应的 sha」当门禁 —— **错的**。实测**不改代码只重启后端**，该 sha 就会变，
差异在 `.rivers`（3 条 → 1 条）。所以：
- 后端同一进程内该响应稳定（3 次调用同 sha），**跨重启会变**（生成式地形）；
- 正确做法是比**稳定字段投影**：`backend/scripts/geo_archive/snapshots/stable-map-projection-post-archive-2026-09-19.json`
  （书 96 `e8143ad0a426908c` / 书 69 `412fc977604a7258`）。

**顺带发现（属保留的地图链，非本次引入）**：河流每次重启都变 → 地图不可复现。留给你判断是否当 bug 修。

---

# 第六轮 · 线③第一次真实抽取评测（以及路上撞到的引擎级故障）

## 29. 评测终于能跑了（四个卡点，逐个修掉）

| 卡点 | 原因 | 修法 |
|---|---|---|
| 没有可评测的书 | 原著样例（红楼梦/西游记）只在**引擎侧** `analyzer_novels`（主应用书库里没有） | 脚本新增 `--engine-novel`，直接从 `chapter_store` 取正文（**不往作者书库塞样例书**） |
| `LookupError: 能力「decode_api_key」未注册` | 独立进程跑时缺主应用注册的能力 | 补 `ensure_analysis_engine_importable()` |
| `MangaImage is not defined` | 缺 ORM 全量注册 | 补 `import app.models` |
| 同一章正文取两次 | 原脚本重复 IO | 合并为一次 |

另加 `--chapters 4,15` 先跑单章估成本。

## 30. ⚠️ 撞到的**引擎级故障**（比评测数字更重要）

**症状**：真跑评测时进程"卡死"——CPU 只用 0.36 秒/6 分钟，连着端口但不返回。

**根因（实测打出真实错误）**：
```
Anthropic reasoning exhausted the response budget before text; retrying once with max_tokens=36864
```
即：**引擎的 LLM 路径撞上了和主应用同一个问题** —— 激活端点 `glm-5.3-flash` 是推理模型、
**不能关思考**，于是思考吃光输出预算、正文为空；引擎客户端自己重试把 max_tokens 抬到 36864，
再失败就进入 `30/60/120/240/480 秒` 指数退避（`extractor.py:282-283`），**单次尝试超时上限 600 秒**
（`extractor.py:261`）→ 看起来就是死住。

**关键点：主应用侧我已修（改成按 capabilities 省略 thinking 参数），但引擎侧从没修过** ——
`analysis_engine/src/infra/openai_client.py` 是另一套客户端，`trust_env=True`、
按 `disable_thinking` 真值消费（`quirks.py` 那条 host 猜测），**它不会读 capabilities 来跳过
不支持的参数**。后果：**只要激活端点是「不能关思考」的模型，分析链路就会持续重试+退避**，
表现为「分析特别慢 / 像卡住」。

**两条环境坑**（顺带查清）：
- **大请求体经本机代理会挂**：环境有 `ALL_PROXY=127.0.0.1:7897`，`NO_PROXY` 不含 api 域名；
  引擎客户端 `trust_env=True`（注释说是为地域受限场景经 Clash 访问 Anthropic/OpenAI）。
  实测：小请求经代理 1.8s 通、整章正文 18.6s 通，但抽取器那种「20KB 系统提示 + 8KB schema + 正文」
  的大请求体会**卡住不返回**；清代理直连后正常。**国内端点应绕过代理**。
- **`context_window=8192`** → `segment_enabled = ctx>=32768` 为假 → **长章不分段**（真实模型有 200K）。
  这本身可能压低长章抽取质量，值得单独查。

## 31. 第一次实测数字（红楼梦第 4 章，同一章跑了两次）

| 口径 | 人物 P / R | 地点 P / R |
|---|---|---|
| 第 1 次（strict） | 0.792 / 0.760 | 0.455 / 0.417 |
| 第 2 次（strict / entity） | 0.870 / 0.800 ｜ **0.910 / 0.840** | 0.500 / 0.417 ｜ **0.500 / 0.417** |

**三条结论**
1. **人物**：entity 口径抬 4~5 个点 → 一部分误差来自「同一人不同叫法」（标注 `史老太君` vs 抽取 `贾母`）；
   其余是定义差异（漏抽的是 `原告`/`王氏`/`贾宅族中子侄` 这类泛称与家族称谓，而抽取器的提示词
   明确要求「不要提取泛称和代词」）→ **量尺与抽取器对「什么算人物」的口径不一致**，评估需先对齐。
2. **地点**：**entity 口径零改善**（0.50/0.42 一模一样）→ 说明地点误差**不是**命名不一致造成的，
   是**真实抽取缺陷**。（我此前猜测「都中/京城被别名污染」被这条测量推翻：人工标注的 306 个
   别名里没有这些地点别名，那 40 组主要是人物。）
3. **随机性**：同一章两次运行人物 P 差 8 个点 → 抽取不稳定，**单章数字不可靠，必须多章平均**。
   成本实测 375~516 秒 / 24~31k tokens **每章**。

## 32. 为此新增的能力

- `--engine-novel` / `--chapters`（见 §29）。
- **「实体」口径**：按**人工标注的** alias_groups 归一后比对，与 strict 口径并列输出。
  只用人工资注做归一、不引入系统自己的别名表 → 不会用系统输出给自己加分
  （保留原作者「不让评测器自作主张抬高分数」的意图）。
- **保存完整集合**（`raw.characters/locations`）：以后改口径**不必重跑 LLM** 就能重算
  （单章真实成本几百秒，重跑很贵）。

## 33. 【基线】红楼梦 5 章完整评测（第一个真实数字）

`analysis_engine/data/review/eval_results/honglou_None_1789824975.json`（含每章 `raw` 全量集合）

| 章 | 人物 strict P/R | 人物 **entity** P/R | 地点 strict P/R | 地点 entity P/R | tokens |
|---|---|---|---|---|---|
| 4 | 0.77 / 0.68 | 0.86 / 0.76 | 0.40 / 0.33 | 0.40 / 0.33 | 49,601 |
| 15 | 0.59 / 0.84 | 0.63 / 0.90 | 0.44 / 0.40 | 0.44 / 0.40 | 35,576 |
| 36 | 0.71 / 0.74 | 0.88 / 0.91 | 0.44 / 0.33 | 0.44 / 0.33 | 36,304 |
| 82 | 0.69 / 0.96 | 0.71 / 1.00 | 0.53 / 0.64 | 0.53 / 0.64 | 34,228 |
| 95 | 0.72 / 0.97 | 0.77 / 1.00 | 0.56 / 0.36 | 0.56 / 0.36 | 33,444 |
| **均值** | **P=0.697 R=0.838** | **P=0.770 R=0.914** | **P=0.475 R=0.413** | **0.475 / 0.413** | 累计 **189,153** |

**读法（四条）**
1. **地点是明确短板**：P/R 都低于 0.5，且**五章全部**如此（0.40~0.56 / 0.33~0.64）—— 稳定性说明这是系统性问题，不是噪声。
   更关键：**entity 口径与 strict 逐章完全相同 → 地点误差与「同一地方不同叫法」无关**，是真实的漏抽与误抽。
   而地点/世界观正是这个产品的核心卖点，**这条最该优先修**。
2. **人物 recall 好、precision 一般**：entity 口径 R=0.914（几乎全覆盖），P=0.770（约 23% 抽出来的不在标注里）。
   其中一个结构原因是**口径分歧**：漏抽项多是 `原告`/`王氏`/`贾宅族中子侄` 这类泛称与家族称谓
   （抽取器提示词明确要求「不要提取泛称和代词」），即标注与抽取器对「什么算人物」定义不同 ——
   **评估前需先对齐这个定义**，否则 precision 会被系统性低估。
3. **⚠️ 语料不可外推**：这是**古典文学**（红楼梦）。作者写的是**现代网文**，
   抽取的难点（称谓、地名变体、体系词）完全不同。**这份基线只能当「方法已通」的证据，
   不能当作者题材的质量结论** —— 要回答那个问题，得用网文语料建第二份量尺（方法已现成，只需换标注）。
4. **成本**：每章 33k~50k tokens / 6~10 分钟；一次 5 章 ≈ **19 万 tokens / 约 40 分钟**。
   结果已存 `raw` 全量集合 → 以后改口径**可离线重算，不必再花这份钱**。

## 34. 下一步（按优先级）

> ⚠️ **2026-09-20 更新**：下面第 1 条与第 5 条的前提已被后来的实测推翻，见第二部分 §35（引擎客户端没有那个 bug）与 §36（context_window 实为 131072）。第 2/3/4 条仍然有效。

1. **把主应用的 thinking 修复移植到引擎客户端**（§30）。这是唯一能让分析在「不能关思考」的端点
   （如现在的 `glm-5.3-flash`）上正常工作且不空转的办法；否则分析会持续退避重试。
2. **对齐「人物」口径**（§31 第 1 条）：把泛称/家族称谓在标注侧如何计入先定下来，再谈 precision。
3. **地点抽取专项**：先看 P/R 低的构成（哪些误抽、哪些漏抽），再决定是改提示词、补词表，还是走别的路。
4. **网文量尺**：换语料建第二份标注（方法现成），才能回答「我的题材抽得怎么样」。
5. **`context_window=8192` 复核**：它关掉了长章分段（真实模型 200K），可能同时影响质量与成本。

---

# 第二部分（2026-09-20）· 更正与新发现

> 这一节里有**三条是纠正我自己前面写错的东西**。先列更正，再列新发现。

## 35. 更正 §30：引擎的 anthropic 客户端**没有**主应用那个 bug

§30 我写的是「引擎的 LLM 路径撞上了和主应用同一个问题（不能关思考 → 400 阶梯 → 退避重试）」。
**这条机制说错了。** 实测依据：

| 事实 | 证据 |
|---|---|
| 全部文本端点都是 `protocol=anthropic` | `llm_endpoints` 实测：id 8/14/15/16/17/18/19 全为 anthropic，base_url 均为 `https://ark.cn-beijing.volces.com/` |
| anthropic 协议 → 用 `AnthropicClient`，不是 openai 那套 | `analysis_engine/src/infra/llm_client.py`（协议分支） |
| 它发的是 **`thinking: {type:"enabled", budget_tokens:2048}`**，从不发 `disabled` | `analysis_engine/src/infra/anthropic_client.py:101-105, 234-238` |
| 它把思考预算**加进** max_tokens | 同文件 `:96` `"max_tokens": min(max_tokens + thinking_budget, max_output_tokens)` |
| 思考吃光预算时自带一次加倍重试 | 同文件（日志原文 `Anthropic reasoning exhausted the response budget before text; retrying once with max_tokens=36864`） |

所以：**没有 400 阶梯**，那条「重试到 36864 再失败」的日志是客户端自带的**一次性**挽救重试，
之后成功了（评测确实跑出了结果）。准确说法是：

- **引擎的问题不是「坏」，是「慢且贵」**：激活端点 `glm-5.3-flash` 的 capabilities 是
  `disable_thinking: false / thinks_by_default: true` → 每章都要付思考 tokens（实测 33k~50k output / 6~10 分钟每章）。
- 更关键的一条：**引擎拿了 `capabilities` 却完全没用**（`anthropic_client.py` 里
  `self.capabilities = capabilities` 之后再无引用）→ 主应用已经按能力决定要不要发 thinking 参数，
  引擎还是「budget>0 就发」。

**由此产生一个可测的问题**（不是拍脑袋改）：`users.thinking_budget`（实测 =2048）是这条链路的唯一开关，
把它置 0 引擎就完全不发 thinking 块。同一模型、同一提示词、只差这一个参数，
正好可以量出「思考对抽取值不值这个钱」。见 §37。

## 36. 更正 §5/§34：`context_window` 不是 8192，是 **131072**

§30 的「两条环境坑」里我写了「`context_window=8192` → 长章不分段」。**这条也是我读代码读错了**：
8192 只是**兜底分支**（未配置端点 / Ollama 探测失败）的值。真实运行值有日志为证：

```
backend/logs/dev-server.log:8   Context window: 131072 (cloud mode, model=deepseek-v4-pro)
backend/logs/uvicorn.log:3556   Context window: 131072 (cloud mode, model=deepseek-v4-flash)
```

131072 > 32768 → `segment_enabled=True` → **长章本来是分段的**，`max_chapter_len` 在 131072 档是 50000 字。
所以 §34 第 5 条（「复核 context_window」）**结案：不是问题**，不需要从端点能力抬升。
只有两条真实残留：① 本地小窗口（8192 档）会退回截断；② 截断当时**不打日志**（见下）。

## 37. 本轮实际改动（3 个提交，各一个目的）

| 提交 | 目的 | 验证 |
|---|---|---|
| `be911b8` | 新增 `scripts/analyze_eval_sets.py`：已保存评测结果的**离线复算**（换口径 + 错项归类，不调 LLM） | 对 5 章真实结果跑通，见 §38 |
| `0a88c28` | 引擎抽取：**引文块里的地名不算场景地点** | 5 章实测命中 2 项、误删 0 项；3 条单测 |
| `7b77ba9` | 修上一条引入的 `NameError`（抽取每章必挂）+ 补**穿过抽取器**的回归测试 | 真跑暴露 → 修 → 真跑通过 |
| `6f2eebf` | 长章截断要打 warning（原本完全静默丢尾部） | 语法 + 现有测试；云端 50000 字上限，正常章不触发 |

### 37.1 引文块过滤（这是本轮唯一动抽取行为的改动）

**发现的路径**：离线归类里，「多抽的地点」中有两项每次都出现在**缩进行**：

```
ch4 东海: …现居八房．)⏎⏎    东海缺少白玉床，龙王来请金陵…
ch4 阿房宫: …者十二房．)⏎⏎    阿房宫，三百里，住不下金陵一个…
```

这两句是第 4 章**护官符**（四句俗谚）。抽取提示词要求「locations：宁多勿漏！所有具体地名都必须提取」，
于是把韵语里的典故当成了场景地点。

**修法**（`post_validate._drop_verse_only_locations`）：名字的**每一次**出现都在缩进行，
且全文缩进行 ≥2（成块的引文，不是某一行偶然缩进）→ 判为引文块，丢弃，并把相关空间关系降为 low。
不传原文时行为与从前**完全一致**。

### 37.2 我自己犯的错（记在这里，别再犯）

`apply_deterministic_fixes(fact, chapter_text)` 我写在了 `_call_and_parse` 里，
而那个函数的正文参数叫 `prompt`。**单测全绿、真跑每章必挂**（`name 'chapter_text' is not defined`）。
原因：单测只测 `post_validate`，没穿过抽取器。
处置：调用点新增 `source_text` 形参（4 处按各自正文/分段文本传入）+ 补一条**走完整调用链**的回归测试
（假 LLM 客户端 → `_call_and_parse` → `post_validate`）。
**教训：改了被调用函数的契约，就要有一条穿过真实调用点的测试。**

## 38. 评测口径：一个必须先说的前提 —— **这份「金标准」不是人工真值**

查 `analysis_engine/data/review/honglou_spot_check.json` 的生成方式（文件自己的 `_instructions`
+ 人工填的字段）后确认：

```
_instructions: "extraction_quality=good/acceptable/poor"
_note: "人物23/25在原文, 9事件"        ← 人工是在**核对引擎输出**，不是在补漏
```

**人只回填了「整章质量」一个标签 + 一句备注，没有逐条订正 characters / locations 清单。**
也就是说这份清单是 **v0.70 引擎的输出**，人工只给它打了个分。三条硬证据：

1. 清单里有 `史老太君`（非通行称呼，通行是 `贾母`）、`梨香院·夹道`（`·` 是机器分隔符）、
   `贾家（宁国府、荣国府）`（全角括号 + 顿号合并，人不会这么写）。
2. `原告`、`贾宅族中子侄`、`王氏` 在清单里 —— 而项目自己的《数据检视标注指南》§3 把
   「泛称混入」明确列为**要修的 bug**。金标准里含有本项目定义为错误的项。
3. `史家`/`王家`/`薛家` 在第 4 章**原文里一次都没出现**（实测 `count('史家')==0`）——
   它们来自护官符的「四大家族」推断，是 v0.70 的**约定**。

**结论：strict P/R 度量的是「与 v0.70 输出的一致度」，里面混着 v0.70 自己的命名习惯、
粒度习惯和它没清干净的泛称。** 拿它去调提示词，会把引擎往一个过期约定上优化
（比如让模型学会输出 `史老太君`、`梨香院·夹道`）——**这是错的**。

## 39. 四口径复算（同一批结果，离线，不花钱）

`scripts/analyze_eval_sets.py honglou_None_1789824975.json --novel-id ef7c…`

| 口径 | 人物 P | 人物 R | 地点 P | 地点 R |
|---|---|---|---|---|
| strict（原来那个数） | 0.697 | 0.838 | 0.475 | 0.413 |
| 人工标注别名归一 | 0.772 | 0.926 | 0.475 | 0.413 |
| **变体容忍（含粒度）** | **0.786** | **0.924** | **0.617** | **0.564** |
| 剔泛称后 | 0.756 | 0.847 | 0.515 | 0.441 |

读法：

- **人物**：别名归一只贡献 +7.5P/+8.8R，粒度再补一点 → 0.79/0.92。剩下那 20% 的「多抽」
  里，**绝大多数在原文里是有的**（`二丫头`/`守备公子`/`张财主`/`李衙内`/`藕香榭`/`紫菱洲`…）
  → 是**金标准漏列**，不是抽错。真正可疑的只有一类：**已死角色在后续章被当活人抽出**
  （`秦钟`@第82章，他死于第16回；`晴雯`@第95章，她死于第77回）——这是**真错**，值得记。
- **地点**：strict 0.475/0.413 里，**约三成是粒度/命名差**（`王夫人正房`↔`王夫人房中`、
  `贾母上房`↔`贾母住处`、`梨香院·夹道`↔`梨香院`、`贾家（宁国府、荣国府）`↔`宁国府`），
  换口径后 **0.617/0.564**。剩下的构成（逐项归类见脚本输出）：

| 类别 | 例子 | 是不是引擎的错 |
|---|---|---|
| 金标准的家族/府邸约定 | `史家`/`王家`/`薛家`/`贾家（宁国府、荣国府）` | 口径差异，不是错 |
| **引文块误抽** | `东海`/`阿房宫`（护官符） | **是**（已修，见 §37.1） |
| **自造写法** | `庄户人家`（原文作 `庄农人家`）、`凤姐住处`、`王夫人房中`、`贾母住处` | **是**（同一地点在不同章换了名字，破坏实体链接） |
| 小场景名词漏抽 | `密室`/`测字摊`/`石矶`/`假山`/`廊檐上` | 粒度意愿差，不一定是错 |
| 金标准漏列 | `城门`/`藕香榭`/`紫菱洲`/`贾府`（原文都有） | 不是错 |

**因此 §33 的第 1 条（「地点是明确短板」）要降级重述**：地点确实是相对弱的一环，
但「P/R 都低于 0.5」这个数**不能直接引用为质量结论**；可归因给引擎的只有两类
（引文块误抽 + 自造写法），其余是口径与金标准缺项。

## 40. 缺什么才谈得上「量准」

要回答「我的书抽得怎么样」，最短路径是**换一份真值**，而不是继续调提示词：

1. 把 `spot_check.json` 的人工信号落成**真值字段**（人工确认过的名字列表 + 明确标注
   「哪些是引擎漏列的」），现在只有一句 `_note` 计数。
2. 用**作者自己的网文**做这份标注（古典文学的外推性有限，§33 第 3 条已经说过）。
3. 在此之前，`analyze_eval_sets.py` 的四口径表就是**目前最诚实的读法**。

## 41. 正式文章测试：作者自己的现代网文（书 69《长生医武诀》）

前面所有数字都来自**红楼梦**（古典文学），而引擎上游是古典文学项目（AI-Reader-V2），
词表/提示词可能自带古典偏置。所以按你说的「拿正式的文章来测试」，
新增 `scripts/inspect_extraction.py` 取下真实作品抽了两章（第 1、3 章，各约 2.5k 字）。

**结论先说：在现代都市网文上抽取质量是好的**，人物/地点/事件/伏笔都对得上原文；
古典偏置在这两章里**没有暴露**。

| 项 | 第 1 章 | 第 3 章 |
|---|---|---|
| 人物 | 林渊、新娘子 | 林渊、林小曼、周天豪、王桂芬、苏承业、林建国（**全对**） |
| 地点 | 翡翠湾、翡翠湾18号 | 面馆 |
| 关系 / 事件 / 伏笔 | 1 / 5 / 3 | 8 / 6 / 4 |
| 伏笔样例 | 「玉坠为何此刻异动」「新娘子的怪病与身份」 | 「苏承业为何认得玉坠」「他为何问『你爹是不是叫林建国』」 |

伏笔这一项尤其好：抽的不是「有悬念」这种空话，而是能直接拿去追的具体线索。

**看到的三处小瑕疵（未改，先报给你）**：

1. `new_concepts` 混进了 `上门女婿`（第 1 章）—— 这不是「功法/丹药/世界观规则」，
   是普通人情词。现代都市题材概念本来就少，模型在凑数。
2. 关系类型 `林渊↔林小曼 恋人`（第 3 章）—— 原文是**前任**（已分开、她另有男友）。
   关系词表里似乎没有「前任」这一类，退化成「恋人」。
3. 第 1 章 `人物` 两个口径不同：一版只抽到 `林渊`/`新娘子`，
   另一版还抽到 `东家`/`西装男人`（都是指称型角色、无名字）。**哪版对取决于你要不要指称型角色**——
   而这正是 §38 那个「口径没定」的老问题，在真实语料上又冒了一次。

**成本（重要，数字见下）**：两章合计报告值 **44,614 tokens / 362 秒**，即**每章约 2.2 万 tokens、3 分钟**。
⚠️ 但这个数是**下限**：探针实测（§43）报告值漏掉了 prompt 缓存的输入，真实约为其 **2 倍** → 一本 100 章的书 ≈ **400 万+ tokens / 5 小时**。这是分析链路当前最贵的部分。

## 42. A/B：思考到底值不值这个钱（同模型、同提示词，只差 thinking 参数）

`scripts/inspect_extraction.py --thinking-budget 0` 走 `build_llm_client()`（本轮新增：
按端点造**不进缓存**的客户端，只为做这种 A/B）。

| 章 | 有思考（budget=2048） | 无思考参数（budget=0） | 差异 |
|---|---|---|---|
| 1 | 15,815 tok / 187s | 15,430 tok / 176s | 几乎不变 |
| 3 | 28,799 tok / 175s | 21,648 tok / 95s | **省 25%、快 46%** |
| 合计 | **44,614 tok / 362s** | **37,078 tok / 271s** | 省 17% / 快 25% |

**质量对比**：第 3 章两版**集合完全相同**；第 1 章无思考版**多抽到 2 个**（`东家`/`西装男人`）。
即：这组样本里**去掉 thinking 参数没有掉质量，反而更省更快**。

**但要说清一条限制**：`glm-5.3-flash` 的 capabilities 是
`disable_thinking: false` + `thinks_by_default: true` ——**它自己想思考**。
不发 thinking 块 ≠ 不思考，第 1 章的 output 仍有一万五；所以「省钱」是**打折**，
不是关掉。真要压到零，只能换模型（现有 7 个端点里
`doubao-seed-2.0-pro`/`doubao-seed-2.0-lite` 是 `thinks_by_default: false`）。

**我没据此改默认行为**，因为：① 这是 2 章的样本，不够定论；② 引擎目前**完全不读 capabilities**
（`anthropic_client.py` 里 `self.capabilities` 存了就没再用），要按能力自动决定思考策略
属于**新行为**，不是打磨。要不要做，等你定。

## 43. 查清了：用量账漏报 99% 的输入（已修）

§41/§42 表里的 token 数**偏低**，原因是抓原始响应体才看得到的：

```json
{"input_tokens": 53, "output_tokens": 18432,
 "cache_creation_input_tokens": 0, "cache_read_input_tokens": 12608}
```

火山方舟的 Anthropic 兼容端点**命中 prompt 缓存时，`input_tokens` 只报未缓存的那部分**，
其余 12,608 落在 `cache_read_input_tokens`。而客户端（引擎 `anthropic_client.py:151`
和主应用 `text_model.py:371`）都只读了 `input_tokens` → **12,661 的真实输入被报成 53（≈0.4%）**。

为什么这是**默认情况而不是边角**：抽取链路每章都带同一个 **25KB 系统提示**，缓存必然命中。
另外那次探针还量到：一章真实开销 = **两次请求**（思考吃光预算 → 客户端把 max_tokens 加倍重试）
≈ 输入 25,322 + 输出 38,385 ≈ **63.7k tokens**，而报告里只有 38,491。

**所以：**
1. **§41 的「每章 2.2 万 tokens / 3 分钟」是下限，真实约为它的 2 倍**（一本 100 章 ≈ 400 万+ tokens）。
2. 已修（提交 `be89629`）：新增 `shared/llm/usage.py`，两处消费同一套换算；
   测试直接钉住抓到的真实响应体。
3. 仍然成立的建议没变：**这是当前分析链路最贵的一环**，而「思考」是主要成本项
   （§42 实测去掉 thinking 参数省 17%/快 25%）。
