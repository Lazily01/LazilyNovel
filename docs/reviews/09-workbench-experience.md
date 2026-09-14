# 工作台体验落地评估

范围：`docs/design/workbench-v4.html`（v4，真相稿）vs 现有实现。
纪律：只读调查，未修改任何代码。所有结论附 `文件:行号`。

## 一句话结论

**v4 的信息结构在现有代码里 70% 已有原料，可以增量落地；但真正的障碍不是 v4，而是「两个首页各自实现了一套作品库」。**
侧栏两个独立入口——「工作台」(`Sidebar.tsx:15`) 与「写作」(`Sidebar.tsx:16`)——分别落到 `home` 视图（HomeV2）
和 `write-hub` 视图（WriteHubPage + Bookshelf），两者都在做「继续写 + 作品列表 + 一句话创作」。
这正是用户反感的「每个页面一套样式」的病灶。建议**先合并入口再照 v4 重构**，否则 v4 落地 = 第三套作品库。

另有一个**推翻前提的发现**：`world-v2.css` 的 79 个硬编码色值里，**90% 落在代码里零引用的死选择器上**——
先删死代码，比「收口 79 个色值」便宜一个数量级（见第四节）。

---

## 一、v4 稿 vs 现有实现：差距清单

工作台对应组件：`frontend/src/components/home/v2/HomeV2.tsx`（`App.tsx:6` import，`App.tsx:326` 渲染）。
同目录：`Feed.tsx`（创作动态）/ `CreateBar.tsx`（一句话创作）/ `Markline.tsx`（统计页眉）/ `fx.tsx` / `home-v2.css`。
对照时另需注意：`write-hub` 视图渲染 `WriteHubPage.tsx` → `homePage/Bookshelf.tsx`，是**第二套作品库**。

| # | v4 稿元素 | 现有实现 | 差距 |
|---|---|---|---|
| 1 | 顶栏一行：问候 + 日期 + 今天字数 + 连续天数 | `HomeV2.tsx:150` 问候在 Hero 内；`Markline.tsx:33` 日期；`Markline.tsx:35-50` 今天/连续/累计/作品/近7天 | 🟡 位置差（问候未进顶栏）；**代码反而多出「累计万字」「作品 N 部」两项——v4 稿丢信息** |
| 2 | 稿纸主位：书名 + 章号 + 章节字数进度 + 正文摘录 + 停笔时间 + 横格/装订边 | `HomeV2.tsx:144-198` Hero：eyebrow「笔还热着」+《书名》+ 描述 + [进入作品] + 3D 精装书 | 🔴 **重大缺口**：无章号、无章节字数进度、无正文摘录、无停笔时间 |
| 3 | 「继续写」CTA（带章号） | `HomeV2.tsx:156` 「进入作品」 | 🟡 文案无章号，不可定位停笔段 |
| 4 | 「世界观 · 12 位角色」ghost 按钮 | 角色数在 `HomeV2.tsx:163-168` 的 chip 里；`:159` 按钮是「新建作品」 | 🟡 语义分散 |
| 5 | 书架：书脊竖排 + 活跃度分组（今天写过/进行中/闲置） | **首页无书架**（只有 `Book3D` 单本 + 左右切换 `HomeV2.tsx:200-226`）；书架在 `Bookshelf.tsx:57-83` 是平铺案卷卡 | 🔴 **重大缺口**。书脊形态在 `analysis/pages/AnalysisBookshelf.tsx:181-214`（`spineSize` / `.ws2-spine`）已存在，可直接抽为共享组件 |
| 6 | 右栏顶卡「一句话创作」 | `CreateBar.tsx` 有，但 `HomeV2.tsx:106` 把它放在 Hero **下方的全宽 section**，不是 330px 右栏卡 | 🟡 布局差，非功能差 |
| 7 | 「今天的事」· 回收伏笔（第 58 章埋下 · 已 26 章未提） | `Feed.tsx` **无此项**。但数据源存在：`backend/app/services/writing_context.py:82-106` `annotate_foreshadowing_age()` 返回 `age_chapters` | 🔴 缺口，**但有现成数据**（缺 story 级端点，见第二节） |
| 8 | 「今天的事」· 扫榜候选已生成 | `Feed.tsx:145-164` ✓ | 🟢 一致 |
| 9 | 「今天的事」· 记忆分析中 33% | `Feed.tsx:107-125` ✓（含 `第 n/m 章` 进度） | 🟢 一致 |
| 10 | 「今天的事」· ✓ 记忆已同步 · 1 小时前 | `Feed.tsx:5` 注释明写「同步完成后**不再保留完成记录（不长期占位）**」；`Feed.tsx:258` 无任务时整卡 `return null` | 🔴 **直接冲突**：v4 要的「已完成态」被现有产品纪律明文禁止，需用户拍板 |
| 11 | 右栏「近 7 天」迷你柱卡 | `Markline.tsx:67-83` 的 bars 现在嵌在顶栏统计行 | 🟡 位置差，数据 ✓ |
| 12 | 空状态「每个好故事，都始于一句话」+ 从一句话开始 / 导入长篇 | `HomeV2.tsx:178-197` ✓ | 🟢 基本一致（按钮文案为「新建作品」，无 ✦） |
| 13 | 整卡可点 + `↵` 继续写 + `Tab` 聚焦一句话创作 | `HomeV2` 无全局快捷键；`CreateBar.tsx:117-124` 只在输入框内处理 Enter/Tab | 🟡 缺口 |
| 14 | —（稿上没有）| `HomeV2.tsx:87-93` 模型未配置橙色提示条 `hv2-keybar` | 🟡 v4 稿缺该态，落地时应补 |
| 15 | —（稿上没有）| `Feed.tsx:290-326` 「创作动态」弹窗 + 分类筛选 chips | 🟡 v4 稿缺，落地时应保留 |

