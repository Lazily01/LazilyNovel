# 设计系统审视报告

## 一句话结论
Token 地基很扎实（`--c-*` 单一来源 + 三套皮肤 + shadcn 语义变量），但**表层实现严重碎片化**：analysis 子系统与主应用并存多套样式范式，world-v2.css 中 `character-*`/`entity-workspace-*` 直接硬编码约 79 个十六进制色值、绕过 token，导致同一产品里存在「多套设计语言」且**不随皮肤切换**——这正是你最反感的问题，已真实发生。

---

## 关键发现（按 P0 → P2 排序）

### P0 · analysis 人物工作台硬编码色值，脱离 token 且不跟随皮肤
- `frontend/src/analysis/world-v2.css:386-466`（`.entity-workspace-*`）、`468-631`（`.character-*`）
- 证据：`.entity-workspace-drawer { background:#faf9f5; border-left:1px solid #e8e2d5 }`、`.character-filter:hover { color:#0e7354 }`、`.entity-workspace-actions button { background:#fffdf9; border:1px solid #ded6c7; color:#625c51 }`。共 **79 个唯一硬编码 `#hex`**（去重计数），其中绿品牌色用了 `#0f7657/#0f7a59/#147657/#0e7354` 四种，与全局 `--c-brand:#10b981` 全部不一致。
- 为什么是问题：主应用已实现 `data-skin='sepia'|'dark'` 换肤（index.css:691-742 重声明 `--c-*` 与 `--color-stone-*`），但这些类用字面量，切换皮肤时**人物抽屉/档案卡仍是米色亮底**；在 dark 皮肤下与全局暗色严重割裂。
- 建议：把 `.character-*`/`.entity-workspace-*` 全部改用 `var(--c-surface)/var(--c-border)/var(--c-text)/var(--c-brand)`；绿色的 hover 统一指向 `--c-brand-hover`，消除多套绿。

### P0 · 两套并存的设计语言（同一语义按钮多种视觉）
- 主应用主按钮：`index.css:266` `.brand-button`（圆角 8px、emerald 阴影、白字）；弹窗用自研 `AppModal`（`AppModal.tsx:89` 用 `bg-white border-stone-200` 原始 Tailwind）。
- analysis 内至少 **3 种按钮语言**：
  1. radix `Button`（`analysis/components/ui/button.tsx`，`bg-primary` token 化，被 MapPage/GraphPage/WorldStructureEditor 等大量使用）；
  2. `world-v2.css:70` `.ws2-go`（胶囊渐变 `linear-gradient(150deg,var(--c-brand-hover),var(--c-brand))`、圆角 999px、阴影带 `rgb(5 150 105)`）；
  3. `.character-*`/`.entity-workspace-actions button`（圆角 8px、米色底、硬编码 `#0f7657` 绿）。
- 证据：同为「主操作按钮」，主应用是 8px 直角 emerald，analysis 书架页是胶囊渐变，人物页又是米色描边——形状/阴影/绿色调三者皆不同。
- 为什么是问题：用户明确反感「每个页面一套样式」，目前已是事实。
- 建议：收敛为单一按钮组件（analysis 已有 token 化的 radix `Button`，可直接作为统一出口），world-v2 的 `.ws2-go`/`.character-*` 按钮改为复用它或封装语义变体。

### P1 · `--hv2-*` token 定义在主应用，被 analysis 跨目录依赖
- `components/home/v2/home-v2.css:9` 定义 `--hv2-amber/--hv2-ease/--hv2-shadow-2/3`；`analysis/world-v2.css` 大量消费（如 line 11、19、34、53、70）。
- 证据：`frontend/src/analysis/pages/AnalysisBookshelf.tsx:13` 直接 `import '../../components/home/v2/home-v2.css'`——analysis 反向 import 主应用的 home 样式只为拿到这几个变量。
- 为什么是问题：analysis 本应是「自成一体的第二子系统」（自带 api client / store / radix），却隐式依赖主应用 home 组件的 CSS 加载；home-v2.css 若改文件名/变量名，analysis 静默失效。
- 建议：把 `--hv2-*` 上提到 `index.css`（与其它 token 同处单一来源），双方都从那里取。

