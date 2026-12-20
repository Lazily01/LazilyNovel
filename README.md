# 懒人写作 · LazilyNovel

> 本地优先、自带模型密钥的中文长篇小说 AI 写作工作台——从章节规划、短细纲起草到举证式审稿与作品记忆，每一步都由作者拍板。

![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)

> **使用边界**：当前版本定位为**单用户本地工具**（无多用户登录鉴权），请仅在可信本机环境使用，勿直接将后端端口暴露至公网。数据库同一时间只允许启动一个后端实例。

---

## 核心特性

### 1. 写作工作台与可控写章流程
- **超能编辑器（Tiptap）**：选中正文即可浮出快捷气泡，一键扩写、缩写、润色或重写，流式结果就地预览；支持三套中文阅读皮肤（原稿暖白 / 羊皮纸 / 夜读黑），衬线字体 + 首行缩进 + 舒适行高。
- **单章 8 字段结构化设计卡**：在创作大纲弹窗内为每章维护定位、主视角、起止状态、核心作用、关键事件、本章避让项与结尾悬念；支持「AI 补全空字段」（不覆盖手写内容）与版本乐观锁防误覆盖。
- **写前短细纲 + 单次流式直出**：起草前先生成 3~6 条可增删改的精简要点，提供「先确认细纲 / 一键直出」双模式；精简写手规则，移除生硬的机械百分比与强制拆段限制，保留后续章节预告作防剧透边界。
- **举证式审稿与单段 Diff**：围绕连续性、人物状态、章纲避让、重复回演与逻辑因果做客观核查，强制附带原文引用并做逐字校验（自动过滤无依据提示）；点击即可定位滚动到原文，并生成单段最小 `before/after` 对比，支持「采纳 / 放弃 / 撤回」，绝不擅自覆盖你的正文。
- **分阶段思考与能力探测**：内置通用 OpenAI 兼容端点能力探测，识别默认思考、关思考、`budget_tokens` 与 `reasoning_effort` 支持情况；规划与审稿阶段下发受控思考预算，初稿直出与单段改写保持低延迟流式响应。
- **分阶段纯提示词技能（Prompt-Only Skills）**：支持导入纯文本 `SKILL.md` 写法规范并绑定至 `planning / drafting / review / refine` 阶段，拒绝脚本与工具执行字段，安全可控。

### 2. 作品记忆与世界观闭环
- **后台作品记忆**：自动整理角色、地点、势力、物品与未收伏笔，支持按章追溯人物状态与关键道具轨迹。
- **世界观工作台**：整合人物档案、关系图、世界百科、伏笔时间线、作品大纲、文风指纹与场景库，与写作页双向直达。
- **300 字试笔与文风模板**：支持先用不同声线试写开篇对比手感，再应用到后续章节。
- **作品备份与恢复**：一键导出 `.zip` 完整作品包（含正文、蓝图、设定、记忆与向量数据，不含 API Key 与运行态任务），可恢复为新作品并自动回滚损坏包。

### 3. 自选模型与本地部署
- 兼容任意 OpenAI 兼容接口（如 DeepSeek、通义千问、火山方舟、自建网关或本地 Ollama）。
- 后端使用 FastAPI + SQLAlchemy + Alembic + PostgreSQL/pgvector，前端使用 React 19 + TypeScript + Vite + Tailwind CSS 4。

---

## 页面导航

| 入口 | 说明 |
| --- | --- |
| 工作台 | 继续写作、作品列表与最近后台任务 |
| 写作 | 新建、导入、编辑章节，使用短细纲、单次直出与举证审稿 |
| 市场扫榜 | 题材趋势参考与建书选题整理 |
| 世界观 | 作品记忆、人物关系、伏笔时间线、大纲、文风与场景库 |
| 实验室 | 按作品直达已整合的创作档案工具 |

---

## 快速开始

### 环境要求
- **Python 3.12**
- **Node.js 22**（安装前端依赖建议使用 `npx --yes npm@11.21.1 ci`）
- **PostgreSQL 15 + pgvector**（可用 Docker 一键启动）

### 1. 克隆项目与配置环境变量

```bash
git clone https://github.com/Lazily01/LazilyNovel.git
cd LazilyNovel
cp .env.example backend/.env
```

生成加密密钥并填入 `backend/.env` 的 `SECRET_KEY`（用于 Fernet 加密存储本机配置的模型 API Key）：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

