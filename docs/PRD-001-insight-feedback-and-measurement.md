# PRD: 洞察反馈闭环 + 测量基础设施

> **状态**：待实施  
> **优先级**：P0 -- 封闭测试前置门  
> **来源**：Product Manager agent 评审 (2026-08-08)  
> **预估工期**：2-3 天  
> **实施者**：待分配

---

## 1. 背景与动机

### 1.1 问题

PRODUCT_STRATEGY.md 定义了 4 个成功指标：

| 指标 | 定义 | 当前能否度量 |
|------|------|-------------|
| 激活 | 导入后 10 分钟内首条可验证洞察 | **否** |
| 周留存 | 3 天后回访 | **否** |
| 洞察接受率 | 用户标记/复制/采纳的洞察占比 | **否** |
| 写作效率 | 回读时间前后对比 | **否** |

封闭测试在即，但这 4 个指标**一个都采集不到**。没有行为数据，测试只能拿到主观反馈，拿不到产品证据。

### 1.2 直接缺口

1. **一致性检查面板只有"复制"按钮**，没有"采纳/忽略/误报"反馈动作 -- insight acceptance 指标无法采集
2. **全站无事件追踪** -- 激活、留存、关键操作均无埋点
3. **无仪表盘** -- 即使采集了也没有聚合查看入口

### 1.3 目标

封闭测试启动前，让 4 个指标中至少 3 个（激活、留存、洞察接受率）**可度量**。

---

## 2. 范围

### 2.1 本期做

- [ ] 一致性检查面板加"采纳 / 忽略 / 误报"三按钮 + 后端事件记录
- [ ] 全站关键事件埋点（导入、首条洞察、洞察反馈、章节保存、应用启动）
- [ ] 事件查询 API + 简易仪表盘页面
- [ ] 仪表盘展示：激活率、洞察接受率、留存曲线

### 2.2 本期不做

- 写作效率指标（回读时间对比）-- 需要用户自报 + 问卷，放到封闭测试中手动采集
- A/B 测试框架
- 第三方分析平台集成（PostHog/Amplitude 等）-- 本期用自建轻量方案

---

## 3. 技术方案

### 3.1 架构概览

```
前端埋点 → POST /api/events/batch → events 表 (PostgreSQL)
                                          ↓
                                    GET /api/events/metrics → 仪表盘页面
```

**设计原则**：轻量自建，不引入第三方依赖。封闭测试阶段（10 用户）数据量极小，PG 表 + 聚合查询足够。如果后续规模扩大，再迁移到专用分析方案。

### 3.2 数据库

#### 表：`analytics_events`

```sql
CREATE TABLE analytics_events (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    story_id    INTEGER REFERENCES stories(id),
    event_type  VARCHAR(64) NOT NULL,
    event_data  JSONB NOT NULL DEFAULT '{}',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_events_type_time ON analytics_events (event_type, created_at DESC);
CREATE INDEX idx_events_user_time ON analytics_events (user_id, created_at DESC);
CREATE INDEX idx_events_story     ON analytics_events (story_id) WHERE story_id IS NOT NULL;
```

#### 事件类型枚举

| event_type | 触发时机 | event_data 示例 |
|------------|---------|-----------------|
| `app_launch` | 应用启动（后端 healthz 首次请求 / 前端加载） | `{"version": "0.4.0"}` |
| `story_imported` | 导入手稿完成 | `{"word_count": 120000, "chapter_count": 58}` |
| `graph_build_started` | 图谱构建启动 | `{"chapter_count": 58}` |
| `first_insight` | 首条洞察产出 | `{"elapsed_seconds": 420, "entity_count": 47}` |
| `consistency_check_run` | 一致性检查执行 | `{"chapter_id": 12, "findings_count": 3}` |
| `insight_feedback` | 用户对洞察的反馈 | `{"finding_id": "...", "action": "adopted", "severity": "high"}` |
| `chapter_saved` | 章节保存 | `{"chapter_id": 12, "word_count": 3200}` |

### 3.3 后端

#### 3.3.1 Model

**文件**：`backend/app/models/analytics_event.py`

```python
class AnalyticsEvent(Base):
    __tablename__ = "analytics_events"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    story_id = Column(Integer, ForeignKey("stories.id"), nullable=True)
    event_type = Column(String(64), nullable=False)
    event_data = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
```

