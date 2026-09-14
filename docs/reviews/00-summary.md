# 软件工坊 · 六角色会审总报告

> 会审对象：`LazilyNovel`（分支 `main`，41 项未提交改动）
> 会审日期：2026-09-11
> 角色：产品评审 / 代码审查 / 安全审计 / QA 测试 / 设计系统 / 调试运维
> 纪律：全程只读，未改动任何代码；代码导航走 `codegraph`（索引已 sync）

---

## 一句话结论

**地基是好的，但门禁是空的。** 架构分层、安全习惯、核心业务闭环都扎实；真正危险的不是"写错了什么"，而是**"出错了没人知道"**——两条最该拦住事故的防线（凭证忽略、引擎静态检查）目前都不通电。

---

## 交叉验证：三位专家独立撞到同一批问题

三个角色在互不通气的情况下指向同几个点，置信度高，我已逐条复验：

| 发现 | 独立命中角色 | 我的复验结果 |
|---|---|---|
| 七猫 cookie 入库 | 产品 / 安全 / 运维 | ✅ 属实，**且比专家判断更严重**（见 P0-1） |
| 引擎侧静态检查缺失 | QA / 运维 | ✅ 属实，检测脚本零调用点 |
| 两套设计语言并存 | 产品 / 设计 | ✅ 属实，79 个硬编码色值 |
| HTML→纯文本重复实现 | 代码 / 产品 | ✅ 属实 |

---

## P0 · 建议今天就处理

### P0-1 七猫登录凭证已入库 **并已推送到远程**

- 文件：`backend/scripts/.qimao_cookies.json`（含 `acw_sc__v2` 等真实会话 cookie）
- 首次入库：`358985f`（2026-08-16）；含它的提交共 3 个
- `.gitignore` **从未覆盖**它（`git check-ignore` 无命中）
- ⚠️ **关键**：`origin/main` 中**已存在该文件**——已推送到 `github.com/Lazily01/LazilyNovel`
- 仓库当前为 **private**，所以尚未公开泄露。但这只降低影响面，不改变定性：凭证一旦离开本机，就该视为已泄露

**行动（严格按此顺序）**：
1. **先轮换**——重新登录七猫拿新 cookie。历史清理撤不回已经离开本机的东西，轮换才是真正的止血。
2. `git rm --cached backend/scripts/.qimao_cookies.json`，并写入 `.gitignore`
3. 清理历史：`git filter-repo --path backend/scripts/.qimao_cookies.json --invalidate-blob`（参照项目已有 `SECURITY.md` 的流程）
4. 强制推送前确认仓库确为 private，并通知所有协作者重新克隆

> 细节见 `03-security-audit.md`

### P0-2 静态检查门禁不覆盖分析引擎

- `ci.yml:81` `compileall -q app/`、`ci.yml:90` `ruff check app/` —— **只扫 `app/`**
- 4.16 万行的 `backend/analysis_engine/` 语法错误、未定义名、漏搬 import 在快速 CI 路径**完全不可见**
- 更讽刺的是：专为 `a8dc832`（漏搬 import 导致世界观链路自 08-21 静默失效半个月）写的检测器 `analysis_engine/scripts/check_star_import_globals.py`，**全仓零调用点**——没进 CI，也没进 pre-commit
- 前端反倒有 `npm run check:dead` 进了 CI（`ci.yml:187`）

**行动**：CI 加两行，把 `app/` 换成 `app/ analysis_engine/`；再把 `check_star_import_globals.py` 接进 CI。

> 细节见 `04-qa-testing.md`、`06-debug-ops.md`

---

## P1 · 建议排期处理