### P1 · 全局 CSS 按 feature 各自 import，无单一设计入口
- 证据（Grep 全量 import 语句）：除 `main.tsx→index.css` 外，另有 `home-v2 / market-v2 / world-v2 / lab-v2 / health / write-page-v2 / write-hub-v2 / printing / blueprint-modal / style-template-modal` 等 **12+ 个独立 `-v2`/功能样式文件**，分别被对应页面 ad-hoc 引入。
- 为什么是问题：token 层共享（这点做得好），但 surface 层是「一功能一文件」有机生长，缺乏统一收纳，维护者无法一眼看全设计语言，容易再次分化。
- 建议：保留 token 在 index.css，将各 feature CSS 按「基础组件 / 布局 / 页面」分层归并，减少并行 `-v2` 文件数量。

### P1 · spaceTheme.ts 自带暗色科幻调色板，与皮肤系统无关
- `analysis/lib/mapRenderer/spaceTheme.ts:5-26`：`bg:'#0a0e1a'`、`nodeFill:'#4fc3f7'`、typeColors 等全部硬编码。
- 为什么是问题：地图可视化的独立主题有其合理性，但科幻小说地图在任何皮肤（含 sepia/dark）下都固定深蓝，与整体换肤体验割裂；且颜色不可经 token 调整。
- 建议：至少把背景/主节点色接到 `--c-*` 或新增 `--map-*` token，保证暗皮肤下不刺眼、sepia 下有协调。

### P2 · `.dark` class 块是死代码
- `index.css:115-148`：注释自承「目前无 JS 会加 .dark 类，此块为兼容预留」，全站换肤走 `data-skin`。
- 建议：删除或接上机制，避免后续维护者误以为 `.dark` 生效。

### P2 · 主应用 `brand-button`/`ghost-button` 缺少显式 focus 态
- `index.css:266-293`：只有 `:hover`，无 `:focus-visible`。`.character-*`/`.entity-workspace-actions button`（`world-v2.css:451-465`）同样只有 hover 无 focus 样式。
- 为什么是问题：键盘可达时焦点环不可见，违反你重视的无障碍。
- 建议：统一补 `:focus-visible` 环（radix Button 已有 `focus-visible:ring-ring/50`，可作为范本）。

### P2 · 设计稿与实现脱节、无唯一真相源
- 证据：`docs/design/` 并存 `workbench-v3.html` 与 `workbench-v4.html`（同日 9/5）、`blueprint-modal-v1~v6`、`lab-redesign-v1`、`market-generating-view-v1` 等十余份；另有未跟踪目录 `design-previews/2026-09-09-worldbuilding-redesign/`（index.html）。
- 对齐：未提交改动集中于 9/9–9/11 的「世界观重构」，与 `design-previews/2026-09-09-worldbuilding-redesign` 时间吻合，说明 v3/v4 大概率已被该预览取代却仍躺在 docs/design 当「当前」。
- 建议：明确标注每份稿的状态（草稿/已废弃/当前真相），只保留一份权威稿，其余归档。

---

## 值得肯定
- **Token 地基优秀**：`index.css:79-183` 用 shadcn 语义变量映射到 `--c-*`，`:root` 单一来源；三套皮肤（默认/sepia/dark）通过重声明 `--c-*` 与 `--color-stone-*` 实现（`:691-742`），且 `.bg-white` 被重映射到 `--c-surface`（`:845`），思路正确。
- **analysis 的 `ws2-*`/`wb-*`/`pm-*` 已 token 化**：普遍用 `var(--c-surface)/var(--c-border)/var(--c-text)/var(--c-brand)`，随皮肤自洽。
- **无障碍底线到位**：`index.css` 有 `prefers-reduced-motion` 全局降级（`:186`）；`AppModal.tsx` 实现了 `role/aria-modal`、ESC 关闭、焦点移入/还原、点遮罩关闭；radix Dialog 自带焦点陷阱。
- **组件收敛有进展**：`EntityCardDrawer.tsx` 已改为薄壳，复用主应用 `EntityModal`，而非再造抽屉。

---

## 存疑 / 需人工确认
1. `.pm-modal`（`world-v2.css:232`）与 `EntityModal` 当前是否仍为「两套人物弹窗」，还是 `EntityCardDrawer` 改造后旧路径已失效？（建议确认能否删除 `.pm-*` 旧实现）
2. analysis 的 radix `ui/`（button/dialog/select/dropdown-menu…）与手写 `world-v2.css` 类是否长期并存，还是过渡期？决定收敛方向。
3. `design-previews/2026-09-09-worldbuilding-redesign/index.html` 是否为当前权威稿、workbench v4 是否可归档——需你确认产品意图。
4. `.character-*` 用 `-apple-system…` 无衬线（`world-v2.css:470`），而产品其它标题用衬线 `--font-display`，是否为有意为之的「工作台」风格差异，还是疏漏。
