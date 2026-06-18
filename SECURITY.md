# 安全清单 — LazilyNovel

> 本文档记录已知的安全风险与处置进度。新增条目按时间倒序追加。

---

## 🔴 已知历史泄露（git history）

下列敏感值在过去版本被直接写入仓库，**已通过迁移到环境变量来阻断未来泄露**，但旧 commit 历史里仍可见。**任何时候要把仓库公开/移交，都必须先用 `git filter-repo` 重写历史**：

| 泄露物 | 位置 | 替代方案 |
|---|---|---|
| `lazilynovel2024`（Neo4j 默认密码） | `docker-compose.yml`, `start.command`, `config.py:91` 注释 | 改为 `${NEO4J_PASSWORD}`，从 `.env` 读取 |
| `dev-secret-key-change-me-in-production-please`（Fernet 默认密钥） | `config.py:50` | prod 启动校验拒绝该值；本机开发仍可用，但任何"被人访问得到"的部署都必须替换 |

清历史的标准做法（**确认仓库无对外协作者后再做**）：

```bash
pip install git-filter-repo
git filter-repo --replace-text <(printf '%s\n' \
  'lazilynovel2024==>***REMOVED***' \
  'dev-secret-key-change-me-in-production-please==>***REMOVED***')
git push --force-with-lease
```

---

## 🟡 已修复的薄弱配置（2026-06-19）

| 项 | 之前 | 现在 |
|---|---|---|
| Neo4j 密码 | 写死 `lazilynovel2024` | `docker-compose.yml` 用 `${NEO4J_PASSWORD:-lazilynovel2024}`；prod 启动校验该字段不能等于默认值 |
| 环境变量样例 | 无 | `.env.example` 列出全部字段 |
| `start.command` 健康检查 | 写死密码 | 读 `${NEO4J_PASSWORD}` |
| `start.command` Python 路径 | 硬编码 `~/.pyenv/versions/3.12.7` | 提示用户用 `python3 -m venv .venv` |
| 散落的 `.bak/.backup/.log/.DS_Store` | 散落根目录、可能进 git | `.gitignore` 全面收口；备份移入 `backend/var/backups/` |

---

## 🟠 已知未修复（产品规划期决定）

| 项 | 状态 | 计划 |
|---|---|---|
| 实质鉴权缺失（`_SINGLE_USER_ID = 1` 硬编码） | 待产品决策 | 在 README/产品文案明确"当前是单用户离线工具"，或重启 JWT 路径 |
| 限流仅基于 IP + 进程内存 | 待 Redis 接入 | `RATE_LIMIT_ENABLED=false` 默认关，开启需配 `REDIS_URL` |
| `await request.json()` 绕过 Pydantic 校验 27 处 | 待重构 | 后续 PR 改成 schemas/，统一字段长度/类型/枚举校验 |

---

## 部署前检查（cheatsheet）

```bash
# 1. 复制并修改 env
cp .env.example backend/.env
# 编辑 backend/.env，至少替换：SECRET_KEY、NEO4J_PASSWORD、DATABASE_URL

# 2. 生成 Fernet 密钥
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# 3. 启动校验会拒绝以下情况
APP_ENV=prod python -m app.main
#   - SECRET_KEY 含 "dev-secret-key"
#   - DATABASE_URL 以 "sqlite" 开头
#   - CORS_ORIGINS 含 "*"
#   - NEO4J_PASSWORD 等于默认值（如启用 Graphiti）
```