#### 3.3.2 Schema

**文件**：`backend/app/schemas/analytics.py`

```python
class EventIn(BaseModel):
    event_type: str = Field(..., min_length=1, max_length=64)
    event_data: dict = Field(default_factory=dict)
    story_id: int | None = None

class EventBatchIn(BaseModel):
    events: list[EventIn] = Field(..., min_length=1, max_length=50)
```

#### 3.3.3 Router

**文件**：`backend/app/routers/analytics.py`

```
POST /api/events/batch     -- 批量上报事件（前端批量发送，减少请求）
GET  /api/events/metrics   -- 聚合指标（仅管理员/本人）
```

**metrics 返回结构**：

```json
{
  "activation_rate": 0.7,
  "avg_first_insight_seconds": 420,
  "insight_acceptance": {
    "adopted": 12,
    "ignored": 5,
    "false_positive": 3,
    "total": 20,
    "rate": 0.6
  },
  "retention": {
    "d0": 10,
    "d1": 8,
    "d3": 6,
    "d7": 4
  },
  "total_events": 342
}
```

#### 3.3.4 一致性检查反馈端点

**文件**：`backend/app/routers/graph.py`（或 `consistency.py`）

```
POST /api/stories/{story_id}/consistency/feedback
Body: { "finding_id": "...", "action": "adopted" | "ignored" | "false_positive", "severity": "high" | "medium" | "low" }
```

此端点写入 `analytics_events`（event_type = `insight_feedback`），不需要单独表。

#### 3.3.5 Alembic 迁移

**文件**：`backend/alembic/versions/xxxx_add_analytics_events.py`

```python
def upgrade():
    op.create_table("analytics_events", ...)
    op.create_index("idx_events_type_time", ...)
    op.create_index("idx_events_user_time", ...)
    op.create_index("idx_events_story", ...)

def downgrade():
    op.drop_table("analytics_events")
```

### 3.4 前端

#### 3.4.1 埋点 SDK

**文件**：`frontend/src/lib/analytics.ts`

```typescript
// 轻量埋点：事件入队 + 批量发送（每 5 秒或满 10 条 flush）
const queue: AnalyticsEvent[] = [];
let flushTimer: ReturnType<typeof setInterval> | null = null;

export function track(eventType: string, eventData: Record<string, unknown> = {}, storyId?: number) {
  queue.push({ event_type: eventType, event_data: eventData, story_id: storyId });
  if (queue.length >= 10) flush();
}

async function flush() {
  if (queue.length === 0) return;
  const batch = queue.splice(0, queue.length);
  try {
    await api.post("/events/batch", { events: batch });
  } catch {
    // 失败静默：埋点不能阻塞主流程
    queue.unshift(...batch);
  }
}
```

**调用点**：

| 位置 | 事件 | 代码 |
|------|------|------|
| `WritePage.tsx` 挂载 | `app_launch` | `track("app_launch", { version })` |
| 导入完成回调 | `story_imported` | `track("story_imported", { word_count, chapter_count }, storyId)` |
| `graph.py` build_graph 启动 | `graph_build_started` | 后端直接写事件 |
| 首条洞察产出 | `first_insight` | 后端在 `insight_forge` 首次返回时写事件 |
| `ConsistencyPanel` run 完成 | `consistency_check_run` | `track(...)` |
| 章节保存成功 | `chapter_saved` | `track(...)` |

#### 3.4.2 一致性面板反馈按钮

**文件**：`frontend/src/components/writePage/ConsistencyPanel.tsx`

在 `FindingCard` 组件的按钮区域（现有"定位"/"AI 修稿"/"复制原句"旁），新增三个反馈按钮：

```
[采纳]  [忽略]  [误报]   [定位] [AI 修稿] [复制]
```

交互逻辑：
- 点击后按钮变为已选中状态（disabled + 高亮）
- 调用 `POST /api/stories/{id}/consistency/feedback`
- 三者互斥：点击"采纳"后，"忽略"/"误报"变灰
- 已反馈的卡片左上角加小标签："已采纳" / "已忽略" / "误报"

**Props 变更**：

