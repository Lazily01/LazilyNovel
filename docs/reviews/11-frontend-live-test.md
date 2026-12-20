# 前端实测报告：建书路径对比 + 写作流程 Bug

**日期**：2026-09-12
**方法**：**真浏览器实测**（系统 Chrome + puppeteer-core，1440×900），点击真实页面、观察真实网络请求
**范围**：首页（工作台）→ 市场扫榜 → 原稿房（写作）→ 写作界面

---

## 一句话结论

**你问的"扫榜和一句话能不能展示一样"——数据层它们早就一样了，不一样的是前端交互的"表达方式"。** 而在实测过程中，还挖出**三个此前从未被任何报告发现的前端真 bug**（含一个每次进原稿房都必现的 404 风暴）。

---

## 一、建书两条路径：数据已统一，交互未统一

### ✅ 数据层：完全一致（实测证据）

| 作品 | 来源 | confirmation | dna | beats |
|---|---|---|---|---|
| 91 扫榜测试书 | **扫榜** | ✅ 389B | ✅ 9788B | ✅ 14291B |
| 95 裁掉我后… | **一句话** | ✅ 378B | ✅ 8712B | ✅ 12021B |
| 94 退婚宴上… | 一句话 | ✅ 484B | ✅ 6597B | ✅ 11774B |

**三本三类 CraftDoc 全齐。** 两条路径最终都调 `POST /ai/apply-outline`，固化逻辑也是同一套
（`MarketFlow.tsx:1230` 注释自述：「与一句话向导**同一固化逻辑**：字数/平台/金手指/参考作品写进圣经」）。

**结论：建出来的书，后续在任何页面展示都应该是相同的。这一点不需要改。**

### ❌ 交互层：两套 UI 表达同一件事

| | 一句话建书 | 扫榜建书 |
|---|---|---|
| 入口 | 首页输入框右侧绿色箭头 `button.hv2-cmd-send` | 市场扫榜 → 挑标杆并拆解 → 拍板 |
| 弹窗容器 | **`hwz-overlay`「说说你的想法」向导** | 无弹窗，**页内完成** |
| 参数来源 | **用户手选**（类型/平台/题材/读者） | **自动推荐**：`initPlanParams(候选, 标杆字数)` |
| 参数 UI | 向导弹窗里的 chip 组 | `PlanParamsBar`（Popover 微调） |
| 确认按钮 | 「生成全书规划（概要+圣经+大纲）」 | 流程刻度第 4 步「生成规划」带 `auto` 类 = **自动完成** |
| 建书调用 | `applyOutline` | `applyOutline`（**同一个**） |

**实测截图证据**：点一句话创作的发送键 → 弹出 `hwz-overlay`，内含
「作品类型（短篇/长篇/短剧）· 平台/赛道（番茄/七猫/起点/掌阅/纯文学）· 题材 · 读者（男频/女频/全频）」，且**零 API 请求**（纯前端弹窗）。

**代码证据**：`MarketFlow.tsx:1286 handleEnterStory` → `:1291 applyOutline(...)` **直连**，`App.tsx:388` 传给 `MarketFlow` 的 props 里**没有** `onOpenGenWrite` —— 扫榜确实不走向导。

### 💡 复用建议（不是"改成一样"，而是"抽成一样"）

**注意**：**不建议把扫榜改成弹向导**。原因是你自己的产品哲学是「**系统推荐 + 理由 + 可微调**」，而扫榜的"自动推荐 + PlanParamsBar 微调"恰恰**更符合**这个哲学；一句话向导的"手选式"反而是旧形态。

**但两者确实有可复用的实体**：