### 关于 `PrintingView.tsx`（任务特别指定）

**它不是 v4 稿纸元素的雏形，不要拿它当落地点。**
- `homePage/genWizard/PrintingView.tsx:1-7` 自述「全书规划生成视图（排印中）」，设计对齐 `docs/design/market-generating-view-v1.html`；
- `PrintingView.tsx:53-57` 三阶段「提交 → 编排概要/圣经/大纲 → 解析落盘」，配 `PrintingView.tsx:92-107` 实时字数/用时/ETA——是**建书向导的生成进度态**，与 v4 的「稿纸正文」无关；
- 引用核实：全仓 `grep PrintingView` 仅命中自身与 `printing.css`；`GenWizardModal.tsx:28-29` 实际 import 的是 `ProgressBlock` 与 `PlanResultView`。
- 结论：它是 genWizard 域内被 `PlanResultView` 取代的候选实现（两者都未接进 `GenWizardModal`，只有 `PlanResultView` 在 `GenWizardModal.tsx:905` 被用）。**建议不作为 v4 落地依赖。**

---

## 二、v4 落地路径（分步，可增量交付）

**先决决策（需用户拍板）**：v4 是重构 `home`（HomeV2），还是重构 `write-hub`（WriteHubPage），还是把两者合并成一个工作台？
我的建议：**合并**。当前侧栏有**两个独立入口**：`Sidebar.tsx:14-20` 的 `SIDEBAR_ITEMS` 里 `{key:'home', label:'工作台'}`
与 `{key:'write', label:'写作'}` 是两项；分别经 `App.tsx:179-181`（`navigate`）落到 `nav.view === 'home'`
（`App.tsx:323-338` → HomeV2）与 `'write-hub'`（`App.tsx:341-356` → WriteHubPage）。
即：**两个侧栏入口 → 两个视图 → 两套各自实现的作品库**，而 `App.tsx:300-309` 只是让 `write-hub` 与 `write`
两个 view 高亮同一个侧栏项。用户点「工作台」和点「写作」会撞见两套完全不同的书库——这本身就是体验缺陷。
**补充证据：合并是原设计意图（非铁证），不是新增诉求。** 三条同向证据：① `useStoryNavigation.ts:5` 把 `/` 定义为
「首页（**书架 + 一句话建书**）」，但 `home` 视图实际渲染的 HomeV2 **没有书架**（差距 #5）；② `:6` `/write` 注释是
「写作中枢」却实际扛了作品库，语义被撑开；③ `HomeV2.tsx:4` 自述含「**书墙**」而该元素不存在（`Feed.tsx:196-255` 是创作动态）。
**置信度**：三条都是代码注释，只能证明「意图曾是合并态」，**不能**证明「合并态该长什么样」——形态仍需产品负责人定（存疑 #1/#2）。
URL 已耦合（`viewFromPath:35-36`、`VIEW_TO_PATH:46-55`），`/` 与 `/write` 语义变更会影响可分享链接——采纳 08 的灰度方案：
view 枚举与路径映射先不动，只把 `navigate('home')` 改为 `setView('write-hub')` 单行验证。

