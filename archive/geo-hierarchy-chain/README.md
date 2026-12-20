# 归档：冻结区「层级重建链」（ADR-0002）

**归档日期**：2026-09-19 · **执行人**：ZCode（作者批准「全部都搞」）
**归档范围**：11,377 行（引擎原 42,649 行 → 31,114 行，−27%）

## 这里是什么

从正文推断**地点层级树**（谁在谁里面）并把地点摆到地图上的那条**计算链**。
ADR-0002（2026-09-03）冻结的就是它的 6 个模块；本次从「冻结」推进到「归档」。

| 已归档 | 行数 | 为什么 |
|---|---:|---|
| `geo_skills/` | 3,378 | 6 个 GeoSkill 重建管线（投票→先验→Edmonds→后缀→合并） |
| `world_structure_agent/` | 3,167 | 逐章信号扫描 + 条件 LLM 判 tier/icon |
| `hierarchy_consolidator/` | 1,432 | 层级归并（含 840 行上帝函数） |
| `location_hierarchy_reviewer/` | 800 | 分析尾的 LLM 层级复核 |
| `spatial_completion_agent/` | 736 | 空间关系补全（LLM） |
| `rebuild.py`（v1 重建路由） | 709 | 前端零调用 |
| `macro_skeleton_generator.py` | 400 | 仅重建链用 |
| `topology_metrics.py` + `eval_dashboard.py` | 533 | 开发者评测 |
| `scene_transition_analyzer.py` | 205 | 重建链专用（零 LLM） |
| `tests/`（2 个文件） | — | 只覆盖上面这些，跟着一起归档 |

## 保留了什么（重要）

- **地图渲染链**：`map_layout_service/`(4,322) + `geo_resolver/`(1,878) +
  `visualization_service/{map,layout}.py`(1,780) —— 地图三视图（地图/列表/轨迹）照常工作。
- **数据**：`analyzer_world_structures` 等表与全部既有数据（不删表、不删数据、不加迁移）。
- **读路径**：`db/world_structure_store.py`（4 个非冻结消费者靠它）+ 4 个 keep 端点
  （`GET /world-structure`、`/overrides` CRUD）。
- **分类函数**：`services/geo_tiering.py`（从 `world_structure_agent` 抽出的 175 行 +
  8 张数据表 243 行，**已证明与原实现逐组等价**：868 组真实地点比对）。

## 归档前的证据（决定这件事的依据）

1. **它对地图层级的实际贡献**：书 96 = 8/39（21%）、书 69 = 71/80（89%）——极度依赖书。
2. **贡献的质量有问题**：书 96 的 10 条里 8 条是「房间→建筑」平凡边；
   **`胜利饭店 → 五星桥`（饭店在桥里）、`深城 → 翡翠湾`（城市在湾里）语义不可能**。
   而 `map.py` 曾把这套结果当「authoritative」**无条件覆盖**抽取结果。
3. **零使用**：`analyzer_world_structure_overrides` **0 行**（「编辑层级」从没用过）；
   地图埋点 7 次全是开发期 AI 打开的；`hierarchy_snapshots` 572 条无人读。
4. **成本**：每章一次条件 LLM + 分析尾至多 3 次 + 4 套重复实现互相覆盖同一份数据 +
   引擎 47% 的体积 + 11,176 行零测试。

## 如何恢复

```bash
cd /Users/lazily/Desktop/懒人写作/LazilyNovel
git mv archive/geo-hierarchy-chain/<名字> backend/analysis_engine/src/services/<名字>
# 再回退对应接线：见 docs/reviews/zcode-changes-2026-09-19.md 第五轮 §21-24
```
注意：`git log --follow` 能看到完整历史；本次是 `git mv`，未删任何提交。

---

## 前端一并归档（②-5）

| 已归档 | 行数 | 说明 |
|---|---:|---|
| `frontend/WorldStructureEditor.tsx` | 328 | 「编辑层级」编辑器 |
| `frontend/worldStructureEditor/`（7 文件） | 877 | 编辑器面板（地点树/传送点/覆盖记录） |
| `frontend/RebuildProgressDialog.tsx` | 67 | 「智能重绘」进度弹窗 |
| `frontend/LocationCard.tsx` + `EntityScenes.tsx` + `LocationMiniMap.tsx` + `CardSection.tsx` | 531 | 原本只被编辑器引用；删除编辑器后它们变成不可达模块（`npm run check:dead` 报出） |
| `frontend/select.tsx` | 188 | radix Select 包装，同样只被编辑器用 |

`WorldHubPage.tsx` 1375 → 1297 行（去掉两个入口 + 状态 + 自动滚动效果）；`world.ts` 176 → 76 行
（删 7 个指向已删端点的函数）。

**随之变成死导出、但未清理的**（留作后续）：
`analysis/api/client/views.ts::fetchEntityScenes`、`world.ts::fetchLocationSpatialSummary` 已无调用方。

## ⚠️ 验证方法的教训（别重犯）

我用「整个 `/api/analysis/novels/{id}/map` 响应的 sha256」当门禁 —— **这是错的**。
实测：**不做任何代码改动、只重启后端，该 sha 就会变**，差异在 `.rivers`（3 条 → 1 条）；
`roads`/`landmasses` 等生成式字段同理。也就是说：

- 后端**同一进程内**该响应稳定（3 次调用同 sha）；
- 但**跨进程重启会变**（生成式地形，与代码改动无关）。

**正确做法**：比对**稳定字段投影**（地点集合 + 名字/类型/父级/tier/icon + layout_mode + spatial_scale），
基线见 `backend/scripts/geo_archive/snapshots/stable-map-projection-post-archive-2026-09-19.json`：
```
书 96: sha=e8143ad0a426908c  61 地点 / 39 带 parent / 61 带 tier
书 69: sha=412fc977604a7258  81 地点 / 80 带 parent / 81 带 tier
```

**顺带发现（属保留区、非本次改动引入）**：地图上的**河流每次后端重启都会变**。
如果这是有意的「每次生成地形」则无妨；如果不是，它是一个用户可见的不可复现问题 ——
至少它让「地图有没有变」这类验证变得不可靠。留给你判断。
