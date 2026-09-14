# QA / 测试审视报告

> 角色：QA / 测试。只读调研，未运行任何测试、未改动代码。
> 方法：codegraph 探查 + 直接读 CI/测试源码；证据均附 `文件:行号`。

## 一句话结论

防护最薄弱的恰恰是出过事的 `analysis_engine`：CI 的 `ruff`/`compileall` 只扫 `app/`，量身定做的「漏搬 import」检测器 `check_star_import_globals.py` 没进 CI，且 `main.py` 启动把引擎初始化整个 try/except 吞掉——导致「接线断裂」类 bug 在 CI 全绿、生产静默失效（与 `a8dc832` 如出一辙）。

## 关键发现（按 P0 → P2）

### P0
1. **`check_star_import_globals.py` 未接入 CI** — `.github/workflows/ci.yml`（全文件无引用）；`grep` 全仓仅脚本自身引用。
   这是为修复 `a8dc832`（漏搬 import 致世界观构建链失效 3 周）专门写的 AST 检测器，能抓 `ruff F821` 抓不到的 `from ._context import *` 漏搬类缺陷。但它既不在 CI、也无 pre-commit（仓库根无 `.pre-commit-config.yaml`）。**最该挡住此类 bug 的工具没通电。**
   建议：在 `backend` job 加一步 `python analysis_engine/scripts/check_star_import_globals.py backend/analysis_engine/src/services`。

2. **CI 静态检查不覆盖 `analysis_engine/`** — `ci.yml:81` `compileall -q app/`、`ci.yml:90` `ruff check app/`。
   `analysis_engine`（4.16 万行）与 `app/` 平级、独立目录，两步都只针对 `app/`。后果：引擎内语法错误 / 未定义名 / 漏搬 import 在快速 CI 路径上**完全不可见**，只有 `backend-pg` 集成测试间接 import 时才可能暴露（且仅 import 期错误，不含运行时 `NameError`）。
   建议：`ruff check app/ analysis_engine/src` 与 `compileall app/ analysis_engine/src`；或把引擎纳入统一 lint 路径。

### P1
3. **`main.py:85-102` 吞掉整个分析引擎初始化异常** — `except Exception as exc: logger.warning("作品分析引擎初始化失败…")`。
   引擎 import/语法错误被静默吞掉，应用照常启动、`/api/analysis` 不可用且无健康信号区分「引擎在线/掉线」。这与 `a8dc832` 里「每章 NameError 被 pipeline try/except 吞掉」是同一类「静默失效」反模式——连 app 级冒烟测试都抓不到（启动不抛错）。
   建议：启动自检对引擎做**显式健康探针**；至少把 `ensure_analysis_engine_importable()` 的失败在 `is_prod` 上升级为启动失败或强告警。

4. **`analysis_engine/src/services/` 31 个模块、零测试文件** — `find backend/analysis_engine -name 'test_*.py'` 结果为空。
   `world_structure_agent`、`spatial_completion_agent`、`consistency_service`、`conflict_detector` 等核心链路无行为测试。唯一的 `test_world_structure_cycle.py` 跑的是环检测，不跑 `process_chapter` 构建链——所以 `a8dc832` 的运行时 `NameError` 在 3 周里无任何测试触达。
   建议：为 `world_structure_agent.process_chapter` / `spatial_completion` 写最小端到端（mock LLM）冒烟测试，断言「WorldStructure 行被创建、父子关系写入」。

5. **SQLite 测试用 `Base.metadata.create_all` 而非 Alembic** — `test_analysis_results.py:13` `Base.metadata.create_all(bind=engine)`；`conftest.py:15` `sqlite:///:memory:`。
   快速 CI 路径的库表由 ORM 元数据现建，与生产（29 个 Alembic 迁移） schema 可能漂移而检测不到。团队已意识到此风险，仅由 `backend-pg`（`ci.yml:161` `pytest -m integration`）覆盖迁移语义，但 `Base.metadata` 与 `alembic head` 是否一致**无持续校验**。
   建议：加一条对 SQLite 测试库跑 `alembic check`/对比 `Base.metadata` 与 head 的守护测试。

