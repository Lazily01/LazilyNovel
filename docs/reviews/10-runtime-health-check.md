# 运行时体检报告

**日期**：2026-09-12 02:20
**方法**：**不看旧报告，直接查当前运行中的进程与真实日志**
**背景**：此前 00~09 号报告均为静态代码审查。本报告是第一次对照「真实运行状态」。

---

## 一句话结论

**之前所有报告都建立在错误的前提上——大家读的是两天前的旧日志。**

当前后端进程已运行 **48 小时**，它的日志根本不在 `backend/logs/backend.log`，而在 `/tmp`。把真实日志翻开后，发现 **84 次 Traceback、56 次 ERROR**，其中两个是**稳定复现的真 bug**，此前从未被任何一轮评审发现。

---

## 🔴 P0-1：修复早就写好了，但进程从没重启过

| 项 | 值 |
|---|---|
| 后端进程 PID | 31844 |
| 进程启动时间 | **2026-09-10 02:03:14** |
| 已运行 | **48 小时** |
| `a8dc832` import 修复落盘时间 | **2026-09-11 00:46** |

**修复比进程晚 22 小时落盘 → 一次都没生效过。**

这是昨晚调查员标为"存疑 #1：运行中进程与 HEAD 不一致"的真正答案。**结论：重启后端是当前一切层级问题的前置动作，不做这一步，后面所有验证都是无效的。**

---

## 🔴 P0-2：日志断流两天，且直接误导了排查

```
当前进程的 stdout/stderr  →  /private/tmp/lazily-backend.log   (843 KB, 最后写入 09-10 23:13)
backend/logs/backend.log  →  13.5 MB, 最后写入 09-09 16:02  ← 旧进程的日志
```

**危害（不是洁癖，是已经造成了实际损失）**：
- 昨晚调查员引用的 `backend.log:153832 Snapshot saved: novel=96 ...` 等行号，**全部来自 09-09 的旧进程**
- 它据此得出的"tag=tier 0 次"等观察，**需要重新核对**
- `/tmp` 在 macOS 重启后会被清理 → **这 48 小时的日志随时可能永久丢失**

**根因**：`start.command` 与手动启动的日志重定向目标不一致。需统一。

---

## 🔴 P0-3：`merge.py:63` 解包 bug —— 新书别名接口必 500

**代码**（`analysis_engine/src/services/alias_resolver/merge.py`）：

```python
:58  async def _build_merged(novel_id: str) -> dict[str, str]:   # ← 声明返回 dict
:62      if not dict_rows and not fact_rows:
:63          return {}                                            # ← 只返回 1 个值
:196     return _groups_to_map(...), dict(freq)                    # ← 这里返回 2 个值（元组）
```

**调用方**（`map_builder.py:68`）：
```python
alias_map, freq = await _build_merged(novel_id)   # ← 按元组解包
```

**后果**：
| 情况 | 结果 |
|---|---|
| 实体字典与章节事实都为空（**新书 / 未分析的书**） | `return {}` → 解包 0 个值 → **`ValueError: expected 2, got 0`** |
| 正常有数据 | 返回元组 → 工作正常 |

**实测**：`/tmp` 日志中该错误出现 **54 次**。
**引入时间**：`abcf121`（**2026-08-21**），已存在 **3 周**。
**类型**：与 `a8dc832`、tiers 恒空**完全同一类** —— 重构时漏改分支。

> 顺带：类型注解 `-> dict[str, str]` 本身也是错的，应为 `tuple[dict[str, str], dict[str, int]]`。注解错会导致静态检查无法发现这个 bug。

---

## 🔴 P0-4：引擎侧 530 个静态违规，CI 一个都看不到

实测 `ruff check`：

| 目录 | 结果 |
|---|---|
| `app/`（主应用，CI 有扫） | ✅ **All checks passed** |
| `analysis_engine/`（引擎，**CI 不扫**） | ❌ **530 违规** |

| 规则 | 数量 | 含义 |
|---|---|---|
| **F405** | **356** | 引用了来自 `import *` 的符号，**静态分析无法确认其存在** |
| F401 | 145 | 未使用的 import |
| E741 | 16 | 歧义变量名 |
| F841 | 13 | 未使用的变量 |

**356 个 F405 就是 `a8dc832` 那类事故的土壤**——`world_structure_store is not defined` 能潜伏半个月，正是因为静态检查在这块完全失明。

**修法**：CI 把 `app/` 换成 `app/ analysis_engine/`。**注意**：530 个问题不能一次性全修，建议先只开 **F821/F405**（未定义名），这是真正会炸的那类。

---

## 🟠 P1-1：`conflicts.py:34` 把 dict 当对象用

```python
analysis_engine/src/api/routes/conflicts.py:34
    end = body.chapter_end if body and body.chapter_end else novel.total_chapters
                                                               ^^^^^^^^^^^^^^^^^^^^
    AttributeError: 'dict' object has no attribute 'total_chapters'
```

