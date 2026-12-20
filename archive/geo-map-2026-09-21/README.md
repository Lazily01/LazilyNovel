# geo/地图链归档（2026-09-21，ADR-0002 执行）

## 是什么

分析引擎的地图渲染链整体归档：布局计算、地形/海岸线/河流生成、真实地理坐标解析、
图层管理、轨迹渲染、地图质检，以及前端两张地图（NovelMap/GeoMap）与配套工具。
**归档 = git mv 到此处，不是删除**——找回任意文件 `git log --follow` + checkout 即可。

## 数字

- 引擎侧 8,654 行：map_layout_service(4,328) + geo_resolver(1,884) + geo_tiering(471)
  + visualization_service/{map.py 1,431, layout.py 357} + api/routes/map.py(旧版) + 地图测试
- 前端侧 ~5,950 行：visualization/{NovelMap,GeoMap,MapLayerTabs,MapQualityPanel,novelMap/*}
  + mapPage/{exportMap,legend} + mapRenderer/* + lib/{mapDecor,edgeDistortion,spatialLabels,
  labelAnnealing,hullTerritoryGenerator,coastlineGenerator,terrainHints}
- 保留（非地图）：visualization_service/{graph,timeline,factions}.py(626 行) 及其路由
  （分析页时间线/关系图/势力视图在用）、EntityRelationGraph/VisualizationLayout（人物档案
  /势力页用，误归档后已放回）、world_structure CRUD（世界观页在用）。

## 为什么

- ADR-0002 早在 2026-09-03 已封版冻结该子系统（不新增功能），归档方案 A 档当时已定但未执行。
- 写作主链路（app/）对地图服务**零引用**（归档前逐一核实）。
- 世界观工作台保留列表+详情（geography_context 数据流不变），由新增的
  `visualization_service/world_data.py`（~130 行）在同一 URL 轻量供数。

## 替代物

- `analysis_engine/src/api/routes/map.py`（新版，~30 行）：只读端点，供列表/详情。
- `analysis_engine/src/services/visualization_service/world_data.py`：地点清单 + 地理上下文。

## 已知代价

- 世界观工作台的地图/轨迹视图不可用（用户拍板「太过了，得不偿失」）。
- 层级布局数据不再生成，`layer_layouts` 表成为死表（暂留，未清理）。

## 补记（2026-09-22）

`coastlineGenerator.ts` 与 `terrainHints.ts` 是本次归档时漏掉的两个文件，遗留了近一天，
被 `npm run check:dead` 抓到（它是前端 CI 的第一步，失败会连带跳过 lint/vitest/tsc，
所以这两个漏网文件实际上让整条前端 CI 停摆）。教训：归档清单要以后端 `git grep` 的
引用扫描结果为准，别靠人工列文件名。
