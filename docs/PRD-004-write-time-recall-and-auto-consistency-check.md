# PRD: 边写边召回 + 写后主动体检（Now 阶段）

> **状态**：待实施
> **优先级**：P0 -- Golden Workflow 主动化
> **来源**：Product Manager agent 评审 (2026-08-08)
> **预估工期**：3-4 天
> **实施者**：待分配
> **关联**：服务 PRODUCT_STRATEGY.md「Golden Workflow」第 3-4 步；与 PRD-001（测量）协同

---

## 0. 现状确认（已读代码，实施者无需重复确认）

| 组件 | 文件 | 现状 |
|------|------|------|
| 对话记忆注入 | `backend/app/services/memory_inject.py` | 已改语义检索优先（`search_graph`），降级关键词匹配。**仅在 AI 对话时触发**，编辑器写作时不感知图谱 |
| 图谱检索 | `backend/app/services/graph_search.py` | `search_graph(story_id, query, num_results)` 统一入口，向量+BM25 混合 + cross_encoder/rrf 降级 + mmr 去重。可直接复用 |
| 世界状态 | `graph_search.py` `get_story_world_state` | 60 秒缓存，含 characters/foreshadowing/conflicts/events |
| 编辑器 | `frontend/src/components/WritePage.tsx` | Tiptap，已有 `selectionUpdate` 监听（`syncSelection`，L162-169）+ `onCheckCharacter` 选中角色名触发快照弹层（**光标召回的现成先例**）+ `handleEditorUpdate` 触发 `debouncedSave` |
| 右侧面板 | `frontend/src/components/writePage/AssistantPanels.tsx` | 双 Tab：`chat`(对话) / `analysis`(MemoryDashboard 扁平信息流)。已有半成品 `autoChecking`：默认关、仅切章节触发、同章只查一次（L188 `lastAutoChapter` bug） |
| 一致性检查 | `frontend/src/components/writePage/ConsistencyPanel.tsx` | 手动点按钮 → `consistencyCheck(chapterId)`。4 态完整、按严重度分组、每条有「定位/AI修稿/复制」。`requestTokenRef` 防串章。无结果缓存（每次重查） |

**关键缺口：**
- 写作时编辑器不感知故事记忆 → 作者只能靠记忆或手动翻查（违背 Golden Workflow「让记忆在写作时就在眼前」）
- 一致性检查是**被动**触发（等用户点按钮）→ 写完后冲突不会主动浮出，作者往往写完整章才想起来查
- 半成品 `autoChecking` 有 bug 且默认关，等于没做

---

## 1. 目标与非目标

### 1.1 目标（Outcomes，不是 Outputs）

| # | 目标 | 衡量方式 |
|---|------|---------|
| G1 | 作者写到某个角色/伏笔/事件时，相关记忆**自动浮现在侧边栏**，无需主动搜索 | 召回命中率 + 作者查看率（PRD-001 埋点可采） |
| G2 | 写完一段停下来时，系统**主动体检**并主动提示冲突，而非等用户点按钮 | 自动体检触发次数 vs 手动触发次数；high 严重度提醒的点击查看率 |
| G3 | 体检结果**复用**，手动打开面板不重复查 | 缓存命中率；同章重复检查 API 调用数下降 |

### 1.2 非目标（本期不做）

- 不补编辑器（情景 A 已确认 Tiptap 够用）
- 不做全章实时校验（每打一个字就查，成本不可接受）
- 不做跨章一致性（本期只体检当前章）
- 不做召回结果的 LLM 改写建议（那是 ConsistencyPanel 的 AI 修稿职责，召回只负责「呈现相关记忆」）
- 不新增独立 Tab/面板（避免界面碎片化，嵌在现有分析 Tab 内）
- 不动 PRD-001 的埋点（但会在召回/体检触发点预留 `track()` 调用位）

---

## 2. A2 边写边召回 -- 技术方案

### 2.1 核心思路

```
光标静止 1.2s + 当前段落文本变化 > 4 字
  → 取光标所在段落 + 前一段（截 300 字）
  → POST /api/stories/{id}/recall
  → 侧边栏分析 Tab 顶部「当前写作 · 相关记忆」区呈现
```

**为什么不每次击键都查：** `search_graph` 走 Graphiti 向量+BM25+rerank，单次 0.5-1.5s。每次击键查会拖垮写作节奏 + LLM/embedding 成本失控。**触发时机是关键设计决策。**