**实测出现 2 次**。`novel` 现在是 **dict**，但代码仍按 ORM 对象访问属性。
**引入时间**：`778920c`「数据访问层统一——引擎21表ORM化、裸SQL层清零」的遗留 —— **ORM 化改了数据层，没改消费方**。

→ 冲突检查功能在特定路径下直接 500。

---

## 🟠 P1-2：别名解析把中文助词当成人物名

真实日志（`/tmp/lazily-backend.log`）：

```
Dict override for blocked name '的人'   (freq=82, type=person)
Dict override for blocked name '的手'   (freq=79, type=person)
Dict override for blocked name '他的'   (freq=73, type=person)
Dict override for blocked name '她的'   (freq=30, type=person)
Dict override for blocked name '渊的'   (freq=49, type=person)
Dict override for blocked name '晚晴的' (freq=33, type=person)
Dict override for blocked name '的声音' (freq=43, type=person)
Dict override for blocked name '的那'   (freq=36, type=person)
```

**双重问题**：
1. 这些明显是**助词/短语碎片**（"的人""他的手""的声音"），不是人名 —— 抽取环节的过滤不够
2. 日志说它们是 **"blocked name"（已被屏蔽），却又 "Dict override"（被字典覆盖）** —— 意味着**字典优先级高于屏蔽名单**，屏蔽被绕过了

`老太太` / `林先生` / `大小姐` 这类称呼可能是合理的，但「的X」系列绝对是脏数据。

**建议**：① 屏蔽名单优先级应高于字典覆盖，或至少对"以「的」结尾"的候选做硬拦截；② 排查这些脏数据是否已落库到实体表。

---

## 🟡 P2：`/api/stories/96/` 被请求 964 次

`/tmp` 日志中的请求分布：

| 路径 | 次数 |
|---|---|
| `/api/stories/96/` | **964** |
| `/api/stories/69/` | 158 |
| 其余各书 | 22 |

96 是《许三观卖血记》。964 次远超正常浏览量，**疑似前端轮询未正确停止**（useEffect 依赖抖动 / 轮询定时器未清理 / 错误重试无退避）。

建议前端打开 Network 面板确认是否存在重复请求风暴——**在 P0-3 未修的情况下，这会持续放大 500 错误**。

---

## 汇总：本次新发现（此前 10 份报告均未覆盖）

| # | 严重度 | 问题 | 位置 | 证据 |
|---|---|---|---|---|
| 1 | 🔴 | 进程 48 小时未重启，修复从未生效 | 运行时 | 进程启动 09-10 02:03 vs 修复 09-11 00:46 |
| 2 | 🔴 | 日志断流 2 天且落点错位，误导排查 | 启动脚本 | backend.log 停在 09-09；真实日志在 /tmp |
| 3 | 🔴 | `_build_merged` 解包 bug，新书必 500 | `alias_resolver/merge.py:63` | 54 次 ValueError |
| 4 | 🔴 | 引擎 530 违规（含 356 F405），CI 不扫 | `analysis_engine/` | ruff 实测 |
| 5 | 🟠 | dict 当对象用 | `routes/conflicts.py:34` | 2 次 AttributeError |
| 6 | 🟠 | 助词被当人物名 + 屏蔽被字典覆盖 | alias_resolver | 日志 8+ 条 |
| 7 | 🟡 | 单接口被请求 964 次 | 前端轮询 | 日志分布 |

---

## 建议动作（按顺序）

1. **立刻重启后端** —— 这一步不做，其余验证都不可靠
2. **停掉当前进程前先备份 `/tmp/lazily-backend.log`** —— 否则 48 小时证据永久丢失
3. 修 `merge.py:63` → `return {}, {}`（**一行**），并把类型注解改对
4. 修 `conflicts.py:34` → `novel["total_chapters"]`（或按新数据层规范取）
5. 统一 `start.command` 的日志路径到 `backend/logs/`
6. CI 加扫 `analysis_engine/`，**先只开 F821/F405**
7. 排查前端 `/api/stories/96/` 的 964 次请求

---

## 局限

- 仅分析了 `/tmp/lazily-backend.log`（09-10 至 09-10 23:13）。**09-10 23:13 之后到现在的日志缺失**（该时段进程仍在跑但无输出，或输出到了别处）
- 未做前端运行时验证（本轮只查后端）
- `/tmp` 日志只有 8386 行，可能不是完整启动周期

---

# 修复执行记录（2026-09-12 03:15）

## 已修复并验证

### ✅ 修复 1：`alias_resolver/merge.py` 解包 bug

```diff
-async def _build_merged(novel_id: str) -> dict[str, str]:
+async def _build_merged(novel_id: str) -> tuple[dict[str, str], dict[str, int]]:
     """Build alias map by merging entity_dictionary AND chapter_facts sources.
+
+    Returns ``(alias_map, freq)``. 早退分支必须返回同构的二元组 —— 调用方
+    ``map_builder.build_alias_map`` 按元组解包；此处曾 ``return {}``，导致
+    新书/未分析书籍调用时 ``ValueError: not enough values to unpack``。
     """
     dict_rows, fact_rows, novel_title = await _load_alias_sources(novel_id)

     if not dict_rows and not fact_rows:
-        return {}
+        return {}, {}
```

