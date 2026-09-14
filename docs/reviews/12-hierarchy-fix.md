# 层级链修复报告：tiers 冷启动打通

**日期**：2026-09-12 04:00-04:25
**方法**：**真实数据重建验证**（用户授权支付 LLM 成本）
**对象**：novel 96《许三观卖血记》

---

## 一句话结论

**困扰两个月的「tiers 恒空」修好了。** 根因是一处**自锁**——唯一能冷启动分类的代码，依赖一个本来就空的字典。修复后真实重建：`location_tiers` **0 → 28 条**，`avg_depth` **0.00 → 1.63**，层级从"全部挂在虚构的「天下」下"变成有真实深度的两层结构。

顺带修掉了 3 个连带问题（含一个"数据已落盘却报失败"的假失败）。

---

## 一、核心修复：tiers 冷启动（自锁破除）

**位置**：`analysis_engine/src/services/geo_skills/tier_classifier.py:112`

```python
# 修复前
for loc_name, old_tier in snapshot.location_tiers.items():   # ← 只遍历已有 tier 的地点
```

**问题**：tiers 为空时，循环体**一次都不执行** → `tier_updates = {}` → 空进空出。

这是**自锁**：唯一能冷启动分类的路径，依赖一个本来就空的字典。所以无论跑多少次重建，
tiers 永远空 —— 而这正是 `HierarchyMetrics` 把 `avg_depth` / `root_count` 全算成 0 的源头
（前一份运行时报告已定位到"度量宇宙是 tiers"）。

**修复后**：

```python
# 遍历「已有 tiers ∪ parents 的子节点 ∪ parents 的父节点」全集
universe: set[str] = set(snapshot.location_tiers)
universe |= set(snapshot.location_parents.keys())
universe |= {p for p in snapshot.location_parents.values() if p}

for loc_name in sorted(universe):
    old_tier = snapshot.location_tiers.get(loc_name)
    parent = snapshot.location_parents.get(loc_name)
    new_tier = agent._classify_tier(loc_name, "", parent, 1 if parent else 0)
    if new_tier and new_tier != old_tier:
        tier_updates[loc_name] = new_tier
```

**真实重建实测**：

| 指标 | 修复前 | 修复后 |
|---|---|---|
| `location_tiers` | **0 条** | **28 条** |
| `avg_depth` | 0.00 | **1.63** |
| `root_count` | 0 | 1 |
| 结构 | `丝厂 → 天下`（1 层，且根是虚构的） | `丝厂 → 主世界 → 天下`（**2 层**） |

**分类结果样例**：

```
丝厂 → site            产房 → building        供血室 → building
医院 → building        医院厕所 → site        天宁寺 → site
戏院 → building        主世界 → continent     天下 → world
```

---

## 二、连带修复三处

### 2.1 `天下` 不再被无条件注入

**位置**：`hierarchy_consolidator/consolidate.py` Step 6 / Step 7

```python
# 修复前
uber_root = "天下"
if uber_root not in location_tiers:
    location_tiers[uber_root] = _ROOT_TIER      # ← 无条件凭空造根
```

对现实题材会凭空造出一个虚构的「天下」根，无票节点（丝厂/供血室/候船室…）全被挂上去。

**修复后**：① 优先复用 tiers 里已有的 world 级节点；② **仅当确实存在需要挂靠的根**
（province 或「国」结尾）时才创建约定名「天下」；③ 否则保持多根森林。

**验证**（构造数据，零成本）：

| 题材 | 修复后 tiers | 结论 |
|---|---|---|
| `realistic`（现实） | `{}` | ✅ 不再凭空注入 |
| 古代地理（有 province 根） | `{天下: world}` | ✅ 保留（原设计正确） |

### 2.2 `_safe_set_parent` 加空值防御

**位置**：`hierarchy_consolidator/helpers.py:93`

`uber_root` 改为可能为 `None` 后，若不拦截会把 `location_parents[child] = None` 写成坏数据。
一行全局防御解决所有 None 风险：

```python
if not child or not parent:
    return False
```

### 2.3 SSE「假失败」——数据已落盘，却报失败

**位置**：`world_structure/helpers.py:135`

```python
# 修复前
return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
```

`routes.py:434` 发"版本历史"事件时，`history` 里含 `datetime`（`created_at`），
`json.dumps` 没有 `default` → **最后一条事件**抛
`Object of type datetime is not JSON serializable` → 被外层 `except` 捕获
→ 对外报 **「重建失败」**，**但数据其实已经 `apply_to_world_structure()` 落盘了**。

**修复**：加 `default=str`。

> 这种"假失败"比真失败更误导人 —— 用户会以为没生效而反复重试。

---

## 三、修复后的完整重建输出

```
✅ 层级分类 (29ms): 深度=1.6 最大子节点=13
✅ 投票构建 (18ms): 深度=1.6 最大子节点=13   votes: 25
✅ 层级优化  (2ms): 深度=1.6 最大子节点=13   overrides: 26
✅ 管线完成: v30, depth 1.63→1.63
✅ 已应用到 WorldStructure (v30)
                                    ← 不再有 error 事件
```

**`depth 1.63→1.63` 说明已稳定收敛（幂等）**，对比修复前第一次的 `0.00→1.63` + 报错。

---

## 四、LLM 配置调整（按用户要求：中快、非推理模型）

| | 改前 | 改后 |
|---|---|---|
| 模型 | `deepseek-v4-pro`（pro 档 = 推理向） | **`ark-code-latest`** |
| 说明 | 火山 coding plan / anthropic 协议 | 火山 **Auto 模式**，按「效果+速度」智能调度 |

**实测速度**（`/test` 端点）：

| 模型 | 耗时 | 可用 |
|---|---|---|
| `ark-code-latest` | **1.1s** | ✅ |
| `doubao-seed-code` | 1.6s | ✅ |
| `doubao-seed-2.0-lite` | 3.7s | ✅ |
| `deepseek-v3.2` | — | ❌ 模型不存在 |
| `glm-4.7` / `kimi-k2.5` | — | ❌ 模型不存在 |

> 火山 coding plan **不支持 `/models` 列表接口**，模型名只能手填 + 用 `/test` 验证。
> 想换具体模型：登录火山方舟控制台改 `ark-code-latest` 指向，或直接把 model 字段改成
> 上述可用名。

---

## 五、未完成 / 遗留

| # | 事项 | 说明 |
|---|---|---|
| 1 | **96 的历史荒唐关系** | 分类好了，但**父关系仍是旧的**（`五星桥→医院厕所`、`丝厂→主世界` 里那些历史错误边）。需要一次父关系层面的清洗/重建 |
| 2 | `edmonds_resolver.py:56-57` | 还有一处 `天下` last resort（与 2.1 同类，未改） |
| 3 | 前端展示验证 | **未做** —— 应打开世界观页面确认 28 条 tier 真的渲染出来了 |
| 4 | Task 47 重复请求 | 实测：`/api/stories/{id}/graph-status` 单页被调 **4-6 次** |
| 5 | Task 48 样式前缀 | 5 套 CSS 前缀未收敛 |
| 6 | 写作链路 LLM 验证 | 仍**未做**（需用户确认） |

---

## 六、备份与回滚

- 修复前备份：`backend/var/backups/ws96_before_fix_20260912_034857.json`
- 快照版本：重建产生 v27 / v30，可通过 `/world-structure/hierarchy-versions` 查看，
  `/world-structure/hierarchy-rollback` 回滚
- 代码改动仅 4 个文件，`git diff` 可单文件回滚，**无 DB schema 变更**