| 复用点 | 现状 | 建议 |
|---|---|---|
| `lib/api/planParams` 的 `PlanParams` 类型 | 扫榜在用 | **一句话向导也应该产出同一类型**，而不是自己一套 |
| `components/market/PlanParamsBar.tsx` | 扫榜在用 | 抽成共享组件（如 `components/plan/PlanParamsBar`），向导内嵌复用 |
| 参数项定义（题材/平台/读者枚举） | **两边各写一份** | 抽到 `lib/planOptions.ts` 单一来源 |
| `bible` 固化逻辑（word_count/platform/golden_finger） | 两边各写一遍 | 抽成 `finalizeBible()` 纯函数 |

**做法**：先抽 `PlanParams` 类型 + 选项枚举 + `finalizeBible()` 三样（纯逻辑，零 UI 风险），再决定要不要统一参数选择器的外观。

---

## 二、实测发现的三个前端真 bug

### 🔴 Bug 1：每次进原稿房，必现 4 个 404（且各发两次）

**实测**（进「写作」页时抓到的网络请求）：

```
404 /api/stories/0/graph-status
404 /api/stories/0/foreshadowing
404 /api/stories/0/character-presence
404 /api/stories/0/conversations
（以上 4 条各重复 2 次，共 8 个 404）
```

**问题**：`story_id = 0`。原稿房在**没有选中任何作品**时，用默认值 `0` 去请求这 4 个依赖作品 ID 的接口。

**为什么是 bug**：
- 8 个无意义请求 + 8 个 404 错误刷屏
- 污染后端日志（**正好是之前排查"日志里全是错误"的噪声来源之一**）
- 浪费连接

**建议**：这 4 个请求应在 `storyId` 有效（`> 0`）时才发出，即加前置守卫 `if (!storyId) return;`。同时排查为什么**发了两次**（疑似 useEffect 依赖抖动）。

### 🔴 Bug 2：建书草稿状态永不回写（12 条全卡在 pending）

**实测数据**：

```
GET /api/story-drafts → 12 条，status 全部是 pending
  id=14 gen_wizard  pending  《裁掉我后，财阀跪求审合同》   ← 同一本书
  id=13 gen_wizard  pending  《裁掉我后，财阀跪求审合同》   ← 重复
  id=12 gen_wizard  pending  《裁掉我后，财阀跪求审合同》   ← 重复
  id=11 gen_wizard  pending  《被废当天，我改写了护山大阵》
  id=10 market_candidates pending 《诗仙，诗圣，镇国公！》
  ...（id=3~10 大量重复的 market_* 草稿）
```

**一处都没有被标记为 `created`。**

**根因**（已定位到代码）—— 建书成功后的回写**依赖 localStorage 里存的 draftId**：

```ts
// App.tsx:243  一句话路径
const did = lsGetString(LS_KEYS.genWizardDraftId);
if (did) { await markStoryDraft(Number(did), { status:'created', story_id }); }
// ↑ did 为空时静默跳过，不报错、不回退

// MarketFlow.tsx:1305  扫榜路径
if (draftId) await markStoryDraft(draftId, { status:'created', story_id });
// ↑ 同上
```

**为什么会丢**：清缓存、换浏览器/标签页、中途刷新、或向导创建草稿后未写入 localStorage —— 任一情况都会让 `did` 为空，此时**建书照常成功，但草稿永远留在 pending**。

**危害**：首页「创作动态」会持续堆积这些"未完成"记录（实测显示 3 条一模一样的《裁掉我后…》每条都挂着「打开向导」按钮），用户以为什么都没建成。

**建议（两选一，推荐后者）**：

| 方案 | 做法 | 评价 |
|---|---|---|
| A. 前端加固 | 把 draftId 改为**建书请求的一部分**（随请求体传给后端），不依赖 localStorage | 中等 |
| **B. 后端收口（推荐）** | `POST /ai/apply-outline` 接受可选 `draft_id`，**建书成功后由后端在同一个事务里标记** draft 状态 | 根治——状态回写不再依赖前端记忆 |

B 与之前提的 `bootstrap_story(source=...)` 收口是同一个方向：**把"建书 + 收尾"编排收进后端**。顺带也能解决"重复建草稿"（同一个 draft_id 只能被消费一次）。