同时确认 `DATABASE_URL` 指向已启用 `pgvector` 的 PostgreSQL 数据库。

### 2. 启动后端

```bash
# 若本机没有 PostgreSQL + pgvector，可在仓库根目录启动容器
docker compose up -d postgres

cd backend
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

alembic upgrade head
python -m app.main
# 默认监听 http://127.0.0.1:8000（dev/test 模式下 /api/docs 可查看接口文档）
```

### 3. 启动前端

```bash
cd frontend
npx --yes npm@11.21.1 ci
npm run dev
# 默认访问 http://localhost:5173
```

### 4. 一键启动脚本
- **macOS**：`./start.command`
- **Windows**：先运行 `install.bat`，再运行 `start.bat`

### 5. 首次使用
打开页面后进入「模型设置」，添加一个文本模型端点（填 Base URL、Model 与 API Key，或本地 Ollama 地址），即可新建作品开始写作。

---

## 目录结构

```text
LazilyNovel/
├── backend/
│   ├── app/                  # FastAPI 主应用（routers / services / models / schemas）
│   │   └── services/         # 蓝图设计卡、v2 写章流水线、记忆与一致性、备份等服务
│   ├── analysis_engine/      # 作品分析子系统（挂载于 /api/analysis）
│   ├── alembic/              # 数据库迁移脚本
│   ├── scripts/              # 架构检查、黄金快照、数据库备份等工具
│   └── tests/                # 后端与集成测试
├── frontend/
│   └── src/
│       ├── components/       # 写作页、大纲弹窗、世界观与市场等页面组件
│       ├── analysis/         # 世界观工作台
│       ├── hooks/            # 业务逻辑 hooks
│       └── lib/api/          # 统一 HTTP / SSE 客户端封装
├── docker-compose.yml        # PostgreSQL + 后端 + 前端编排
├── ARCHITECTURE.md           # 架构说明
├── SECURITY.md               # 安全边界与部署检查
└── LICENSE                   # GNU AGPL-3.0
```

---

## 常用环境变量

完整配置项请见 [.env.example](.env.example)：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `APP_ENV` | `dev` | `dev` / `test` / `prod`（`prod` 启用强校验） |
| `SECRET_KEY` | dev 占位 | Fernet 密钥，用于加密存储 API Key |
| `DATABASE_URL` | PostgreSQL | `prod` 模式禁止 SQLite |
| `CORS_ORIGINS` | localhost | `prod` 模式禁止 `*` |
| `RATE_LIMIT_ENABLED` | `false` | 开启前须配置 `REDIS_URL` |

---

## 测试与质量门禁

```bash
# 后端测试
cd backend
DATABASE_URL=sqlite:///:memory: .venv/bin/python -m pytest tests -q

# 代码检查、架构边界与黄金样本校验
.venv/bin/ruff check app/ shared/
.venv/bin/ruff check analysis_engine/ --select F821
.venv/bin/python scripts/check_architecture.py
.venv/bin/python scripts/quality_golden.py --check

# 前端测试、类型检查与构建
cd ../frontend
npm test -- --run
npm run build
npm run lint
```

> 说明：PostgreSQL 集成与迁移测试需显式传入 `TEST_POSTGRES_URL`，目标必须是一次性专用库（测试会重建 schema）。

---

## 备份与恢复

- **作品级备份**：在书架导出 `.zip` 作品包，在写作页恢复为新作品（自动校验完整性，异常时整体回滚）。
- **数据库级备份**：可使用 `backend/scripts/backup_db.py`。

---

## 开源协议

Copyright (C) 2026 libohan-ha

本项目采用 **[GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE)** 协议开源。你可以自由使用、研究、修改和再分发本项目，但任何基于本项目的衍生作品在分发或**通过网络向用户提供服务（SaaS/托管部署）**时，均须以 AGPL-3.0 协议开放对应完整源代码，并保留原有版权与许可声明。

> 注：历史早期版本曾以其他协议记录；自切换之日起，后续版本及分发以当前 `LICENSE`（AGPL-3.0）为准。

---

## 安全提示

- 请勿将包含真实密钥的 `backend/.env`、数据库备份或本地日志提交到版本控制。
- 如发现安全问题，请通过仓库 Issue 报告；部署边界详情见 [SECURITY.md](SECURITY.md)。