**顺带修的**：类型注解 `-> dict[str, str]` 本身就是错的，正是它让静态检查无法发现这个 bug。

**验证（实测）**：

| 接口 | 修复前 | 修复后 |
|---|---|---|
| `GET /api/analysis/novels/96/entities` | 500（ValueError） | ✅ **200** |
| `GET /api/analysis/novels/69/entities` | 500（ValueError） | ✅ **200** |

新日志：`Traceback: 0`、`ValueError: 0`、`not enough values: 0`
日志实证正常工作：`Built alias map for novel 96: 10 aliases`、`Built alias map for novel 69: 19 aliases`
（并能看到规则在跑：`别名规则(姓氏简称): 小曼 → 林小曼`、`Removed cross-character aliases for 69: [('林建国', '他爹')]`）

### ✅ 修复 2：`routes/conflicts.py:34` dict 当对象用

```diff
-    end = body.chapter_end if body and body.chapter_end else novel.total_chapters
+    # novel 是 dict（novel_store.get_novel 返回），不是 ORM 对象。
+    # 兜底到已查出的最大章节号，避免 total_chapters 为空时再炸。
+    default_end = novel.get("total_chapters") or max(ch["chapter_num"] for ch in chapters)
+    end = body.chapter_end if body and body.chapter_end else default_end
```

**验证（实测，零 LLM 成本 —— 传超大 `chapter_start` 让所有章节被范围过滤跳过）**：
`POST /api/analysis/novels/96/conflicts/check {"chapter_start": 99999}` → ✅ **HTTP 200**，返回正常空结果结构。

### ✅ 顺带完成：全仓同类问题扫描

grep 了引擎侧所有 `novel.<attr>` 访问：
- `novel_store.py:136-174`、`pipeline.py:786`、`entity_dictionary_store.py:117` → 都是 `session.get(AnalyzerNovel, ...)` 拿的 **ORM 对象，正确**
- **只有 `conflicts.py:34` 一处漏改**（已修）

## 已完成的重启与治理

### ✅ 重启后端（按 `start.command` 的方式）

| | 修复前 | 修复后 |
|---|---|---|
| PID | 31844 | **89573** |
| 启动时间 | 09-10 02:03（48 小时未重启） | **09-12 03:14** |
| 启动方式 | 手动 `uvicorn app.main:app` | **`python main.py`**（与 start.command 一致） |
| 数据库迁移 | **被跳过** | ✅ 已执行 `alembic upgrade head` |
| 日志落点 | `/tmp/lazily-backend.log`（重启即丢） | ✅ **`backend/logs/backend.log`** |

### ✅ `a8dc832` 修复终于生效（零成本验证）

对 `analysis_engine/src/services/world_structure_agent/` 跑 `ruff --select F821`：
**All checks passed!** —— 那个曾经崩掉的 `world_structure_store is not defined` 已彻底消失。

**结论：层级链的上游生产者（`WorldStructureAgent.process_chapter`）现在具备正常工作的条件**。昨晚调查员列的 P0-1（上游失效）随重启一并解决。

### ✅ 日志已备份

`/tmp/lazily-backend.log`（48 小时的运行时证据，843 KB）→ `backend/logs/backend-2026-09-10-runtime.log`
**原因**：`/tmp` 在 macOS 重启后会被清理，不备份就永久丢失。

## 遗留（本次未动，需决策）

| # | 问题 | 为什么没动 |
|---|---|---|
| 1 | `tiers` 冷启动（昨晚 P0-2/3/4） | 涉及三处代码改动 + 管线接线，需先观察重启后的实际行为再定 |
| 2 | CI 加扫 `analysis_engine/` | ⚠️ **不能直接加** —— 引擎有 530 违规，直接加会让 CI 全红。只能先开 `F821`（当前 0 违规，可安全加），后续逐步收紧 |
| 3 | 别名「的」字污染 + 屏蔽被字典覆盖 | 需先理解屏蔽/覆盖的优先级设计意图，属逻辑改动，风险中 |
| 4 | 前端 `/api/stories/96/` 964 次请求 | 属前端问题，需浏览器实测（Network 面板） |
| 5 | 层级数据修复（96 的 23 条荒唐关系） | 建议等重启后的第一次重建结果出来再定，可能有变化 |

## 验证方式说明

- 修复 1 的验证是**真实请求**（96/69 两本先前必崩的书）
- 修复 2 的验证是**真实的零成本请求**（走完修复那行代码，但用范围过滤跳过所有 LLM 调用）
- `a8dc832` 的验证是**静态检查**（F821），非运行时 —— 真正的运行时确认需要跑一次层级重建（**会产生 LLM 成本**，已留给你决定）

**未做的验证（明确声明）**：层级重建的端到端复验、前端 964 次请求的复现。这两项需要你确认后再做。