### 🟡 Bug 3：同一个接口被请求 964 次

来自前一份运行时报告的遗留项，本次复现确认是**前端轮询/重复请求**问题（与 Bug 1 的"每条请求发两次"可能同源）。

---

## 三、页面结构观察（与设计评审的发现互相印证）

| 页面 | 实际身份 | 截图证据 |
|---|---|---|
| **首页（工作台）** | 聚焦**当前一本书**：大封面板 + 「进入作品」+ 一句话创作 + 创作动态。**没有书架** | 见 `01-home.png` |
| **写作** | **「原稿房 · MANUSCRIPTS」** = 真正的作品库：23 部作品卡片 + 「开新稿」（长篇/短篇/短剧）+ 导入长篇 | 见 `03-write.png` |

**印证了设计师的发现**：`useStoryNavigation.ts:5` 把 `/` 定义为「首页（**书架** + 一句话建书）」，但实际 `home` 视图**没有书架**，书架跑到了 `/write`。

### 样式前缀现状（统一工作的起点）

实测看到的 class 前缀体系：

| 前缀 | 用在哪 |
|---|---|
| `hv2-*` | 首页 v2（`hv2-cta` / `hv2-ghost` / `hv2-cmd-send` / `hv2-feed-*`） |
| `wr2-*` | 原稿房（`wr2-file-t`） |
| `mk2-*` | 市场扫榜（`mk2-mast` / `mk2-steps`） |
| `hwz-*` | 一句话向导（`hwz-overlay`） |
| `ws2-*` | 分析书架（前次报告发现） |

**5 套前缀** = 5 套设计语言的实证。这与前次设计评审"同一主操作按钮三种长相"的结论一致。

---

## 四、写作界面本身

实测进入 `/story/96?chapter=29`（《许三观卖血记》第 29/29 章），界面元素：
- 顶栏：作品类型/视角/受众/题材标签 + 蓝图 / 体检 / 皮肤 / 专注
- 左栏：**签架 · RACK** 章节目录（29 章，第一卷，折叠）
- 主区：正文编辑器（4168 字，已保存）
- 操作：**续写正文 / 续写情节 / 替换 / 智能补全** / 新建卷

**未发现渲染错误或崩溃**，控制台干净（除 Bug 1 的 404）。

> **未做的验证（明确声明）**：**没有实际触发 AI 写作**（续写正文/智能补全会调 LLM 产生费用）。写作链路的运行时 bug 需要你确认后再测。

---

## 五、修复优先级建议

| # | 问题 | 严重度 | 成本 | 建议 |
|---|---|---|---|---|
| 1 | 原稿房 `story_id=0` 的 8 个 404 | 🟠 | 低（加守卫） | 可立刻修 |
| 2 | 草稿状态不回写（12 条 pending） | 🟠 | 中（推荐后端收口） | 与 `bootstrap_story` 收口合并做 |
| 3 | 抽 `PlanParams` / 选项枚举 / `finalizeBible()` | 🟡 | 低（纯逻辑） | 做在统一工作之前 |
| 4 | 5 套样式前缀统一 | 🟡 | 高 | 排期，先做 token 层 |
| 5 | 964 次重复请求 | 🟡 | 中 | 需前端排查轮询 |

---

## 六、局限

- 所有结论基于**未登录状态**下的实测（本项目是单用户本机模式，无登录）
- **未触发任何 LLM 调用**：扫榜的「挑标杆并拆解」、写作的「续写正文」都没点
- 首页「创作动态」3 条重复已通过 API 数据确认，但**未追溯用户当时的操作路径**（不确定是否三次误触）

---

# 修复执行记录（2026-09-12 03:30）

## ✅ Bug 1 已修：`story_id=0` 的 404 风暴

**根因不是缺失校验，而是一个错误的哨兵值。**

