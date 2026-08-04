# LazilyNovel

> 中文长篇小说的 AI 记忆与一致性助手。

**当前状态**：单用户本地版（鉴权暂未启用，仅限本机使用）。核心是长篇写作与作品记忆，其他创作能力收纳在实验室。

---

## 这是什么

LazilyNovel 帮助长篇作者持续记住角色、关系、时间线、设定和未回收伏笔，把回读旧章节的时间还给下一章：

- **超能编辑器**：基于 Tiptap 深度集成，选中文字浮气泡可一键扩写 / 缩写 / 润色 / 重写，AI 流式生成结果直接内联在选区位置（Notion AI / Cursor 同款交互）。
- **三皮肤写作环境**：默认（白底翠绿点缀）/ 羊皮纸 / 夜读黑，正文走衬线（Source Han Serif）+ 首行缩进 2em + 1.85 行高。中文长文阅读舒适。
- **作品记忆**：在后台整理角色 / 地点 / 势力 / 物品 / 伏笔，默认界面只呈现作者需要的结果。
- **章节级分析**：大纲偏离度 / 伏笔追踪 / 时间线 / 情节脑图。
- **实验室**：通用写作、独立创作工具和漫画工坊继续可用，但不与核心长篇工作流竞争。

完整产品边界、指标和 12 周方向见 [docs/PRODUCT_STRATEGY.md](docs/PRODUCT_STRATEGY.md)。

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
│   │   ├── routers/            22+ 个路由（按业务划分）
│   │   ├── services/           27 个业务服务（Graphiti / 拆书 / 推演 / 漫画 ...）
│   │   ├── deps.py             依赖注入（鉴权 / ownership 校验）
│   │   ├── exceptions.py       AppError 统一异常体系
│   │   └── utils/              工具函数（base64 / utc_now / ...）
│   ├── alembic/                数据库迁移
│   ├── scripts/                运维脚本
│   ├── var/backups/            数据库备份（不入 git）
│   ├── logs/                   后端日志（不入 git）
│   ├── requirements.txt
│   └── main.py                 向后兼容入口
├── frontend/                   React 19 + Vite + Tailwind 4
│   ├── src/
│   │   ├── App.tsx             路由 + 顶层 Tab 切换
│   │   ├── api.ts / lib/api/   后端 API 封装
│   │   ├── genStore.ts         AI 生成全局 store（zustand）
│   │   ├── components/         组件（页面都在 components/ 下）
│   │   ├── hooks/              自定义 hooks
│   │   ├── useSkin.ts          皮肤切换
│   │   └── index.css           Tailwind 入口 + 皮肤变量 + utility
│   └── logs/
├── docker-compose.yml          全栈容器化编排（postgres / neo4j / backend / frontend）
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

- **Python 3.11+**（已知兼容 3.12）
- **Node 18+**（前端 Vite 8 + React 19）
- **Docker**（运行 Neo4j 知识图谱；不装也能跑，但图谱功能不可用）
- **Ollama**（默认的 Embedding 提供方，模型 `bge-m3`；不想装可改 `EMBEDDING_PROVIDER=local` 用 sentence-transformers，首次会下载 2GB）

### 1. 拉代码 & 配置环境变量

```bash
git clone <repo>
cd LazilyNovel
cp .env.example backend/.env

# 至少要改：
#   SECRET_KEY  ← Fernet 密钥，生成方式见下文
#   NEO4J_PASSWORD  ← 不再用默认值
#   DATABASE_URL  ← 默认 Postgres，本机离线开发可改 sqlite:///./lazilynovel.db
```

生成 `SECRET_KEY`：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 2. 启动 Neo4j

```bash
docker compose up -d neo4j
# 浏览器 UI: http://localhost:7474
```

### 3. 启动后端

```bash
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

### 4. 启动前端

```bash
cd frontend
npm install
npm run dev
# 默认 http://localhost:5173
```

### 5. 一键启动（macOS）

如果上面太繁琐，根目录有 `start.command`：会清理旧端口、起 Neo4j、起后端、起前端，并自动打开浏览器。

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
| `NEO4J_PASSWORD` | `lazilynovel2024` | `prod` 拒绝默认值 |
| `RATE_LIMIT_ENABLED` | `false` | 启用前必须配 `REDIS_URL` |
| `EMBEDDING_PROVIDER` | `ollama` | `ollama` / `local` / `api` |

### prod 启动校验

设置 `APP_ENV=prod` 后，下列任一情况会让进程**直接 raise 退出**：

1. `SECRET_KEY` 仍含 `dev-secret-key`
2. `DATABASE_URL` 以 `sqlite` 开头
3. `CORS_ORIGINS` 含 `*`
4. `NEO4J_PASSWORD` 仍是 `lazilynovel2024`（在 `GRAPHITI_ENABLED=true` 时检查）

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
📚 作品              书架 / 作品记忆状态 / 写作进度 / 导入
✍️ 长篇写作          新建 / 导入 / 继续长篇作品
🧪 实验室            通用写作 / 创作工具 / 漫画工坊
```

---

## 测试

```bash
cd backend
pytest               # 单元测试（纯函数/服务层）
pytest -k auth       # 只跑鉴权相关

cd frontend
npm run build        # tsc 类型检查 + vite 构建
npm run lint         # eslint
npx vitest run       # 组件/单元测试
```

测试覆盖：鉴权依赖 / Fernet 加解密 / 限流滑动窗口 / 拆书核心正则 / AppError 体系（后端），组件渲染 / hooks 行为（前端）。

> 注意：目前后端测试为单元测试，尚未覆盖 HTTP 端点 / SSE / LLM 调用 / 图谱灌入等集成路径。

---

## 进阶文档

- 架构详解 → [ARCHITECTURE.md](ARCHITECTURE.md)
- 安全清单与历史泄露 → [SECURITY.md](SECURITY.md)
- 前端 README（Vite 模板） → [frontend/README.md](frontend/README.md)

---

## 当前产品阶段

- ✅ 三层主导航：作品 / 长篇写作 / 实验室
- ✅ 长篇 TXT 导入与备份恢复分离
- ✅ 作品记忆、一致性、伏笔、时间线和角色设定主链路
- 🚧 导入后十分钟内呈现第一条可验证的作品洞察
- 🚧 10 位活跃长篇作者封闭测试与质量评测

---

## License

[MIT](LICENSE)