### Phase 0 · 前置（0.5 天，零视觉风险）
完成第四节 Step 1（补全 dark/sepia 皮肤的品牌色 token）。原因：v4 的 `.ms` 横格纹理（`workbench-v4.html:55-58`）、
`.btn-primary` 渐变（`:99`）、`.create` 卡渐变（`:148`）全部依赖 `--c-brand*`；地基不补，新组件在夜读黑下就是错的。

### Phase 1 · 抽共享件，不动 HomeV2（1-2 天，可独立验收；新建 `frontend/src/components/workbench/`）
1. `SpineShelf.tsx`（书脊书架）——把 `AnalysisBookshelf.tsx:29-36` 的 `spineSize` + `:181-214` 的 `Spine` 抽为公共组件，
   复用已在用的 `hv2-c0..c5` 渐变（`home-v2.css:343-348`）。**这是最省力的一块，代码已存在，只是被埋在分析页里。**
2. `ManuscriptCard.tsx`（稿纸卡）——**字数进度无需正文**：`ChapterOut.word_count`（`backend/app/schemas/chapter.py:38`）
   + `getChapterWordCount(storyId)`（`stories.ts:95`）即可出 v4 的 `2,050/2,200 字`。
   ⚠️ **正文摘录禁用 `listChapters`**：该端点每章都返回 `novel_content`（`chapter.py:37`），且 `routers/chapters.py:56-63` 还
   `selectinload` messages/images——210 章长篇 ≈ 整本下载（数 MB）。**须新增轻量端点** `GET /api/stories/{id}/last-chapter`，
   返回 `{id, chapter_number, title, word_count, excerpt}`（`html_to_plain` 照抄 `writing_context.py:26-34`）；Phase 1、3 共用，故不能再声称「零后端」。
3. `WorkbenchHead.tsx`（顶栏一行）——复用 `Markline.tsx` 已有 props，**保留**累计万字/作品数（v4 稿丢了，别跟着丢）。
验收：三个组件单独渲染，三套皮肤截图通过。**此时 HomeV2 完全未改。**

### Phase 2 · HomeV2 内并联上线（1 天）
在 `HomeV2.tsx:97-115` 的 `<main className="hv2-main">` 外增加布局开关（localStorage `home.layout`）：
`'v4' | 'classic'`，默认 `'v4'`，classic 走现有 `Hero + CreateBar + Feed` 分支。
**先并联不删旧**——现有 Hero 的 3D 精装书是唯一的作品身份识别手段，v4 稿纸卡没有封面，直接替换会让「同一部作品在两个视图长得完全不同」，
反而加深「每个页面一套样式」。建议稿纸卡左上加一枚 40×56 的封面缩略（复用 `mangaThumbUrl` + `hv2-c0..c5`）。

### Phase 3 · 右栏收敛（1 天）
- `CreateBar` 从 `HomeV2.tsx:106` 挪进右栏，外包一层 `.rcard`：只改位置 + 加包装，**不动 CreateBar 内部**。
- `Feed` 增加「伏笔回收」行：复用 `getWritingContext(lastChapterId)`（`lib/api/writingContext.ts:34`）取 `pending_foreshadowing[0]`
  （已按 `age_chapters` 降序，`writing_context.py:105`）。⚠️ **但 `lastChapterId` 同样只能由 `listChapters` 得到**（大纲 `OutlineNode.id` 是
  客户端字符串 id、非章节 id，`outlines.ts:8-13`）→ **复用 Phase 1 那个轻量端点**（令其一并返回 `id`），故 Phase 3 亦非纯前端。
