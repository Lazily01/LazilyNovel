# 调试 / 运维审视报告

> 角色：调试 / 运维（Debug & Ops）｜范围：外层仓库 `/Users/lazily/Desktop/懒人写作` + 内层 `LazilyNovel`
> 方法：调研 + 只读；代码检索全部经 codegraph（索引已 sync）。未修改任何文件、未跑任何写操作。

## 一句话结论

仓库卫生的雷集中在**外层**（无 `.gitignore`，把整个 LazilyNovel 子仓库当未跟踪暴露、还跟踪了 AI 生成知识库与 `.DS_Store`）；运行时最大的隐患是**分析引擎同进程挂载的单点故障 + a8dc832 那类"静态存在但运行不通"的盲区在后端 CI 里仍无门禁**；另有一枚会话凭证被提交进 git。未发现 P0 级（当前即致线上宕机）问题。

## 关键发现（按 P0 → P2 排序）

### P1

**1. 外层仓库缺失 `.gitignore` —— 仓库卫生的根因**
- 文件/路径：`/Users/lazily/Desktop/懒人写作/.gitignore`（不存在）
- 证据：`cat .gitignore` 为空；`git ls-files --others --exclude-standard` 显示 695 个 `LazilyNovel/` 文件 + `图标/`(53) + `小说文章/`(5) + `.playwright-mcp/`(117) + `.workbuddy/` + `.db-backup/` + `tw-probe.mjs` + `--full-page` + `工作台样式改进方案.html` 全部未跟踪；同时 `.qoder/repowiki/knowledge/...`（AI 生成知识库）与 `.DS_Store` 被**跟踪**（657 个跟踪文件多为前者）。
- 为什么：外层把整个子仓库当未跟踪暴露，临时/产物文件随时可能被误 `git add`；且 AI 工具产物进了版本库，制造大量无意义 diff。
- 建议：外层补 `.gitignore`，至少忽略 `LazilyNovel/`、`图标/`、`小说文章/`、`.playwright-mcp/`、`.workbuddy/`、`.db-backup/`、`.easycode/`、`*.html` 临时稿、`tw-probe.mjs`、`--full-page`、`.DS_Store`、`.qoder/`；并清理已跟踪的 `.qoder/repowiki` 与 `.DS_Store`。

**2. 会话凭证被提交进版本库**
- 文件/路径：`backend/scripts/.qimao_cookies.json`（已跟踪且 ` M` 修改态）
- 证据：`git status` 显示该文件被跟踪；内容为 `{savedAt, cookies}`（会话 cookie）；`git log` 显示已提交 3 次（abcf121 / 7e2b693 / 358985f）；内层 `.gitignore` 未忽略它（有 `backend/scripts/ab_out/` 等但无此文件）。
- 为什么：session cookie 进 VCS = 凭证泄露，且失效/换机器后成误导源。
- 建议：立即加入 `.gitignore` 并吊销/重发该 cookie；用 `git filter-repo` 从历史清除（仅建议，未执行）。泄露严重度取决于 cookie 是否仍有效——见"存疑"。

**3. 后端 CI 未运行 `check_star_import_globals.py`，a8dc832 盲区无门禁**
- 文件/路径：`.github/workflows/ci.yml`（backend job） + `backend/analysis_engine/scripts/check_star_import_globals.py`
- 证据：ci.yml backend job 仅 `compileall` + `ruff check app/` + `pip-audit`(continue-on-error) + `pytest`(sqlite) + pg 集成；**没有调用该脚本**。但该脚本 docstring 明确说它正是为防 a8dc832 类"漏搬 import 致链路静默失效半个月"而写，且 ruff F821 抓不到 `from ._context import *` 的漏名。前端 `npm run check:dead` 已进 CI，后端对应防护却没接。
- 为什么：历史上该盲区曾致功能静默失效半个月；如今后端仍无自动防护，重演风险高。`compileall` 只查语法、`pytest` 在 sqlite 下未必触达该路径，都兜不住。
- 建议：把脚本接入 backend CI（如 `python backend/analysis_engine/scripts/check_star_import_globals.py backend/analysis_engine/src`）；同时考虑放开 ruff 的 bugbear（B）系列以抓更多坏味道。

**4. 分析引擎同进程挂载：单点故障 + 顺序脆弱**
- 文件/路径：`backend/app/core/analysis_engine.py:21` `ensure_analysis_engine_importable` + `backend/app/main.py:51`（lifespan 调用）
- 证据：该函数在 lifespan 内 `sys.path.insert(0, _ENGINE_ROOT)` 注入全局，并 `from shared import bridge` + `bridge.register_business_capabilities(...)`；任一 import 失败→lifespan 抛错→uvicorn 整体起不来。`backend/main.py` 的 `reload_dirs=["app"]` 不监控 `analysis_engine/`，热更无效；且 `start.command` 走 `python main.py`、`Dockerfile` 走 `uvicorn app.main:app`——两条入口。
- 为什么：挂载链路任一处坏都让整个后端不可用；"src 绝不能顶层 import、只能函数内延迟 import"是隐含不变量，新人易踩；analysis_engine 作为独立包靠 sys.path 挂载，跨边界 `import src.*` 正是 a8dc832 的失效形态。
- 建议：把"引擎挂载成功/降级"上报为 `/readyz` 健康维度（app up 但 engine degraded 应可观测）；为 analysis_engine 加独立冒烟 import 测试；统一入口（弃用 main.py shim，统一 `uvicorn app.main:app`）。