### 2.2 后端：新增召回端点

**文件**：`backend/app/routers/graph.py`（或新建 `backend/app/routers/recall.py`，二选一，建议复用 graph.py）

```
POST /api/stories/{story_id}/recall
Body: { "context": str, "chapter_id": int, "cursor_pos"?: int }
Resp: {
  "characters": [ { "name", "summary", "labels", "uuid", "hit_snippet" } ],   # 命中的角色
  "foreshadowing": [ { "name", "summary", "status", "uuid" } ],              # 命中的未解伏笔
  "related_facts": [ { "fact", "source_node_name" } ],                       # 命中的关系边
  "elapsed_ms": int,
  "degraded": bool                                                            # 是否降级（图谱慢/空）
}
```

**实现要点：**

```python
# backend/app/services/recall_service.py（新建）
async def recall_for_context(
    story_id: int, context: str, *, timeout: float = 2.0, max_items: int = 6
) -> dict:
    """写作时上下文召回：复用 search_graph，精简返回。

    与 memory_inject 的区别：
    - memory_inject 注入 system prompt（给 LLM 看），返回纯文本
    - recall 返回结构化实体（给人看，带 hit_snippet 命中依据）
    """
    if len(context.strip()) < 8:
        return _empty()

    from app.services.graph_search import search_graph
    import asyncio

    try:
        result = await asyncio.wait_for(
            search_graph(story_id, context, num_results=12),
            timeout=timeout,
        )
    except Exception:
        return _empty_with_degraded()

    # 分类：nodes 按 labels 拆角色/伏笔；edges 取 fact
    characters, foreshadowing, facts = _classify(result, context)
    return {
        "characters": characters[:3],
        "foreshadowing": foreshadowing[:2],
        "related_facts": facts[:3],
        "elapsed_ms": ...,
        "degraded": False,
    }
```

**`_classify` 关键：** 对每个返回 node，若其 `name` 或 `summary` 出现在 `context` 中，标记 `hit_snippet`（命中的上下文片段，前端高亮用）。这是「为什么召回这个」的依据，作者才会信任。

**性能：** 复用 `search_graph` 的 cross_encoder 降级机制（已实现）。timeout 2s（比 memory_inject 的 1.5s 略宽，因为非阻塞路径）。超时返回 `{degraded: true, ...空}`，前端静默。

### 2.3 前端：召回 hook + 侧边栏呈现

#### 2.3.1 `useWritingRecall` hook

**文件**：`frontend/src/components/writePage/useWritingRecall.ts`（新建）

```typescript
interface RecallResult {
  characters: Array<{ name: string; summary: string; uuid: string; hit_snippet?: string }>;
  foreshadowing: Array<{ name: string; summary: string; status: string; uuid: string }>;
  related_facts: Array<{ fact: string; source_node_name: string }>;
  degraded: boolean;
}

export function useWritingRecall(opts: {
  editorRef: React.RefObject<EditorInstance | null>;
  storyId: number;
  memoryReady: boolean | null;
  onRecallCharacter?: (name: string) => void;   // 复用现有 onCheckCharacter
}): {
  recall: RecallResult | null;
  loading: boolean;
} {
  // 监听 selectionUpdate + update
  // debounce 1200ms
  // 条件：memoryReady === true && 段落文本变化 > 4 字 && 文本 > 8 字
  // 取文本：光标所在段落 textContent + 前一段，截 300 字
  // 本地 memo：相同查询文本 30s 内不重复请求
  // 章节切换时清空 recall
}
```

**触发逻辑伪代码：**

```typescript
const debouncedRecall = useMemo(
  () => debounce(async (text: string) => {
    if (text.length < 8) return;
    if (memoRef.current.has(text)) { setRecall(memoRef.current.get(text)); return; }
    setLoading(true);
    try {
      const r = await api.post(`/stories/${storyId}/recall`, { context: text, chapter_id: currentChapterId });
      setRecall(r);
      memoRef.current.set(text, r);  // 30s TTL
    } catch { /* 静默 */ }
    finally { setLoading(false); }
  }, 1200),
  [storyId, currentChapterId]
);

// editor.on('selectionUpdate') + editor.on('update')
const handler = () => {
  const ed = editorRef.current; if (!ed) return;
  const { $from } = ed.state.selection;
  const paraText = $from.parent.textContent;
  const prevParaText = $from.before($from.depth - 1) ...; // 前一段
  const ctx = (prevParaText + ' ' + paraText).slice(0, 300);
  if (ctx === lastCtxRef.current) return;          // 文本未变不触发
  if (Math.abs(ctx.length - lastLenRef.current) < 4) return; // 变化太小
  lastCtxRef.current = ctx; lastLenRef.current = ctx.length;
  debouncedRecall(ctx);
};
```