| # | 问题 | 位置 | 影响 |
|---|---|---|---|
| 1 | 鉴权形同虚设：硬编码 `user=1`，无登录接口 | `app/deps.py:43` | 约 30 个路由（正文 / LLM key / 导入导出 / 市场抓取）依赖它；本机无碍，一旦暴露局域网即全部裸奔 |
| 2 | 引擎初始化静默吞异常 | `app/main.py:85-102` | import 失败只告警，应用照常启动、`/api/analysis` 静默掉线——与 `a8dc832` 同一反模式 |
| 3 | prod 强校验静默失效 | `app/main.py:35` | 仅在 `APP_ENV=prod` 时执行；漏设环境变量则以默认 `SECRET_KEY` + sqlite 静默运行 |
| 4 | HTML→纯文本 5 套实现行为漂移 | `main_app_bridge.py:47`、`chapter_quality.py:165`、`script_service.py:89`、`writing_context.py:26`、`chapter_text.py:27` | 字数口径与 LLM 喂料不一致；`chapter_text.py` 自称"全项目唯一实现"与事实矛盾 |
| 5 | 人物工作台脱离 token，不跟随皮肤 | `frontend/src/analysis/world-v2.css` | 79 个去重硬编码色值；同色系用了 `#0f7657 / #0f7a59 / #147657 / #0e7354` 四种，均与全局 `--c-brand:#10b981` 不符；切暗色皮肤时仍是米色亮底 |
| 6 | 同一「主操作按钮」三套长相 | 主应用 `.brand-button` / 书架页 `.ws2-go` / 人物页硬编码 | 你最反感的"每页一套样式"已真实发生 |
| 7 | 分析子系统 12 页平级 + 空间视图三件套重叠 | `analysis/pages/` | MapPage / ChapterMapPage / GraphPage 雷同；EncyclopediaPage 与 FactionsPage 重合 |
| 8 | 外层仓库无 `.gitignore` | `/Users/lazily/Desktop/懒人写作` | 把整个 LazilyNovel 子仓库及 `图标/`、`小说文章/` 当未跟踪暴露；还跟踪了 `.DS_Store` |
| 9 | service 层「加文件式」膨胀 | `blueprint_service_addon.py`（仅 2 处引用）、`blueprint_init.py` | `_addon` / `_init` 后缀是未完成重构的痕迹 |
| 10 | 启动静默吞异常 + 测试用 SQLite 而非 Alembic | `backend/tests/` | schema 漂移无校验；`analysis_engine/src/services/` 31 模块零测试 |

---

## 值得肯定（不是客套，有证据）

- **引擎边界干净**：`analysis_engine` 仅经 `main_app_bridge.py` **只读**主应用表，无写泄漏；挂载点单一
- **LLM 信任边界有防护**：LLM 输出走 Pydantic 校验 + 确定性后处理，Fernet 加密存储 key，SQL 全参数化，CORS 白名单——`03-security-audit.md` 给出的是"少数缺口"而非"系统性失守"
- **核心闭环真跑通**：「扫榜 → 拆解 → 拍板 → 出规划 → 建书 → 写作」在 `MarketFlow` 内端到端可用，且带双重恢复；建书管线已统一到 `story_bootstrap`
- **本次 31 个未提交改动经核查是净改进**：行锁防并发、`chapter_num` 修正，前端 diff 无 `console.log` / `any` 噪声
- **token 地基设计得对**：单一来源 `--c-*` + 三套皮肤 + shadcn 语义变量，`AppModal` 的无障碍实现也到位——问题出在"表层实现各自为政"，不是地基错

---

## 存疑 · 需你本人确认

1. `docs/design/workbench-v3.html` 与 `workbench-v4.html` 并存——**哪个是当前真相？** v3 是否已废弃？
2. 未跟踪的 `frontend/src/components/homePage/genWizard/PrintingView.tsx`（"付印视图"）全仓零引用——是没接线，还是已放弃？
3. `MarketFlow` 与 `WorkflowPage` 两套"大纲"存储是否会分叉？建书后从大纲弹窗进工作流，看到的是同一份吗？
4. `.env` 的实际值、`market_service` 调外部脚本是否走 shell——需要你确认运行环境后才能定级。

---

## 建议的处理顺序

1. **今天**：P0-1 轮换 cookie + 入库清理；P0-2 CI 补两行（改动极小，收益最大）
2. **本周**：P1-2 / P1-3（启动不再静默吞异常）、P1-1（至少加个"仅本机"的显式护栏）
3. **排期**：P1-4 纯文本实现收敛为单一函数、P1-5/6 设计 token 收口
4. **待你拍板**：P1-7 的 12 页信息架构要不要合并（这条涉及产品决策，我不擅自动）

---

## 分报告索引

| 报告 | 文件 |
|---|---|
| 产品评审 | `docs/reviews/01-product-review.md` |
| 代码审查 | `docs/reviews/02-code-review.md` |
| 安全审计 | `docs/reviews/03-security-audit.md` |
| QA / 测试 | `docs/reviews/04-qa-testing.md` |
| 设计系统 | `docs/reviews/05-design-system.md` |
| 调试 / 运维 | `docs/reviews/06-debug-ops.md` |