### P2

**5. 后端缺类型检查（mypy 缺席）**
- 证据：`requirements-dev.txt` 无 mypy；ci.yml 无 type-check 步骤；`check_star_import_globals.py` docstring 承认 mypy 在 star-import 布局下不可靠故未用。前端有 `tsc -b`（build 步骤）。
- 为什么：后端仅靠 ruff F + 测试，类型回归靠人工，重构风险高于前端。
- 建议：类型补全后逐步引入 mypy（先 `--check-untyped-defs` 跑纯函数模块）。属有意取舍，非缺陷。

**6. 异常吞没无自动防护**
- 证据：ruff 默认 E4/E7/E9/F 含 E722（裸 `except:` 会被抓），但 `except Exception: pass` 类静默吞异常无 lint 覆盖；CI 无相关检查。
- 为什么：静默吞异常会掩盖分析链路失败，加剧"运行不通但无报错"盲区。
- 建议：CI 加一次性扫描 `except Exception:` 后接 `pass`/空块，重点复核 analysis_engine 的 service 层。

**7. `start.command` 启动探针窗口过短、入口不一致**
- 证据：`start.command:75` 后端 `sleep 3` + curl `/api/stories`；`:101` 前端 `sleep 4` + curl。慢机器/大迁移下易误报"启动失败"。且 `start.command` 受 `settings.reload` 控制，`Dockerfile` 用无 reload 的 `uvicorn`，两套行为需对齐。
- 建议：探针改为轮询直到超时（如 30s）；明确/统一两套入口差异。

**8. 疑似僵尸前端依赖 `@tauri-apps/*`**
- 证据：codegraph 对 `@tauri-apps/api` 零 import 命中，且仓库无 `tauri.conf.json`/`src-tauri`；但 `package.json` 含 `@tauri-apps/api` + `plugin-dialog` + `plugin-shell`。
- 为什么：若未接入桌面构建则是死重，增大安装体积并掩盖未用 API（`npm run check:dead` 通常只覆盖代码级死代码，不覆盖依赖级）。
- 建议：确认是否在桌面分发渠道使用；若无则移除。见"存疑"。

**9. 外层跟踪 AI 生成知识库（现正被删除）**
- 证据：`git status` 显示大量 ` D .qoder/repowiki/knowledge/zh/...` 未提交删除。
- 为什么：自动生成内容进 VCS 属噪声，随 AI 工具反复变更制造大量 diff。
- 建议：随外层 `.gitignore` 一并忽略 `.qoder/`。

## 值得肯定

- 内层 `.gitignore` 结构清晰、分组合理，已覆盖 `*.db`/`*.log`/`backend/logs/`/`frontend/logs/`/`.codegraph/`/`.tasks/` 等，并修正了曾误忽略 `*.md` 的问题。
- CI 设计成熟：paths-filter 并行 job、concurrency 取消旧跑、SQLite + PG 双轨测试、compileall 兜底语法、前端 `check:dead` 先于 lint/test/build、pip-audit 已就位（待转硬门禁）。
- 启动链路有防御：`reload_dirs=["app"]` 规避 logs 写入触发 reload 死循环；`start.command` 先 alembic 后启动、失败快速退出；用 venv 绝对路径避免 pyenv 劫持。
- 依赖版本策略清晰（`requirements.txt` 注释标明 `==` 锁定 vs `>=` 浮动；sentence-transformers 重型依赖移出主依赖加速 CI；`bcrypt==4.0.1` 精确锁规避 passlib 不兼容）。
- 日志走 `logging.getLogger(__name__)`（非 print 满天飞），统一经 uvicorn handler 输出带级别日志；dev 落 `backend/logs/backend.log`，prod 走 stdout 由容器采集。
- `check_star_import_globals.py` 思路扎实（AST 而非 symtable，专门对抗 ruff/mypy 在 star-import 上的盲区）。

## 存疑 / 需人工确认

- `@tauri-apps/*` 是否真的僵尸（可能用于未提交的桌面构建分支）——需确认有无隐藏 import 或独立 build target。
- `backend/scripts/.qimao_cookies.json` 中的 cookie 是否仍有效、是否关联真实账号，决定泄露严重度。
- 后端是否计划引入 mypy（当前有意取舍还是暂未排期）。
- `design-previews/`、`docs/design/*.html`、`backend/tests/test_chapter_fact_store_scenes.py` 等未跟踪项是临时 WIP 还是应入库。
- 分析引擎 `src` 是否曾 `pip install -e`（决定 `find_spec("src")` 命中、sys.path 注入被跳过的实际路径）。