- 拍板项：`Feed.tsx:5` 的「不保留完成记录」纪律是否放开（对应差距 #10）。

### Phase 4 · 合并 write-hub（待 Phase 3 验收后）
HomeV2 具备书架后，`WriteHubPage` 退化为「三种稿纸新建入口」的轻页，或直接并入 v4 右栏。
**不要在 Phase 1-3 之前动它**，否则同时改两个入口，回归无法归因。

**合并成本修正（比预期便宜）**：若选 `Book3D` 作合并后书架，**无需迁移逻辑**——`useStoryShelf.tsx:186-201` 已 return 全部
写操作，而 `HomeV2.tsx:118` 已渲染 `{shelf.dialogs}`，其中 `useStoryShelf.tsx:150-184` 已挂载 `EditTitleModal`:173 /
`NewStoryDialog`:159 / `ImportNovelDialog`:165 / `ConfirmDialog`:174 与封面 `<input type=file>`:152。**净差 = 3 行 onClick + 1 个导出三格式下拉**（唯一需新建 UI，照 `Bookshelf.tsx:168-201`；此条与 08 口径统一）。

**成本判断**：Phase 0 立即可做（补 token，零依赖零风险）；Phase 1 可立即做但**需同批加一个轻量后端端点**（见上，约半天）——不再是无依赖；Phase 2-3 需一次拍板（布局默认值 + Feed 纪律）；Phase 4 需等前序验收。

---

## 三、v3 归档建议

**确认 v3 已被取代**：v4 时间更晚（9/5 17:25 vs 12:07）、自称「UX 重做」（v3 是「UI 重做」）、共用同一套 `--c-*` token
（`workbench-v3.html:9-27` 与 `workbench-v4.html:8-26` 逐值一致）。建议将 `docs/design/workbench-v3.html` 移入
`docs/design/archive/`，不删除（保留决策轨迹）。

**v3 里有、v4 丢了但值得保留的三处**：

| 项 | v3 位置 | v4 现状 | 建议 |
|---|---|---|---|
| 每本书的 meta 常驻（`36 章 · 7.1 万字` + 状态点 `warn/ok/idle`） | `workbench-v3.html:320-334` | 降到书脊 hover tooltip（`workbench-v4.html:139-143`） | 🟡 **触屏与键盘用户拿不到**。建议书脊下方常驻 1 行小字（或 `aria-label` 补全） |
| 预警带数量：`⏳ 3 条伏笔超 10 章未回收` | `workbench-v3.html:217` | 只剩最老 1 条（`workbench-v4.html:246`） | 🟡 建议右栏标题带计数「今天的事 · 2」，保留「共 N 条」的紧迫感 |
| 3D 封面作为作品身份 | `workbench-v3.html:57-67`（132×186 立体书封 + hover 抬起） | 稿纸取代封面，无封面元素 | 🔴 现有 `Book3D`（`HomeV2.tsx:232-266` + `home-v2.css:326-359`，含 `useTilt`）是成熟资产，**v4 应吸收为稿纸卡上的小封面**，否则该组件会被弃用、3D 书封能力白丢 |

其余（v3 的「昨更 4,200 字」→ v4 顶栏 ✓；v3 右栏「进行中/历史建书」两块 → v4 合并为「今天的事」✓）为**有意的信息收敛**，无需保留。

---

## 四、设计 token 收口方案（具体步骤）

### 4.0 先修正问题规模（重要）

我按「规则选择器是否在 TS/TSX 中被引用」逐条核过 `analysis/world-v2.css`（669 行）：

| 指标 | 落在**零引用选择器**上 | 仍在生效 |
|---|---|---|
| 含色值规则数 | 77 条 | 8 条 |
| 色值出现次数 | 106 / 118（**90%**） | 12 / 118 |
| 去重色值 | 72 / 79 | 8 / 79 |