6. **前端 `src/analysis/` 126 文件仅 5 测试（≈4%），却在被大规模改动** — `find frontend/src/analysis -name '*.test.*'` 仅 5 个（novelMap 可视化 + novelPaths/spatialLabels）。
   任务背景明确 `analysis/` 子系统正在重写，却基本裸奔；一致性/冲突/层级等 domain 逻辑无测试。前端总计 129 tsx / 22 测试文件，覆盖率极低。
   建议：优先补 `analysis/` 下状态管理（zustand store）与「冲突/一致性结果」纯函数单测，独立于组件。

7. **`backend/app/services/` 约 21 个模块未被任何测试引用（含高价值 LLM 生成服务）** — grep 全仓 tests 无引用：
   `chapter_writer` `script_writer` `outline_service` `style_service` `audiobook_service` `manga_jobs` `market_service` `script_service` `storyboard_service` `image_model` `llm_endpoint_service` `tts_service` `similarity_service` `recall_service` `prompt_presets` `prompts` `mode_rules` `narrative_rules` `deai_rules` `craft_material_generator` `blueprint_init` `blueprint_service_addon`。
   这些驱动付费 LLM 调用 / 用户态生成，零测试，重构即无网。
   建议：对生成类 service 至少加「输入→prompt 组装→输出解析」的纯函数单测（mock 模型端点）。

### P2
8. **无路由注册完整性 / 模块 import 冒烟测试** — `grep` 仅 `test_analysis_results.py`/`test_chapter_revision.py`/`test_ai_conversations.py` 用 `TestClient(app)`，但只断言具体接口，不校验「所有 router 均已注册、所有模块可 import」。
   建议：加 `test_import_smoke.py`：逐一 `import` 各 `routers/*` 与 `services/*`，并对 `app.routes` 做白名单断言。

9. **`test_task_manager.py:123,125` `time.sleep(0.01)` 时序断言** — 基于睡眠的并发/取消断言，CI 负载高时可能偶发 flaky。
   建议：改用 `event.wait(timeout=)` 或确定性计数，避免裸 `sleep`。

10. **`test_health_check.py` 手搓 `_FakeDb/_FakeQuery`** — 行为断言清晰（值得肯定），但假对象未实现真实 ORM 语义，可能随真实查询方式漂移而不红。
    建议：关键路径改用 `TestClient` + 真实 in-memory 表，假对象仅用于纯函数分支。

11. **`pip-audit` 为 `continue-on-error`（咨询级）** — `ci.yml:94-101`。当前合理，治理到 0 后应转为硬门禁。

## 值得肯定
- CI 四 job 并行 + paths-filter + `cancel-in-progress`，资源与反馈效率好（`ci.yml:21-49`）。
- 独立 `backend-pg` job 用真 pgvector 跑 PG 专属语义（DEFERRABLE、迁移链），主动应对 SQLite/PG 漂移（`ci.yml:116-161`）。
- 前端「可达性检查」`scripts/check-dead-code.mjs`（`ci.yml:187`）能抓 tsc/eslint/vitest 都抓不到的死代码，设计动机清晰（`check-dead-code.mjs:1-20`）。
- `check_star_import_globals.py` 本身实现严谨（AST 任意深度绑定收集），是正确工具，只差通电（见 P0-1）。
- `test_health_check.py` 用具体用例测「伏笔四态/角色消失」等行为，是好的测试范本。
- `conftest.py` 用 `StaticPool` 让 `TestClient` 与 fixture 共用 in-memory 连接，工程上用心。

## 存疑 / 需人工确认
- **快速 CI 是否真触达 `analysis_engine` import**：非 integration 测试里只有 `TestClient(app)` 的用例会经 lifespan 触发导入，而该导入被 `main.py:85-102` 吞掉——需确认快速路径是否对引擎做 import 断言（倾向：无）。
- **`Base.metadata` 与 Alembic head 是否一致**：未做 diff，可能存在已漂移（见 P1-5）。
- **`test_ai_conversations_e2e.py` 稳定性**：用 `http.server` 线程起本地 mock server（非外网），但仍属网络 e2e，CI 偶发需观察。
- **前端 5 个 `analysis/` 测试是否「活」**：是否覆盖有效逻辑、还是接近死代码（ALLOWLIST 之外），需人工过一眼。