**接入 WritePage.tsx：** 在 `handleEditorReady` 的 `syncSelection` 旁，或独立注册 `editor.on('selectionUpdate', recallHandler)` + `editor.on('update', recallHandler)`。复用现有 editor ref，不改编辑器内核。

#### 2.3.2 侧边栏「当前写作 · 相关记忆」区

**文件**：`frontend/src/components/writePage/RecallPanel.tsx`（新建，约 80 行）

**位置**：`AssistantPanels.tsx` 的分析 Tab（`MemoryDashboard` 之上），sticky 顶部。

```
┌─ 分析 Tab ────────────────────┐
│ ┌─ 当前写作 · 相关记忆 ─────┐ │  ← 新增，有结果才展开
│ │ 💡 召回中… / 无相关记忆    │ │     loading=小 spinner
│ │                           │ │     空=折叠成一行灰字
│ │ 👤 林夜寒  现状:重伤未愈   │ │
│ │    [点击查看详情]          │ │
│ │ 🎯 伏笔「断魂剑」(待回收)  │ │
│ │ 📌 关系: 林夜寒与苏晚…    │ │
│ └───────────────────────────┘ │
│ ┌─ MemoryDashboard ─────────┐ │  ← 现有
│ │ ...                        │ │
└───────────────────────────────┘
```

**交互：**
- 点击角色 → 调 `onRecallCharacter(name)` → 复用现有 `CharacterSnapshotPopover`（WritePage.tsx:427-433 已有）
- 点击伏笔 → `setActivePanel('foreshadowing')` 跳转现有伏笔追踪面板
- 点击事实 → 复制到剪贴板 + toast
- 整个区域可一键折叠（作者嫌吵能关）

**Props 变更：** `RightAssistant` 新增 `recall?: RecallResult | null`、`recallLoading?: boolean`、`onRecallCharacter?: (name) => void`，从 WritePage 透传。

### 2.4 性能与成本控制（A2 必守红线）

| 红线 | 阈值 | 实现 |
|------|------|------|
| 召回不阻塞写作 | 接口超时 2s，失败静默 | `asyncio.wait_for` + try/except |
| 不每次击键查 | debounce 1.2s + 光标静止 | `useWritingRecall` debounce |
| 不重复查相同文本 | 30s memo | `memoRef` Map |
| 图谱未构建不查 | `memoryReady !== true` 跳过 | hook 内守卫 |
| 文本太短不查 | < 8 字跳过 | hook 内守卫 |
| 召回结果上限 | 角色3/伏笔2/事实3 | 后端 `[:N]` 截断 |

---

## 3. A3 写后主动体检 -- 技术方案

### 3.1 核心思路

```
写作停止 45-60s 且字数增长 > 300（自上次体检）
  → 后台自动 consistencyCheck(chapterId)
  → 结果缓存（contentHash）
  → 有 high 严重度 → 编辑器顶部非侵入横条提醒
  → 有 medium/low → 一致性面板入口加角标
  → 0 冲突 → 静默（不打扰）
```

**为什么不复用现有 `autoChecking`：** AssistantPanels L183-195 的 `autoChecking` 有三个问题：①默认关（`autoAnalyze` localStorage 默认 false）；②`lastAutoChapter.current === chId` 导致同章只查一次（写新内容也不查）；③只切章节触发，不感知「写完一段停下来」。A3 要**改造**这套逻辑，不是另起炉灶。

### 3.2 写作停止检测 hook

**文件**：`frontend/src/components/writePage/useWritingIdle.ts`（新建）

```typescript
export function useWritingIdle(opts: {
  editorRef: React.RefObject<EditorInstance | null>;
  chapterId: number;
  memoryReady: boolean | null;
  idleMs?: number;            // 默认 50000
  minWordGrowth?: number;     // 默认 300，自上次体检字数增长
  onIdle: (chapterId: number) => void;
}): void {
  // 监听 editor 'update'
  // 每次输入重置 idle timer
  // idle 触发时检查：字数增长 >= minWordGrowth && memoryReady === true
  // 章节切换重置 baseline 字数
  // onIdle 触发后更新 baseline
}
```

