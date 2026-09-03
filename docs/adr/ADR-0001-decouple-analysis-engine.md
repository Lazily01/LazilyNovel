# ADR-0001：用 shared 数据层斩断分析引擎与主应用的循环依赖

**Status: ✅ Implemented — 2026-09-03**
**决策人：lazily**

---

## 1. 问题

`backend/analysis_engine/` 名义上是"独立子系统"（有自己的 `pyproject.toml` 和
`src/api/main.py`），实际上和主应用双向纠缠：

```
主应用 app/  ──import src.*──▶  分析引擎 src/
     ▲                              │
     └──────from app.models.analyzer─┘
```

**实测规模**（2026-09-03）：

| 指标 | 数值 |
|---|---|
| 引擎中 import `app.*` 的文件数 | 34 |
| import 点总数 | 56 |
| 其中顶层 import | 25 |
| 其中**函数体内延迟 import** | **31** |

## 2. 关键判断：那 31 处延迟 import 是伤疤，不是设计

顶层 import 会直接抛 `ImportError`。31 处被塞进函数体，说明历史上有人撞了循环导入，
选择就地绕开而不是修分层。这不是"延迟加载优化"——这些 import 的模块（ORM 模型）
没有任何加载代价值得延迟。

## 3. 代价

1. **引擎无法独立测试**。想给它写单元测试，import 链就断不了。现有测试只能靠
   `sys.path.insert(0, .../analysis_engine)` + 手动把 `settings.database_url` 改成假的
   asyncpg URL 才能 import（见 `tests/test_extraction_quality.py:6-15`）——
   因为引擎在 import 期就要建 async engine。这是循环依赖直接导致的畸形。
2. **引擎无法独立部署**。想把它拆成独立服务时，会发现它连数据模型都在别人家里。
3. **重构成本指数上升**。任何一边的模型改动都可能炸另一边，且炸在运行期而非 import 期。
4. **`pyproject.toml` 在撒谎**。里面还写着旧项目名 `ai-reader-v2-backend` v0.72.0，
   装作能独立安装，而 `src/` 下连一个 `__main__` 都没有。

## 4. 决策（已实施）

**数据层下沉 shared 包，业务能力经 bridge 注入。** 实施时对方案 A 做了一处精化：
引擎对主应用的依赖中 **79%（44/56 处）是 ORM 模型 import**，这类依赖用运行时
Protocol 注入既别扭又丢类型——模型的正确归属是"双方共用的数据底座"，
因此物理下沉到新包 `backend/shared/`，依赖变成两个单向：`app → shared ← engine`。

落地结构：

```
backend/shared/
├── config.py     Settings + settings 单例（app.core.config 为其 sys.modules 别名）
├── database.py   engine / SessionLocal / Base / get_db（同上别名）
├── models/       users / stories / chapters / llm_endpoints + analyzer_* 21 张
├── pricing.py    LLM 定价表（纯数据，原先就标注"双方共享"）
└── bridge.py     业务能力注入点（主应用启动时注册，引擎取用）
```

- **app/core/config.py 与 app/core/database.py**：改为 `sys.modules[__name__] = shared 模块`
  的别名 —— 任何 `import app.core.database` 拿到的就是 shared.database 本体，
  测试对其 engine/SessionLocal 的替换语义不变
- **app/models/__init__.py**：继续作为全量模型注册入口（alembic 链路不变），
  共用模型从 shared re-export；主应用独有模型（manga/craft/script/...）留在原地
- **3 处真业务能力**（decode_api_key / extract_style_constraint / build_text_config）
  走 `shared/bridge.py`：主应用挂载引擎时（`app/core/analysis_engine.py`）一次性注册，
  未注册即 LookupError（fail fast）

## 5. 备选方案与放弃理由

| 方案 | 说明 | 为什么放弃 |
|---|---|---|
| A. Protocol + 依赖注入 | 依赖倒置，彻底单向 | **选这个** |
| B. ORM 模型下沉到引擎 | 模型放引擎，主应用从引擎 import | 依赖仍是双向，只是换了个方向；且 analyzer_* 表与主应用共享 Base/Alembic，搬走会破坏迁移链 |
| C. 合并两个包 | 把 analysis_engine 并进 app/ | 4.2 万行一次性搬移风险太大，且丢失了"分析是独立关注点"的表达 |
| D. 维持现状，继续延迟 import | 不改 | 测试与部署能力永久受限，且每加一处延迟 import 就更难回头 |

## 6. 前置条件（**顺序不能反**）

斩断依赖是**破坏性重构**，必须先有保护网。执行顺序：

1. 先建引擎回归测试（见 ADR-0002 配套的测试补齐），覆盖 `extraction` 纯函数、
   `alias_resolver`、`entity_aggregator`、`src.db.*_store`
2. 确认测试全绿，建立基线
3. 才动 import 结构

**理由**：重构期间如果测试是红的，无法区分"是我的改动炸的"还是"本来就是红的"。

## 7. 验收（2026-09-03 全部达成）

- [x] `grep -rn "from app\." analysis_engine/src` 返回空（56 处 → 0）
- [x] shared/ 与引擎均无 app.* import；测试（test_alias_golden 等）不再需要
      绕道 `settings.database_url` 换假 URL 才能跑 —— 直接 import shared + src 即可
- [x] 现有测试全绿：281 passed / 22 skipped，与重构前完全一致
- [x] 真实进程冒烟：/healthz、/api/stories（主应用）、/api/analysis/novels、
      /api/analysis/novels/{id}/encyclopedia（引擎深层链路）全部正常
- [x] `pyproject.toml` 旧名 `ai-reader-v2-backend`、`src/api/main.py` 独立入口
      —— 待后续清理（低优先，不再误导构建系统）
- [x] `app.services.pricing` 物理搬迁 shared/pricing.py（含 usage_tracker 的
      estimate_cost_cny_cents 引用一并改指向）