零引用家族：`character-*`（44 个类，`world-v2.css:468-620`）、`entity-workspace-*`（`:387-466`）、`wb-doc*`（`:178-207`）、`pm-*`。
成因：人物页抽屉已改为 Tailwind + `--c-*` 重写（`worldDetail` 相关改动），CSS 侧未同步清理。
（口径说明：脚本按选择器类名做引用匹配，`.current` 这类通用后缀有 1-2 处误判，即真实死规则 ≥76 条，不影响量级结论。）

**结论：这 79 个色值不是「79 个要收口的地方」，而是「76 条要删的规则 + 8 条要收口的规则」。**

### Step 1 · 补全皮肤 token（最高优先，1 小时，纯增量）

`:root[data-skin='sepia']`（`index.css:691-715`）与 `:root[data-skin='dark']`（`index.css:718-742`）
只重声明了中性色（`--c-bg/surface/surface-soft/border/border-strong/text/text-soft/text-mute`），
**完全没有重声明品牌色**。而 `--c-brand-faint: #ecfdf5`（`index.css:172`）是全站约 30 处高亮底/焦点环的来源
（`home-v2.css:488,505` `home-v2.css:74,104`、`world-v2.css:60,172,227`、`write-page-v2.css:342,575`、`market-v2.css:70,247,265` …）。

**这是一个正在生效的真 bug**：夜读黑皮肤下 `.hwz-input:focus { box-shadow: 0 0 0 3px var(--c-brand-faint) }`（`home-v2.css:505`）
会画出**一圈接近白色（#ecfdf5）的光晕**；`.create`/`.mk2-pod.lead` 的渐变尾端也会变成亮薄荷块。
`--c-brand-soft: #d1fae5` 同理（`index.css:171`，用于 `blueprint-modal.css:218` 的 `focus-visible` 外环）。

动作：在两个皮肤块各补 `--c-brand` / `--c-brand-hover` / `--c-brand-soft` / `--c-brand-faint` /
`--c-brand-brown` / `--c-brand-brown-hover` / `--c-brand-brown-soft` / `--c-danger` / `--c-warning` / `--c-info`。
另：`--hv2-amber` / `--hv2-amber-faint` 现在裸声明在 `home-v2.css:7-13` 的 `:root`，不随皮肤走，
而 `--hv2-ease` 被 `world-v2.css:19,28,34` 等使用——**建议一并迁到 `index.css` 的皮肤块，作为 token 单一来源的第二梯队**。

验证：切「夜读黑」，逐项检查上列 5 个文件；**验收标准是白晕消失**，不是「看起来还行」。

### Step 2 · 写映射表，而不是直接替换

把仍在生效的 8 处按语义分桶（不要按色值分桶，同值不同语义必须走不同 token）：

| 现值 | 出现位置 | 应收敛到 |
|---|---|---|
| `#f0fdf4` | `.ws2-go` 文字（`world-v2.css:70`） | `--c-text-on-brand`（建议新增，value `#ffffff`，因为 `.brand-button` 用的是 `#fff`，两者必须统一） |
| `#0f7657` / `#0e7354` / `#0f7a59` / `#147657` / `#116f53` / `#0f7a59` / `#17805e` / `#167658` + `#ecfdf5`/`#f0fdf4` 底 | 绿系共 18 个近似值 | `--c-brand-hover` / `--c-brand` / `--c-brand-faint` / `--c-brand-soft` 四个 |
| `#992722` 系（`#292722`/`#302e29`/`#2a2823`…） | 墨色文字 | `--c-text` |
| `#8a8376`/`#766f63`/`#9a9284`/`#aaa294`/`#615b51`… | 次级文字 | `--c-text-soft` / `--c-text-mute` |
| `#fffdf9`(×5)/`#faf9f5`/`#f6f3eb`/`#f1ede5` | 卡片底 | `--c-surface` / `--c-surface-soft` |
| `#e8e2d5`/`#ebe5d9`/`#ded6c7`/`#e4ddcf`/`#ebe5da` | 描边 | `--c-border` / `--c-border-strong` |
| `#dc2626`（×3） | 错误文字 | `--c-danger`（`index.css:180` 的 `#ef4444`；注意这会改变色相，需单独确认） |

映射表写进 `DESIGN.md` 后**才算完成 Step 2**。