**频率限制：** 同一章节 5 分钟内最多自动体检 1 次（即使持续写）。`lastCheckAtRef` 记录时间戳。

### 3.3 结果缓存（手动检查复用）

**改造 `ConsistencyPanel.tsx`：**

```typescript
// 现状：每次 run 都 setBusy + 重新查，无缓存
// 改造：缓存层

interface CachedResult {
  result: ConsistencyResponse;
  contentHash: string;        // 章节正文 hash
  cachedAt: number;           // timestamp
}

const cacheRef = useRef<Map<number, CachedResult>>(new Map()); // chapterId -> cached

function contentHash(text: string): string {
  // 简单 hash（djb2 或类似），正文变了才失效
  let h = 5381;
  for (let i = 0; i < text.length; i++) h = ((h << 5) + h + text.charCodeAt(i)) | 0;
  return String(h);
}

const run = async (opts?: { force?: boolean }) => {
  const text = getChapterContent?.() ?? '';
  const hash = contentHash(text);
  const cached = cacheRef.current.get(chapterId);

  // 命中缓存且非强制 → 直接展示
  if (!opts?.force && cached && cached.contentHash === hash) {
    setResult(cached.result);
    setCachedAt(cached.cachedAt);
    return;
  }
  // 否则正常查，查完写缓存
  ...
  cacheRef.current.set(chapterId, { result: data, contentHash: hash, cachedAt: Date.now() });
};
```

**缓存失效条件：** contentHash 变（正文改了）/ 章节切换（已有 useEffect 清）/ 手动点「重新检查」（`run({ force: true })`）。

**UI 提示：** 命中缓存时在结果区顶部显示「上次体检：X 分钟前 · 正文未变 · [强制重查]」。

### 3.4 主动提醒（非侵入）

#### 3.4.1 编辑器顶部横条（high 严重度）

**文件**：`frontend/src/components/writePage/ConsistencyAlertBar.tsx`（新建，约 60 行）

**位置**：WritePage 编辑器顶部（TopBar 下方，编辑区上方）。

```
┌──────────────────────────────────────────────┐
│ ⚠ 发现 2 处可能与设定严重冲突   [查看] [×]   │  ← 红色横条，可关闭
└──────────────────────────────────────────────┘
```

**触发：** 自动体检结果 `findings.filter(f => f.severity === 'high').length > 0`。

**去重：** `sessionStorage` 记录 `consistency_alerted_{chapterId}_{contentHash}`，已提醒过本版本不重复弹。

**交互：**
- 点「查看」→ `setAiAssistantOpen(true)` + `setActivePanel('consistency')`（展开一致性面板）
- 点「×」→ 关闭，记录 sessionStorage

#### 3.4.2 一致性面板入口角标（medium/low）

**改造 `AssistantPanels.tsx`：** MemoryDashboard 里一致性入口卡片，有 medium/low findings 时右上角加数字角标。

**数据来源：** 体检结果存在一个提升到 WritePage 层级的状态（`autoConsistencyResult`），MemoryDashboard 通过 props 拿到 severity 计数。

### 3.5 开关与默认

| 设置项 | 默认 | 位置 |
|--------|------|------|
| `autoConsistencyCheck` | **true**（A3 核心是主动化） | 设置页「写作」分区 |
| `autoConsistencyIdleMs` | 50000 | 高级设置（可调） |
| `autoConsistencyMinGrowth` | 300 | 高级设置 |

**清理：** 移除旧的 `LS_AUTO_ANALYZE` / `autoAnalyze`（AssistantPanels L35, L169）——它语义模糊且与 A3 冲突，被 `autoConsistencyCheck` 取代。迁移：读旧值作为初始值，写新 key。

---

## 4. 实施顺序与依赖

```
阶段 0 · 后端 recall 端点（A2-BE）          [1 天]  无依赖
  ├─ recall_service.py + 单测
  └─ router 端点 + schema

阶段 1 · 前端召回 hook + 侧边栏（A2-FE）     [1 天]  依赖 阶段 0
  ├─ useWritingRecall.ts
  ├─ RecallPanel.tsx
  └─ WritePage / AssistantPanels 接线

─── A2 可独立验收交付 ───

阶段 2 · 写作 idle + 自动体检 + 缓存（A3-core）[1 天]  依赖现有 ConsistencyPanel
  ├─ useWritingIdle.ts
  ├─ ConsistencyPanel 加缓存层
  └─ 改造 AssistantPanels autoChecking（移除旧逻辑，接 useWritingIdle）

阶段 3 · 主动提醒 UI（A3-UI）                [0.5 天]  依赖 阶段 2
  ├─ ConsistencyAlertBar.tsx
  └─ MemoryDashboard 角标

阶段 4 · 设置开关 + 联调验收                 [0.5 天]  依赖 阶段 1+3
  ├─ 设置项 + 旧开关迁移
  └─ 端到端验收
```

