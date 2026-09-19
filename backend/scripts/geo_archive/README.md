# geo_archive 探针脚本

配套 `docs/reviews/10-geo-archive-impact-inventory.md`（冻结区归档影响点清单）的**可复现验证工具**。
四个脚本都**不调 LLM、不花钱**，只读已有数据。执行前请确认后端在 `127.0.0.1:8000` 运行。

## ⚠️ 两条必读前提

1. **改 `analysis_engine/` 后必须重启后端。**
   `app/main.py:21` 的 `reload_dirs=["app"]` 只监听主应用 —— 引擎的 4.2 万行**不在 watchfiles 范围**，
   不重启就会读到旧字节码，得出**假结论**（本清单撰写时就因此误判过一次"零差异"）。
   标准重启：
   ```bash
   cd backend && nohup .venv/bin/python main.py >> logs/backend.log 2>&1 &
   ```
2. **`novel_id` 在库里有 int / text 两种形态**，引擎侧按 `str` 处理。脚本一律传字符串。

## 脚本

| 脚本 | 对应验证项 | 作用 |
|---|---|---|
| `snapshot_endpoints.py` | V4 | 抓 `/api/analysis/**` 端点快照，归档前后 diff，核对"删掉的路由数 == 预期" |
| `probe_api_locations.py` | V5 | 走真实 HTTP 端点采地点档案的 parent/children/siblings，归档前后应**逐字一致** |
| `probe_hierarchy_diff.py` | F4 | 量化「ws 的 location_parents」vs「抽取自带 loc.parent」的规模与分歧 |
| `probe_without_ws.py` | V5-b | 模拟 ws 数据不存在（归档后 / 新书），验证降级路径不空、不抛异常 |

## 推荐执行顺序

```bash
cd backend

# ① 归档前基线
python scripts/geo_archive/snapshot_endpoints.py before
python scripts/geo_archive/probe_api_locations.py before > /tmp/loc-before.txt

# ② 做归档改动

# ③ 重启后端（必须）

# ④ 归档后对比
python scripts/geo_archive/snapshot_endpoints.py after
python scripts/geo_archive/snapshot_endpoints.py --diff before after
python scripts/geo_archive/probe_api_locations.py after > /tmp/loc-after.txt
diff /tmp/loc-before.txt /tmp/loc-after.txt     # 期望：无输出

# ⑤ 降级路径（在 backend/ 下，需要 venv）
.venv/bin/python scripts/geo_archive/probe_without_ws.py
.venv/bin/python scripts/geo_archive/probe_hierarchy_diff.py
```

`probe_hierarchy_diff.py` / `probe_without_ws.py` 需要在后端 venv 里跑（要连 ORM/DB）：
用 `.venv/bin/python`，不要用系统 python。

## 2026-09-19 实测基线（归档前）

```
story 96: 地点 61 个 | 抽取有 parent 38 | ws 条目 10   → 两种口径不同 2 个（3%）
story 69: 地点 81 个 | 抽取有 parent 68 | ws 条目 76   → 两种口径不同 21 个（25%）

[无 ws 数据] story 96《胜利饭店》 parent=城里   siblings 25
[无 ws 数据] story 69《别院》     parent=翡翠湾 siblings 2
[无 ws 数据] story 69《老宅》     parent=None   siblings 0
```

关键：**旧代码在 ws 缺失时 siblings 恒为 `[]`**；现版本能从抽取事实反推。
