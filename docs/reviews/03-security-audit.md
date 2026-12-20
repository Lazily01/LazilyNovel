# 安全审计报告

> 审计对象：LazilyNovel（本机运行的个人小说写作 SaaS，FastAPI + React 19）
> 审计视角：安全审计（Security Audit） | 方法：codegraph 索引 + 只读命令
> 范围：凭证入库、LLM trust boundary、鉴权边界、密钥管理、CORS/SQL/上传/前端
> 说明：全文不抄录任何真实密钥/token/cookie 的值，一律用 `***（已截断）` 表示。

## 一句话结论

**头号问题是 `.qimao_cookies.json` 真实登录 cookie 已被 git 跟踪并进了 3 次提交历史、且未被 .gitignore 覆盖（P0）；** 其次，鉴权形同虚设（`get_current_user` 不校验任何身份、只硬编码返回 user=1），一旦暴露到局域网/公网，约 30 个接口将完全裸奔（P1）。其余维度（LLM 输出校验、SQL 参数化、Fernet 加密）实现相对扎实，未发现高危。

---

## 关键发现（按 P0 → P2 排序）

### P0 — 凭证入库：`.qimao_cookies.json` 真实 cookie 进仓库

- **证据**
  - `git status`：` M backend/scripts/.qimao_cookies.json`（` M` = 已被跟踪 + 工作区改动，非 `??` 未跟踪）。
  - `git log --all --oneline -- backend/scripts/.qimao_cookies.json`：该文件出现在 **3 个提交**中（`358985f` 新增、`7e2b693`、`abcf121` 改动）。
  - 文件结构（仅看键名，未读值）：`{ "savedAt": <int 时间戳>, "cookies": [ <长度≈1966 的 cookie 数组> ] }`，其中含七猫 WAF 会话 cookie（`acw_sc__v2=***（已截断）`），用于绕过阿里云 WAF。
  - `.gitignore` 全文**无** `qimao` / `cookies` / 该文件名规则，故从未被忽略。
- **为什么是问题**：这是能直接用于访问七猫站点、绕过风控的真实会话凭证，已随仓库历史持久化。任何拿到仓库（含历史）的人都能复用；且 cookie 文件后续还会继续被改动并可能再次提交。
- **严重度**：P0
- **建议清理步骤**
  1. 立即失效凭证：在七猫端退出登录 / 让其会话过期（cookie TTL 约 50 分钟，但历史副本仍有效）。
  2. 停止跟踪：`git rm --cached backend/scripts/.qimao_cookies.json`。
  3. 写 `.gitignore`：追加 `backend/scripts/.qimao_cookies.json`（或 `backend/scripts/.*_cookies.json`）。
  4. 清理历史（参考 `SECURITY.md`，确认无对外协作者后再做）：
     ```bash
     git filter-repo --path backend/scripts/.qimao_cookies.json --invalidate-blob
     git push --force-with-lease
     ```
  5. 重建 cookie：重新用浏览器解 WAF 即可（本就是临时凭证，无需保留历史值）。

### P1 — 鉴权边界：`get_current_user` 不校验身份，全部接口裸奔

- **证据**
  - `backend/app/deps.py:43` `get_current_user`：`user = db.get(User, SINGLE_USER_ID)`，`SINGLE_USER_ID = 1`（`backend/app/core/constants.py:6`）。**无任何 token / session / 密码校验**，永远返回 id=1。
  - `backend/app/routers/auth.py:13-18`：唯一 auth 路由是 `/api/auth/me`，只回显 user=1，**无登录/签发接口**。
  - 依赖 `get_current_user` 的路由（codegraph 调用方，+18 个未列出）：ai、ai_conversations、analysis、analysis_results、audio、auth、chapters、craft、general_drafts、graph、import_export、（另约 18 个）等，覆盖正文读写、LLM key 管理、导入导出、市场抓取。
- **为什么是问题**：当前本机单用户无碍；但只要把监听从 `127.0.0.1` 改到 `0.0.0.0`/公网，**任何匿名请求都被当作 user=1**，可读写他人数据、调用 LLM（产生费用）、触发带 shell 的市场抓取脚本。
- **严重度**：P1（向"企业级化/暴露"推进前的阻塞项）
- **建议**：推进多用户前，真正落地 JWT/OAuth 登录；`get_current_user` 须校验请求中的凭证并解析出真实 user_id；prod 校验应**禁止单用户模式启动**。

### P1 — 密钥/配置：prod 校验仅在 `APP_ENV=prod` 时触发，存在静默不安全部署

- **证据**
  - `backend/shared/config.py:149` `is_prod = (self.app_env == "prod")`；`backend/app/main.py:35` `_validate_prod_settings` 首行 `if not settings.is_prod: return`。
  - 该校验覆盖：`dev-secret-key` 子串、sqlite、`"*"` CORS（见 `main.py:40-45`）。
  - **缺口**：不校验 `DATABASE_URL` 是否含密码；不禁止 prod 下以单用户模式启动；不检查 `DEBUG`/reload 是否关闭；不要求 `Fernet` 独立强度（见下）。
- **为什么是问题**：若部署时漏设 `APP_ENV=prod`，整套强校验**完全不执行**，以 `dev-secret-key` + sqlite 静默运行——比显式报错更危险。
- **严重度**：P1
- **建议**：prod 校验改由显式开关/部署配置强制触发；并补充"prod 禁止单用户模式""DATABASE_URL 必须含密码"两项。

### P2 — 密钥管理：Fernet key 由 SECRET_KEY 派生，未独立生成