```typescript
// FindingCard 新增 prop
onFeedback?: (finding: ConsistencyFinding, action: "adopted" | "ignored" | "false_positive") => void;
```

**状态管理**：`FindingCard` 内部用 `useState` 记录当前反馈状态，`feedbackStatus: "adopted" | "ignored" | "false_positive" | null`。

#### 3.4.3 仪表盘页面

**文件**：`frontend/src/components/SettingsPage/AnalyticsDashboard.tsx`

在「设置」页新增一个「数据分析」tab：

```
┌─────────────────────────────────┐
│  数据分析                        │
├─────────────────────────────────┤
│  激活率：70% (7/10)              │
│  平均首条洞察：7 分钟             │
│                                 │
│  洞察接受率                      │
│  采纳 12  忽略 5  误报 3  (60%)  │
│  ████████░░░░ 60%               │
│                                 │
│  留存                            │
│  D0: 10  D1: 8  D3: 6  D7: 4   │
└─────────────────────────────────┘
```

不需要图表库，纯 HTML + CSS bar 即可。数据来自 `GET /api/events/metrics`。

---

## 4. 验收标准

### 4.1 功能验收

- [ ] 导入手稿后，`analytics_events` 表有 `story_imported` 记录，含 word_count
- [ ] 一致性检查运行后，每条 finding 可点"采纳/忽略/误报"，点击后事件写入 DB
- [ ] 仪表盘页展示激活率、洞察接受率、留存数据
- [ ] 埋点失败不阻塞主流程（断网时前端正常使用）

### 4.2 技术验收

- [ ] `ruff check` 全通过
- [ ] `npx tsc --noEmit` 全通过
- [ ] Alembic 迁移可正/反向执行
- [ ] `analytics_events` 表有 3 个索引
- [ ] 事件上报 API 有 `get_current_user` 鉴权

### 4.3 不验收（本期不做）

- 写作效率指标（回读时间对比）
- 第三方分析平台集成
- 事件导出 / CSV 下载
- 事件采样 / 限流（10 用户不需要）

---

## 5. 实施顺序建议

```
1. DB 迁移 + Model + Schema           (0.5 天)
2. 后端 events/feedback 端点           (0.5 天)
3. 前端 analytics.ts 埋点 SDK + 调用点  (0.5 天)
4. ConsistencyPanel 反馈按钮           (0.5 天)
5. 仪表盘页面                          (0.5 天)
6. 联调 + 验收                         (0.5 天)
```

---

## 6. 注意事项

1. **埋点不能阻塞主流程**：所有 `track()` 调用都是 fire-and-forget，失败静默
2. **事件数据用 JSONB**：方便后续扩展字段，不用每次加列做迁移
3. **story_id 可空**：`app_launch` 等全局事件不绑定 story
4. **反馈互斥但不锁定**：用户可以改主意（先点"忽略"再改"采纳"），后端记录最新一条
5. **隐私**：事件数据不存储正文内容，只存元数据（字数、ID、计数）
6. **与现有 PRODUCT_STRATEGY.md 的关系**：本 PRD 对应策略文档中"封闭测试前置"需求，不修改策略文档已定义的指标定义

---

## 7. 相关文件索引

实施时需要修改/创建的文件：

### 新建
- `backend/app/models/analytics_event.py`
- `backend/app/schemas/analytics.py`
- `backend/app/routers/analytics.py`
- `backend/alembic/versions/xxxx_add_analytics_events.py`
- `frontend/src/lib/analytics.ts`
- `frontend/src/components/SettingsPage/AnalyticsDashboard.tsx`

### 修改
- `backend/app/routers/__init__.py`（注册 analytics router）
- `backend/app/routers/graph.py`（一致性反馈端点）
- `frontend/src/components/writePage/ConsistencyPanel.tsx`（反馈按钮）
- `frontend/src/components/WritePage.tsx`（埋点调用）
- `frontend/src/components/SettingsPage/`（仪表盘 tab）
- 导入手稿流程相关文件（埋点调用）

---

## 8. 后续 PRD 预告

本 PRD 是封闭测试三件套的第一件。后续两件：

- **PRD-002**：手稿安全网（自动快照 + 一键导出）
- **PRD-003**：激活闭环硬化（10 分钟首条洞察）

完成本 PRD 后再启动下一件。
