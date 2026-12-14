# 懒人写作

> 中文长篇小说的 AI 记忆与一致性助手。

**当前状态**：单用户本地版；没有真正的登录鉴权，只能在可信本机使用，不能直接暴露到公网。核心是章节写作与作品记忆。仓库正在做开源前整理，尚未达到[公开发布门槛](docs/OPEN_SOURCE_READINESS.md)。

---

## 这是什么

懒人写作 帮助长篇作者持续记住角色、关系、时间线、设定和未回收伏笔，把回读旧章节的时间还给下一章：

- **超能编辑器**：基于 Tiptap 深度集成，选中文字浮气泡可一键扩写 / 缩写 / 润色 / 重写，AI 流式生成结果直接内联在选区位置（Notion AI / Cursor 同款交互）。
- **三皮肤写作环境**：原稿暖白（暖木褐点缀）/ 羊皮纸 / 夜读黑，正文走衬线（Source Han Serif）+ 首行缩进 2em + 1.85 行高。中文长文阅读舒适。
- **作品记忆**：在后台整理角色 / 地点 / 势力 / 物品 / 伏笔，默认界面只呈现作者需要的结果。
- **世界观与创作闭环**：人物档案、关系图、世界百科、剧情伏笔时间线与作品大纲、文风指纹、场景库整合于统一世界观栏目，与写作页「回到稿纸」双向直达。
- **实验室**：展示已转正并入世界观的创作档案入口，按书直达大纲 / 文风指纹 / 场景库。漫画工坊、有声书、小说改短剧入口已移除；短剧仍可作为作品类型创作。

当前代码边界见 [架构与逻辑审阅](docs/reviews/13-current-architecture-audit-2026-09-26.md)；[2026-08 产品策略](docs/PRODUCT_STRATEGY.md)保留为历史决策记录，部分导航和实验室描述已过时。

---

## 目录结构

```
LazilyNovel/
├── backend/                    FastAPI 应用
│   ├── app/
│   │   ├── main.py             FastAPI 入口（含 prod 启动校验）
│   │   ├── core/               config / logging / ratelimit / storage
│   │   ├── models/             SQLAlchemy 模型
│   │   ├── schemas/            Pydantic 请求/响应 schema
│   │   ├── routers/            HTTP / SSE 接口
│   │   ├── services/           作品记忆 / 蓝图 / AI 对话等业务服务
│   │   ├── deps.py             依赖注入（鉴权 / ownership 校验）
│   │   ├── exceptions.py       AppError 统一异常体系
│   │   └── utils/              工具函数（base64 / utc_now / ...）
│   ├── analysis_engine/        作品分析子系统（同进程挂载于 /api/analysis）
│   │   └── src/                事实抽取 / 聚合 / 数据存取 / API
│   ├── alembic/                数据库迁移
│   ├── scripts/                运维脚本
│   ├── var/backups/            数据库备份（不入 git）
│   ├── logs/                   后端日志（不入 git）
│   ├── requirements.txt
│   └── main.py                 向后兼容入口
├── frontend/                   React 19 + Vite + Tailwind 4
│   ├── src/
│   │   ├── App.tsx             应用外壳（Sidebar + 页面容器）
│   │   ├── hooks/              业务 hooks；路由在 useStoryNavigation.ts
│   │   ├── lib/api/            API 封装（client.ts 统一 request / SSE）
│   │   ├── analysis/           世界观工作台
│   │   ├── components/         主 UI 组件（页面都在 components/ 下）
│   │   ├── useSkin.ts          皮肤切换
│   │   └── index.css           Tailwind 入口 + 皮肤变量 + utility
│   └── logs/
├── docker-compose.yml          全栈容器化编排（postgres / backend / frontend）
├── start.command               一键启动（macOS / Linux）
├── install.bat / start.bat     Windows 一键启动
├── .env.example                环境变量样例
├── README.md                   本文档
├── ARCHITECTURE.md             架构详解
├── SECURITY.md                 安全清单
└── docs/                       产品策略 / 决策记录 / 施工报告
```

---

## 快速开始

### 0. 前置依赖

- **Python 3.12**、**Node 22**、**npm 11.21.1**（npm 10 的依赖解析存在 `edgesOut` 错误；安装命令使用临时 npm 11，不修改系统 npm）
- **PostgreSQL 15 + pgvector**（完整作品分析功能需要；可用 Docker 启动）

### 1. 拉代码 & 配置环境变量

```bash
git clone <repo>
cd LazilyNovel
cp .env.example backend/.env

# 至少要改：
#   SECRET_KEY  ← Fernet 密钥，生成方式见下文
#   DATABASE_URL  ← 指向 PostgreSQL + pgvector；SQLite 只用于部分测试，不支持完整作品分析
```

生成 `SECRET_KEY`：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 2. 启动后端

```bash
# 若本机没有 PostgreSQL + pgvector，在仓库根目录启动容器
docker compose up -d postgres

cd backend
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 数据库迁移
alembic upgrade head

# 起服务
python -m app.main
# 默认监听 http://127.0.0.1:8000
# /api/docs 是 Swagger UI（仅 dev/test 暴露）
```