### Step 3 · 先删死代码，再迁移活规则（分两个 PR）

- PR-A（低风险，占收益 90%）：删除 `world-v2.css:178-207`（`wb-doc*`）、`:387-466`（`entity-workspace-*`）、`:468-620`（`character-*`）、
  以及零引用的 `pm-*`。验证：删前删后逐页截图 diff，**analysis 各页面（bookshelf / overview / graph / foreshadowing / conflicts / 人物详情）应完全一致**；不一致 = 该选择器其实活着，回滚单条。
- PR-B（需人工，占收益 10%）：仅改 8 条活规则。**每批 ≤ 10 个值**，逐行手改（禁用批量 sed——同值不同语义）。
  `.ws2-go` 一并按 Step 4 收敛为 `.brand-button`，此时它自然消失。

### Step 4 · 三套按钮长相收敛（改动面最小的一步）

现状三套：

| 长相 | 位置 | 特征 |
|---|---|---|
| 主应用 | `index.css:266-278` `.brand-button` | 8px 直角 + 纯 `--c-brand` + 无渐变 |
| 分析书架 | `world-v2.css:70` `.ws2-go` | 999px 胶囊 + `linear-gradient(150deg, var(--c-brand-hover), var(--c-brand))` + 定制阴影 |
| 人物页 | `world-v2.css:451-465` `.entity-workspace-actions button` | 米色描边 + 硬编码绿字 `#0f7657` |

后两者已确认：`.entity-workspace-*` **是死代码**（Step 3 PR-A 直接删除）；`.ws2-go` 只有 1 个调用点（`AnalysisBookshelf.tsx:250`）。
所以「三套长相」实际只需处理**一个调用点**：把 `AnalysisBookshelf.tsx:250` 的 `className="ws2-go"` 换成
`className="brand-button ..."`（并把胶囊/渐变改为 8px 直角）。

**但这里有一个设计决策要拍板**：v4 稿自己的 `.btn-primary`（`workbench-v4.html:96-102`）就是 **11px 圆角 + 渐变**，
即 v4 站在 `.ws2-go` 这一侧。若照 v4 落地，则应反过来——把 `.brand-button`（8px 直角）升级为
`.btn-primary`（渐变圆角），扩展现有 class 而非新建体系；同时收敛 `home-v2.css:77` `.hv2-cta`、`.wr2-new`、`.mk2-*`。
**建议：以 v4 的 `.btn-primary` 为唯一主按钮规范，改写 `index.css` 的 `brand-button`，保留 class 名**（避免动 10 处调用点）。

### Step 5 · 加护栏

`package.json` 增 `"lint:color": "node scripts/check-hardcoded-colors.mjs"`，规则：**新增/修改文件硬编码色值 = 0；存量文件只准减不准增**（白名单锁当前数字）。
`index.css` 的 `:root` 声明块豁免（那里本来就是定义值的地方）。

### Step 6 · 验证三件套（每一步都要跑）

1. `git diff` 确认 CSS 变更仅在声明**右侧**，无选择器/属性增删；
2. 三皮肤 × 三页面（首页 / 分析书架 / 人物页）截图对比，允许的唯一 diff 是「原本就错的区域」；
3. 复跑统计脚本，uniqueness 下降曲线写进 PR 描述。

---

## 五、可访问性与三态检查

对比对象：**首页 HomeV2** vs **分析书架 AnalysisBookshelf**（两者都是「作品列表 + 主操作」结构，可比性最高）。

