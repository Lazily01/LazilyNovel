# 鉴权决策 — Authentication Decision

> 这份文档不代表"答案"，而是把现状摆清楚，让产品决策有依据。
> 写在代码而不是聊天里，是因为这个决定**会影响 22 个 router 的所有端点**。
>
> **Status: ✅ Decided — 选 C（暂不决定）·  2026-06-19**
> **决策人：lazily**
>
> **决策摘要**：先把产品打磨到能见人，再回头看是单用户工具还是多用户 SaaS。
> 在此之前 README 加单用户提示、保持依赖（不删 jose/passlib），代码不动。
>
> Status: **🟠 Open** — 等产品方向（单用户工具 vs SaaS）确定。

---

## 1. 一句话现状

> 项目代码自我介绍是"按用户隔离的多用户系统"，**实际上是单用户工具**。

- `backend/app/deps.py:25` 写死 `_SINGLE_USER_ID = 1`
- `get_current_user()` 直接 `db.get(User, 1)`，**没有任何 token / session / cookie 校验**
- `auth` 路由只剩 `/me`（返回 id=1 的用户信息），登录/注册端点已删
- 所有路由用 `Depends(get_current_user)`，但**实质是 noop**：任何能打到 `:8000` 的请求都被当作 admin

---

## 2. 但是依赖装得很完整 ⚠️

`requirements.txt` 里有：

```
passlib[bcrypt]==1.7.4         # 密码哈希
bcrypt==4.0.1
python-jose[cryptography]==3.3.0  # JWT
cryptography==43.0.1            # Fernet（API key 加密）
```

并且 `backend/app/core/security.py` 实现了 **Fernet 对称加密**，目前用于加密存储用户的 LLM API Key（`LlmEndpoint.api_key` 列）。

**意思**：作者**做过多用户路径的准备**，但现在没启用。代码里弥漫着"半多用户"的气息：
- ownership 依赖（`get_owned_story` / `get_owned_chapter`）按 `user_id` 过滤了，**未来切多用户天然安全**
- `LlmEndpoint` 表有 `user_id` 外键
- `Usage` 表用来跟踪每用户的配额

---

## 3. 三个产品方向，对应三种处置

### 方向 A：明确做单用户离线工具（最省事）

**典型用例**：你和身边几个朋友自己用，**不开公网**。
**该做的**：
- 写在 README hero 区："**当前是单用户离线版**"
- 删掉 `passlib / python-jose / bcrypt` 依赖（保留 `cryptography` 给 Fernet 用）
- 删掉 `User.password_hash / role / status` 字段（迁移）→ User 简化到只有 `id / username / nickname / avatar`
- `auth/me` 改成 `/api/profile`（不再叫 auth）
- `User` 表 seed id=1 用户进 `alembic/versions/` 的 data migration

**优点**：心智负担最小；产品定位清晰
**缺点**：以后真要多用户，工作量很大

---

### 方向 B：恢复多用户鉴权（标准 JWT）

**典型用例**：要做 SaaS、要发布到公网、要给陌生人用。
**该做的**：

1. **重新启用 auth 路由**：恢复 `/api/auth/register` `/api/auth/login` `/api/auth/logout` `/api/auth/refresh`
2. **改 `get_current_user`**：从 noop 改成
   ```python
   async def get_current_user(
       request: Request,
       db: Session = Depends(get_db),
   ) -> User:
       token = extract_bearer_token(request) or get_cookie(request, "access_token")
       if not token:
           raise Unauthorized("Missing token")
       try:
           payload = jwt.decode(token, settings.secret_key.get_secret_value(), algorithms=["HS256"])
           user_id = payload["sub"]
       except (JWTError, KeyError) as exc:
           raise Unauthorized("Invalid token") from exc
       user = db.get(User, int(user_id))
       if not user or user.status != UserStatus.active:
           raise Unauthorized("User not found or disabled")
       return user
   ```
3. **删除 `_SINGLE_USER_ID` 常量**，删 `get_optional_user`（或改成 query-only 端点用）
4. **前端**：登录页 + token 持久化（localStorage 或 httpOnly cookie）+ axios interceptor 401 自动跳登录
5. **CORS / cookie SameSite**：跨域时注意
6. **限流键**：从 `ip:` 改 `user_id:` —— `ratelimit.py:_client_key` 已留好接口
7. **测试**：替换 `tests/test_auth_deps.py` 为 JWT 解析 / 过期 / 篡改测试