### 3. 启动前端

```bash
cd frontend
npx --yes npm@11.21.1 ci
npm run dev
# 默认 http://localhost:5173
```

### 4. 一键启动（macOS）

如果上面太繁琐，根目录有 `start.command`：会清理旧端口、起后端、起前端，并自动打开浏览器。

```bash
./start.command
```

---

## 环境变量速查

完整字段见 [.env.example](.env.example)。最常用的几个：

| 变量 | 默认 | 说明 |
|---|---|---|
| `APP_ENV` | `dev` | `dev` / `test` / `prod`。`prod` 会触发硬性校验（见下） |
| `SECRET_KEY` | （dev 占位） | Fernet 密钥，加密存储用户的 LLM API Key |
| `DATABASE_URL` | Postgres | `prod` 拒绝 SQLite |
| `CORS_ORIGINS` | localhost | `prod` 拒绝 `*` |
| `RATE_LIMIT_ENABLED` | `false` | 启用前必须配 `REDIS_URL` |

### prod 启动校验

设置 `APP_ENV=prod` 后，下列任一情况会让进程**直接 raise 退出**：

1. `SECRET_KEY` 仍含 `dev-secret-key`
2. `DATABASE_URL` 以 `sqlite` 开头
3. `CORS_ORIGINS` 含 `*`

---

## 数据库迁移

```bash
cd backend

# 看当前版本
alembic current

# 升到最新
alembic upgrade head

# 创建新迁移（基于模型变更）
alembic revision --autogenerate -m "describe your change"

# 回滚一步
alembic downgrade -1
```

迁移文件在 `backend/alembic/versions/`。

---

## 主导航（产品视角）

```
工作台    继续写 / 作品列表 / 最近任务
写作      新建、导入与编辑作品
市场扫榜  榜单分析与建书候选
世界观    作品记忆、人物、伏笔时间线、大纲/文风/场景库
实验室    已转正并入世界观的能力按书直达入口
```

---

## 测试

```bash
cd backend
DATABASE_URL=sqlite:///:memory: .venv/bin/python -m pytest tests -q
# PostgreSQL 集成/迁移测试需设置 TEST_POSTGRES_URL，目标必须是一次性专用库：
# 测试会执行 DROP SCHEMA public CASCADE，绝不能指向正在使用的数据库。

cd frontend
npm run build        # tsc 类型检查 + vite 构建
npm run lint         # eslint
npm test             # 组件/单元测试
npm run check:security  # 公开漏洞库检查与已修复依赖的行为回归
node --test scripts/smoke-test.node-check.mjs  # 只读冒烟脚本的契约测试
# 前后端在本机启动后：node scripts/smoke-test.mjs（只发 GET，不修改作品）
```

测试包含服务层、HTTP/SSE 契约、前端组件与 PostgreSQL 集成用例；它们不能替代真实模型流式生成和隔离作品上的浏览器端到端验证。

## 作品备份与恢复

书架的「备份包 (.zip)」导出版本 3 作品包。写作页的「恢复备份」将其恢复为一部新作品，保留已有作品。
备份包含正文、分卷、元数据、大纲/蓝图、设定与创作材料、文风模板、对话、历史稿，以及作品记忆、作者纠正、历史记忆和向量记录。
API 密钥、用量账单、运行中的任务和可重建的图谱布局缓存不属于作品包；未完成任务不会被重放。版本 1/2 的备份仍可导入，但只能恢复当时包含的数据。
损坏或引用不完整的备份会整体回滚，新写入的资源文件也会清理。数据库级备份仍可使用 `backend/scripts/backup_db.py`。

`check:security` 会保留 npm 原始告警数量。当前锁定的 Tiptap 2.27.3 已包含 `mergeAttributes` 原型修复，但 GHSA-cp6q-959q-f8rh 的宽版本范围仍命中该分支；检查器只在确切版本及行为回归均通过时接受这一条回补，其他公告均失败。详见 `frontend/scripts/check-dependency-security.mjs`。

---

## 进阶文档

- 架构详解 → [ARCHITECTURE.md](ARCHITECTURE.md)
- 安全清单与历史泄露 → [SECURITY.md](SECURITY.md)
- 前端 README（Vite 模板） → [frontend/README.md](frontend/README.md)

---

## 当前产品阶段

- ✅ 五个主入口：工作台 / 写作 / 市场扫榜 / 世界观 / 实验室
- ✅ 长篇 TXT 导入与备份恢复分离
- ✅ 作品记忆、一致性、伏笔、时间线和角色设定主链路
- 🚧 导入后十分钟内呈现第一条可验证的作品洞察
- 🚧 10 位活跃长篇作者封闭测试与质量评测

---

## License

[MIT](LICENSE)。该许可允许他人商用与分发；公开前请先确认这符合你的开源边界，并完成 [SECURITY.md](SECURITY.md) 中的历史敏感值处置。
