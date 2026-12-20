# 安全清单 — 懒人写作

> 本文档记录已知的安全风险与处置进度。新增条目按时间倒序追加。

---

## 🔒 历史默认值清理说明

公开版本已采用全新干净的提交历史发布；早期私有开发阶段已移除的组件默认密码及旧文档中的占位值均已从公开历史中清除。`APP_ENV=prod` 启动校验仍会拒绝包含 `dev-secret-key` 的占位密钥。

---

## 🟡 已修复的薄弱配置（2026-06-19）

| 项 | 之前 | 现在 |
|---|---|---|
| Neo4j 密码 | 写死 `<已清除>` | 组件已移除（2026-08 删除 Neo4j/Graphiti 栈，无此配置） |
| 环境变量样例 | 无 | `.env.example` 列出全部字段 |
| `start.command` 健康检查 | 写死密码 | 已随 Neo4j 栈移除（不再拉起容器） |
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
# 编辑 backend/.env，至少替换：SECRET_KEY、DATABASE_URL

# 2. 生成 Fernet 密钥
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# 3. 启动校验会拒绝以下情况
APP_ENV=prod python -m app.main
#   - SECRET_KEY 含 "dev-secret-key"
#   - DATABASE_URL 以 "sqlite" 开头
#   - CORS_ORIGINS 含 "*"
```