**优点**：业界标准、未来扩展空间大
**缺点**：要写~300 行代码，前后端各半

---

### 方向 C：暂时不动（默认）

**典型用例**：你还没决定方向，先把核心写作功能打磨到能见人。
**该做的**：
- 保持现状，**仅在 README 加一行**："**当前是单用户离线版，不要部署到公网**"
- `start.command` 启动时只听 `127.0.0.1`（已经是了）
- 不删 jose/passlib 依赖（避免来回切换）

**优点**：零成本，专注产品
**缺点**：长期不决会让"假鉴权"误导新工程师；也限制了商业化路径

---

## 4. 与之相关的"信任债"清单

不管选哪个方向，下面几件事**必须做**：

| 项 | 已做？ | 何时必须做 |
|---|---|---|
| 把 `lazilynovel2024` Neo4j 默认密码从 git 历史里清掉 | ❌ | 仓库公开/移交前 |
| 把 `dev-secret-key-change-me` 默认 SECRET_KEY 从 git 历史里清掉 | ❌ | 仓库公开/移交前 |
| `prod` 启动校验拒绝默认值 | ✅ | 已完成（`main.py:_validate_prod_settings`） |
| `.env.example` 列出所有字段 | ✅ | 已完成 |
| 留单用户文档说明 | ✅ | 本文档 |

清 git 历史的标准命令见 [SECURITY.md](../SECURITY.md)。

---

## 5. 我的建议（如果你想要一个）

**方向 C → 等产品方向落地 → 方向 B 是最大概率正确路径。**

理由：
- 你现在最该做的是把"小说写作 + 漫画工坊 + AI 工具页"这套体验打磨到能见人
- 鉴权是"加进去就回不去了"的功能（一旦有真实用户的密码，就没法随便重构）
- 等用户验证完产品，**再用 B 方向把鉴权做完整**——那时候你已经知道你的用户长什么样
- 期间用方向 C 的 README 提示挡住误用即可

**坚决不推荐方向 A**：删依赖那一刻起，未来回头做多用户的成本比"留着不用"高 10 倍。

---

## 6. 决定后该改什么（checklist）

### 选 A：单用户离线工具

- [ ] `README.md` hero 改产品定位
- [ ] `requirements.txt` 删 passlib / python-jose / bcrypt
- [ ] alembic 写一个迁移：drop `User.password_hash / role / status` 字段
- [ ] alembic 写一个 data migration：seed id=1 用户
- [ ] `auth.py` 路由路径改 `/api/profile`
- [ ] `tests/test_auth_deps.py` 简化（不再测"id=1 不存在抛 Unauthorized"，因为 seed 后必然存在）
- [ ] `SECURITY.md` 标记"鉴权"项为 ✅ 已决策（单用户）

### 选 B：恢复多用户

- [ ] `auth.py` 加 `register / login / logout / refresh / change_password` 5 个端点
- [ ] `schemas/auth.py` 新建：LoginIn / RegisterIn / TokenOut
- [ ] `services/auth_service.py` 新建：哈希密码 / 签 JWT / 验 JWT
- [ ] `deps.py` 改 `get_current_user`：从 token 解析（前面给了示例代码）
- [ ] 移除 `_SINGLE_USER_ID` 常量
- [ ] `core/ratelimit.py:_client_key` 改用 `user_id`
- [ ] 前端：登录页 + token store + 401 interceptor
- [ ] alembic：data migration 把已有数据归到默认 admin 账户（避免迁移期数据没主）
- [ ] `tests/test_auth_deps.py` 替换为 JWT 测试套件
- [ ] `tests/test_auth_flow.py` 新建：register → login → /me → 受保护端点 完整 e2e

### 选 C：暂不决定（默认）

- [ ] `README.md` 加一行"当前是单用户离线版"
- [ ] 在 `_SINGLE_USER_ID` 上方加注释：`# 单用户硬编码，未来恢复多用户时改这里`
- [ ] 本文档保留为 Open，不做更多动作

---

**最后**：本文档更新方式 — 一旦决定，把"Status"从 🟠 Open 改成 ✅ Decided，并在文末加一行决策日期与决策人。