| 维度 | 首页 HomeV2 | 分析书架 AnalysisBookshelf | 判定 |
|---|---|---|---|
| focus 态 | 只有输入框有：`home-v2.css:387`（`:focus-within`）、`:488`/`:505`（`.hwz-ta/.hwz-input:focus`）。主 CTA `.hv2-cta`/`.hv2-ghost`（`:77-97`）**无 focus-visible** | `world-v2.css` **669 行 0 条 focus 规则**，全靠浏览器默认 | 🔴 两者都不达标。`write-hub-v2.css:129` 已有正确写法（`outline: 2px solid var(--c-brand); outline-offset: 1px`）——**应提为全局规范，不要逐页补** |
| 键盘可达 | 🔴 `.hv2-book3d` 是带 `onClick` 的 `<div>`（`HomeV2.tsx:237`，`home-v2.css:328` `cursor:pointer`），无 `tabIndex`/`role`/`onKeyDown` → **3D 书封无法键盘进入，无屏幕阅读器语义** | 🟢 书脊是 `<button>`（`AnalysisBookshelf.tsx:197-210`） | 首页须修 |
| 选中态语义 | n/a | 🟡 `.ws2-slot.on` 只有视觉（`world-v2.css:39`），button 上**无 `aria-pressed`/`aria-current`**（`:196-210`） | 建议补 |
| loading | 🟡 有（`HomeV2.tsx:63-74`），无 `role="status"` / `aria-busy` | 🟡 有（`:125-129`），无 `role="status"` | 全仓仅 7 处 `role="status"`（`GenWizardModal.tsx:524,529,558,947`、`FactExtractionBanner.tsx:63`、`CreateBar.tsx:138`、`AssistantPanels.tsx:99`），**两个 loading 态都不在其中** |
| empty | 🟢 有（`HomeV2.tsx:178-197`），文案好 | 🟢 有（`:137-143`） | 达标 |
| error | 🔴 **缺失且与空态混淆**：`useStoryShelf.tsx:46-49` 失败时只 `toast.error` + `stories=[]`，界面退化成「每个好故事，都始于一句话」——用户以为没作品。另 `HomeV2.tsx:59` 记忆状态拉取失败仅 `console.warn`，但 `:167` chip 显示「作品记忆待同步」，**把请求失败伪装成未同步**（会引导用户重复触发无意义同步） | 🟢 有 + 重试按钮（`:130-136`，`.retry` 样式 `world-v2.css:76-77`） | 🔴 首页须补 error 分支；chip 需区分「失败/未同步」 |
| 进度播报 | 🔴 `Feed.tsx` 的进度（`:264-269`）无 `aria-live`，屏幕阅读器听不到「记忆分析 33%」 | n/a | 建议 `role="status" aria-live="polite"` |

**一句话**：分析书架的三态做得比首页好（它是三者齐备的），但它也**完全没有 focus 规范**；
首页的问题在 error 与键盘可达。**修复顺序：全局 focus 规范（一次）→ 首页 error 分支 → Feed 的 aria-live。**

---

## 存疑 / 需用户拍板

1. **工作台合并策略**：侧栏「工作台」(`Sidebar.tsx:15`) 与「写作」(`Sidebar.tsx:16`) 两个入口、`home` 与 `write-hub` 两个视图是否合并为一个？合并是本次「统一体验」的最大杠杆，但改动面也最大。
2. **v4 稿纸卡的封面**：v4 无封面。是否允许在稿纸卡上放小封面缩略以保留作品身份（并可继续复用 `Book3D` 资产）？
3. **`Feed.tsx:5` 的纪律**：「同步完成后不再保留完成记录」是产品决策还是实现偷懒？v4 的「✓ 记忆已同步 · 1 小时前」需要放开它。
4. **主按钮规范**：以 v4 的「渐变 + 11px 圆角」为唯一规范（覆盖现有 `.brand-button` 8px 直角），还是保留直角？
5. **`#dc2626` → `--c-danger` (#ef4444)**：色相会变，错误色是否接受统一？
6. **`world-v2.css` 死代码删除**：`character-*` / `entity-workspace-*` 家族确认废弃了吗？（若是「等以后再接回来」的预留，则不能删，收口成本回到 79 个色值。）

---

## 附：交叉引用与分工

- **`docs/reviews/08-build-paths-ia.md`**（gstack-product-reviewer）：承担「入口/视图/路由怎么收、影响面与回滚点 + 建书四路径统一」；本报告只出「合并后的目标形态 + v4 视觉方案 + token/a11y 落地」，两份交叉引用、不重复写同一段。
- **`PrintingView.tsx` + `printing.css` 的删除**：经双方独立核实为零引用未跟踪文件，**统一由 08 报告提出，本报告不重复提**（本报告第一节仅记录「它不是 v4 稿纸雏形」这一设计判定）。