- **证据**：`backend/app/core/security.py:17` `_derive_fernet_key`：`sha256(SECRET_KEY + b":fernet")` → base64。LLM API key 用此 Fernet 加密存储（设计合理）。
- **为什么是问题（低）**：加密强度完全等价于 `SECRET_KEY`；而 `SECURITY.md` 部署清单建议"单独生成 Fernet key"，代码实际未采用，二者耦合。若 `SECRET_KEY` 偏弱，LLM key 加密可被破。
- **严重度**：P2
- **建议**：prod 校验同时要求 `SECRET_KEY` 长度/熵达标（不只匹配子串）；或按文档改为独立 Fernet key。

### P2 — LLM trust boundary：输出有校验，但回灌提示词存在间接风险

- **证据**
  - `analysis_engine/.../extractor.py:255` `_call_and_parse`：瞬态错误重试；`result` 为 str/数组时抛 `ExtractionError`；`_normalize_field_names` → `ChapterFact.model_validate(result)`（Pydantic 强校验）→ `apply_deterministic_fixes(fact)`（确定性后处理）。
  - `ChapterFact`（`chapter_fact.py:132`）为强类型 Pydantic 模型；`insert_chapter_fact`（`chapter_fact_store.py:12`）用 `pg_insert(...).values(**values)` 参数化入库。
- **为什么是问题（低）**：解析链路稳健，**未发现 LLM 输出直接拼 SQL/路径/模板**。但抽取出的事实会回灌到后续上下文摘要与提示词（context_summary_builder 等），若正文含投毒内容，可能影响后续生成（对单用户本地工具风险低）。
- **严重度**：P2（观察项，无需立即修复）
- **建议**：保持现有 Pydantic + 确定性后处理；多租户前对回灌内容做长度/字符白名单。

### P2 — 抓取脚本：远程内容 `eval` 与 shell 插值（命令注入面）

- **证据**
  - `backend/scripts/qimao_scrape.mjs:68` `extractNuxT`：`eval(m[1])` 直接执行远程 `__NUXT__` 字符串。
  - 同文件 `curlGet`（`:23-26`）用 `execSync(\`curl ... ${ck} "${url}"\`)` 把 URL/cookie 插值进 shell。
  - `fetch_via_browser.mjs` 从 argv 取 `--save-cookies <文件>` 与 URL，交给无头浏览器 `page.goto(url)`。
  - 后端 `backend/app/services/market_service.py:26` `_SCRIPT` 指向该脚本并由 `market.py` 路由 `run` 调用（命令行工具，非 Web 暴露）。
- **为什么是问题（低）**：脚本处理**不可信远程内容**并用 `eval`/shell；若上游七猫或中间人被篡改，可在持有 cookie 文件的 Node 进程内 RCE。目前仅本机 CLI 调用，暴露面有限。
- **严重度**：P2
- **建议**：`extractNuxT` 改 `JSON.parse`（必要时先裁剪）；`curlGet` 改用 `execFile`/数组参数避免 shell 插值；确认 `market_service` 调用走列表参数而非 shell。

### P2 — 输入校验：27 处 `await request.json()` 绕过 Pydantic（SECURITY.md 已记录）

- **证据**：`SECURITY.md`「已知未修复」明确记录"绕过 Pydantic 校验 27 处"，待重构为 schemas。
- **为什么是问题**：缺少统一字段长度/类型/枚举校验，存在超大 payload（DoS）、类型混淆风险。
- **严重度**：P2
- **建议**：纳入重构计划，统一经 Pydantic schema 入口。

### SQL / CORS / 前端 — 未发现高危

- **SQL**：抽样 `insert_chapter_fact` 为参数化 `pg_insert`；全仓 `text(`/`execute` 命中均非字符串拼接 SQL（`geo_skills` 的 `execute` 是 Skill 方法）。**未发现明显 raw SQL 注入**，但建议对 4.16 万行分析引擎做一次性全局复核。
- **CORS**：`cors_origins_list`（`shared/config.py:137`）按逗号拆分白名单，prod 拒绝 `"*"`（良好）。`allow_credentials` 走法未在索引中完全确认 → 见「存疑」。
- **前端**：`api_key` 等命中均为 UI 表单参数（如 `llmEndpoints.ts:88` 仅为请求体字段），**未发现硬编码密钥进 bundle**。

---

## 值得肯定

- `get_owned_*` 归属校验实现正确：`deps.py:61` `get_owned_story` 用 `story.user_id != user.id` 判归属，并以 404 而非 403 隐藏存在性——这是合格的鉴权代码，只是被"假身份"架空。
- LLM 输出解析链路稳健：重试 + Pydantic 校验 + 确定性后处理 + 强制覆盖 `novel_id/chapter_id`（`extractor.py:329`）。
- LLM API key 用 Fernet 加密存储，未明文落库。
- `.gitignore` 已收口 `.env*`、备份、日志等（仅漏了 cookie 文件）。
- `SECURITY.md` 诚实记录历史泄露与 `git filter-repo` 清理流程，安全意识到位。

## 存疑 / 需人工确认

1. **CORS `allow_credentials` 走法**：`main.py` 中 `CORSMiddleware` 的 `allow_credentials` 是否随 origin 白名单正确配置（避免"凭据 + 通配"组合），索引未完整展示，需人工核对。
2. **`market_service` 调用脚本的参数传递方式**：是 `asyncio.create_subprocess_exec`（列表、安全）还是 shell 拼接？决定 P2 命令注入是否可达 Web 层。
3. **`.env`（已 gitignore）当前值**：未读取；请人工确认 `backend/.env` 的 `SECRET_KEY` 非默认值、`DATABASE_URL` 含密码。
4. **前端 bundle 是否含敏感字符串**：本次仅做符号级排查，建议对构建产物跑一次 secret 扫描。