**并行说明：** 阶段 0（后端）和 阶段 2 的 hook（前端）理论上可并行，但两者都改 `WritePage.tsx`，建议串行避免 merge 冲突。阶段 1 与 阶段 2/3 前端文件不同（RecallPanel vs ConsistencyPanel），可并行。

---

## 5. 验收标准（每任务可量化）

### 5.1 A2-BE：recall 端点

- [ ] `POST /api/stories/{id}/recall` 返回结构符合 §2.2 schema，含 `characters/foreshadowing/related_facts/degraded`
- [ ] 传入与某角色强相关的 300 字上下文，返回的 `characters[0].name` 命中该角色（手测 3 个故事各 1 次）
- [ ] `context` < 8 字返回空结构（不报错、不调 graphiti）
- [ ] graphiti 不可用时返回 `{degraded: true, ...空}` 且 HTTP 200（不抛 500）
- [ ] 接口 P95 响应 < 2000ms（用已建图谱的故事测 20 次）
- [ ] 有 `get_current_user` 鉴权
- [ ] `ruff check` + `pytest` 新增用例全过

### 5.2 A2-FE：召回 hook + 侧边栏

- [ ] 光标在某段落静止 1.2s 后，侧边栏分析 Tab 顶部出现「当前写作 · 相关记忆」区
- [ ] 连续击键（< 1.2s 间隔）不触发请求（用 Network 面板确认）
- [ ] 相同段落文本 30s 内不重复请求（Network 面板确认只 1 次）
- [ ] 章节切换后 recall 区清空
- [ ] 点击召回区的角色名 → 触发 `CharacterSnapshotPopover`（复用现有弹层）
- [ ] 点击召回区的伏笔 → 跳转伏笔追踪面板
- [ ] `memoryReady === false` 时不发请求、不显示召回区
- [ ] recall 区可一键折叠，折叠状态写 localStorage
- [ ] `npx tsc --noEmit` 全过

### 5.3 A3-core：写作 idle + 自动体检 + 缓存

- [ ] 写作停止 50s + 字数增长 > 300 后，自动触发 `consistencyCheck`（Network 面板确认）
- [ ] 写作停止但字数增长 < 300，不触发
- [ ] 同章节 5 分钟内只自动体检 1 次（即使多次 idle）
- [ ] 章节切换后 idle baseline 重置
- [ ] 自动体检后，手动打开一致性面板，命中缓存直接展示（无 loading、显示「上次体检 X 分钟前」）
- [ ] 正文修改后手动打开，缓存失效自动重查（contentHash 变）
- [ ] 手动点「重新检查」强制重查（绕过缓存）
- [ ] `autoConsistencyCheck = false` 时完全不自动触发
- [ ] 移除旧 `autoAnalyze` / `LS_AUTO_ANALYZE`，无残留引用

### 5.4 A3-UI：主动提醒

- [ ] 自动体检有 high 严重度 finding → 编辑器顶部出现红色横条，含数量 + 「查看」+「×」
- [ ] 横条「查看」→ 展开一致性面板并定位到该章结果
- [ ] 横条「×」关闭后，同章节同 contentHash 不再重复弹（sessionStorage）
- [ ] 正文修改后重新体检，若有新 high → 横条重新出现
- [ ] 0 冲突 → 无横条、无角标（静默）
- [ ] medium/low findings → MemoryDashboard 一致性入口卡片右上角数字角标
- [ ] 横条不打断当前输入（输入框不失焦、光标不跳）

### 5.5 全局技术验收

- [ ] `ruff check backend/` 全过
- [ ] `npx tsc --noEmit` 全过
- [ ] 新增后端单测 >= 8 条（recall 分类、降级、空输入、超时）
- [ ] 无 console.error / 无未捕获 Promise rejection
- [ ] 召回 + 体检同时开启时，写作编辑器无卡顿（手测连续输入 2 分钟，主观流畅）

---

## 6. 风险与缓解