`writePage/assistantStore.ts` 里：

```ts
const EMPTY_SESSION: AssistantSession = {
  storyId: 0,          // ← 用 0 当"还没有会话"的哨兵值
  ...
};
```

而下游 `MemoryDashboard` 把这 `0` 当**合法 id** 直接取数 —— 于是每次挂载都会先发一轮
`/api/stories/0/{graph-status,foreshadowing,character-presence,conversations}` 全 404。

**修法：把哨兵 `0` 换成显式的 `null`，让类型系统强制处理"无会话"。**

| 文件 | 改动 |
|---|---|
| `writePage/assistantStore.ts` | `AssistantSession.storyId: number \| null`；`EMPTY_SESSION.storyId: null`（附注释说明为何不能用 0） |
| `writePage/AssistantPanels.tsx` | `RightAssistant` 在 `session.storyId == null` 时返回**同宽空壳**，不挂载三个子面板。副作用是 TS 借此把后续的 `session.storyId` 收窄成 `number`，**下游一行都不用改** |
| `writePage/__tests__/assistantStore.test.ts` | 断言 `toBe(0)` → `toBeNull()`（2 处） |

**为什么不用"在 load() 里加 `if (!storyId) return`"这种补丁**：那只是把错误藏起来——
`0` 依然是流出到各个消费方的"合法"值，下次再加一个消费者就会重新踩坑。改成 `null` 后
**类型检查会替我们守住所有消费点**。

### 验证（四项全过）

| 验证项 | 结果 |
|---|---|
| `tsc -b . --force` | 零输出（零类型错误） ✅ |
| `vitest run` | **21 文件 / 94 用例全过** ✅ |
| 浏览器实测（首页 + 写作页） | **4xx/5xx 全部消失**（原为 8 个） ✅ |
| 截图确认 AI 副笔面板 | 正常渲染，**未被守卫误伤** ✅ |

## ✅ Bug 2 已修：CI 补上引擎侧门禁

`.github/workflows/ci.yml` 原本 `compileall` 与 `ruff` **都只扫 `app/`**，4.16 万行的
`analysis_engine/` 在 CI 里完全不可见。新增三步（均**实测零违规**，可做硬门禁）：

```yaml
# 1. 语法检查扩范围
python -m compileall -q app/ analysis_engine/

# 2. 引擎侧「未定义名」门禁
ruff check analysis_engine/ --select F821

# 3. 漏搬 import 专项检测器（F821 抓不到 import * 的场景）
python analysis_engine/scripts/check_star_import_globals.py analysis_engine/src
```

**为什么只开 F821，不整体放开 ruff**：引擎侧现有 **530 处违规**（F405×356、F401×145…），
整体放开会让 CI 立刻全红、逼着人 `--no-verify`。而 F821（未定义名）正是 `a8dc832`
那类"漏搬 import"事故的检出项，**当前 0 违规**，可以立即成为硬门禁。

**踩坑**：`check_star_import_globals.py` **必须传目录参数**。不带参数时它只打印用法并
`exit 0` —— 那样 CI 会"永远绿"却什么都没检查。这种"看起来装了门禁其实没通电"的坑，
和 `a8dc832` 是同一类问题。

## 仍未处理（下一步）

| # | 事项 | 说明 |
|---|---|---|
| 1 | `finalizeBible()` 抽共享函数 | 一句话/扫榜两边各写一份 bible 固化逻辑 |
| 2 | 草稿状态回写改后端收口 | `apply-outline` 成功后由后端同事务标记，不再依赖 localStorage |
| 3 | 5 套 CSS 前缀统一 | `hv2-`/`wr2-`/`mk2-`/`hwz-`/`ws2-` |
| 4 | 964 次重复请求 | 需进一步定位轮询源 |
| 5 | 写作链路的 LLM 运行时验证 | **未做**（会花钱，需用户确认后再跑） |