| 风险 | 概率 | 影响 | 缓解 |
|------|------|------|------|
| 召回结果不准（语义检索召回无关实体）| 中 | 中 | 前端显示 `hit_snippet` 命中依据让作者自判；`mmr_lambda=0.6` 已去重；手测 3 故事调阈值 |
| 自动体检打扰写作（横条频繁弹）| 中 | 高 | sessionStorage 去重 + 5 分钟频率限制 + high 才弹横条；medium/low 只角标 |
| graphiti 慢导致召回/体检阻塞 UI | 低 | 高 | 全程超时降级（recall 2s / 体检走现有非流式 5-15s 但异步）；失败静默不报错 |
| 缓存 contentHash 碰撞（不同正文同 hash）| 极低 | 中 | djb2 hash 碰撞概率极低；且手动「重新检查」可绕过；不阻塞 |
| 旧 `autoAnalyze` 用户设置丢失 | 低 | 低 | 迁移读旧值作新 key 初始值 |
| 召回区挤占分析 Tab 空间 | 中 | 低 | 可折叠 + 空态折叠成一行；默认展开但作者可永久关 |

---

## 7. 与 PRD-001（测量）的协同

PRD-001 定义了 `consistency_check_run` 和 `insight_feedback` 埋点。A2/A3 在以下触发点预留 `track()` 调用位（PRD-001 实施后自动生效）：

| 触发点 | 事件 | event_data |
|--------|------|-----------|
| 召回结果出现且作者点击某实体 | `recall_clicked` | `{type: "character"/"foreshadowing"/"fact"}` |
| 自动体检触发 | `consistency_check_run` | `{chapter_id, trigger: "auto_idle", findings_count}` （PRD-001 已定义，加 `trigger` 字段区分自动/手动） |
| 横条提醒被点击查看 | `consistency_alert_viewed` | `{chapter_id, high_count}` |

**注意：** A2/A3 不依赖 PRD-001 完成。埋点是 fire-and-forget，`track()` 函数不存在时静默跳过。

---

## 8. 文件索引

### 新建

| 文件 | 职责 | 行数估 |
|------|------|--------|
| `backend/app/services/recall_service.py` | 召回业务逻辑（分类 + 降级） | ~80 |
| `backend/app/schemas/recall.py` | RecallIn / RecallOut schema | ~30 |
| `frontend/src/components/writePage/useWritingRecall.ts` | 光标监听 + debounce + 召回 | ~90 |
| `frontend/src/components/writePage/RecallPanel.tsx` | 侧边栏召回呈现区 | ~80 |
| `frontend/src/components/writePage/useWritingIdle.ts` | 写作停止检测 | ~60 |
| `frontend/src/components/writePage/ConsistencyAlertBar.tsx` | high 严重度横条提醒 | ~60 |

### 修改

| 文件 | 改动 |
|------|------|
| `backend/app/routers/graph.py` | 新增 `POST /stories/{id}/recall` 端点 |
| `backend/app/routers/__init__.py` | 若新建 recall router 则注册（建议复用 graph.py） |
| `frontend/src/components/WritePage.tsx` | 接入 `useWritingRecall` + `useWritingIdle`；透传 recall props 到 RightAssistant；渲染 ConsistencyAlertBar |
| `frontend/src/components/writePage/AssistantPanels.tsx` | RightAssistant 新增 recall 区；移除旧 `autoChecking`/`autoAnalyze`，接 useWritingIdle；MemoryDashboard 透传角标计数 |
| `frontend/src/components/writePage/ConsistencyPanel.tsx` | 加缓存层（contentHash + cacheRef）；`run` 支持 `force`；命中缓存显示「上次体检」 |
| 设置页相关 | 新增 `autoConsistencyCheck` 开关 + 旧值迁移 |

---

## 9. 后续预告（不在本期）

- **A4 跨章一致性体检**：写第 N 章时检查与前 N-1 章的设定冲突（本期只查当前章 vs 设定）
- **召回质量评估集**：建立 recall 精确率评测（对应 PRODUCT_STRATEGY Weeks 9-10 评估集）
- **召回结果一键插入对话**：「这个伏笔和我现在写的相关，问问 AI 怎么回收」

---

## 10. 一句话总结

> 作者写到哪，相关记忆就跟到哪（A2）；作者写完停下，冲突自己浮出来（A3）。两条都是把 Golden Workflow 第 3-4 步从「作者主动查」变成「系统主动送」，直接服务核心承诺，不碰 Lab、不补编辑器。
