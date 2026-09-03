# ADR-0001：用 Protocol + 依赖注入斩断分析引擎与主应用的循环依赖

**Status: ✅ Accepted — 2026-09-03**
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

## 4. 决策

**抽一层契约，依赖倒置。**

- 引擎只依赖自己定义的 Protocol（`ChapterReader`、`FactStore`、`SettingsProvider` 等），
  不 import 任何 `app.*`
- 主应用在启动时（lifespan）把具体实现注入引擎
- 引擎侧 56 处 `from app.*` 全部消失，改为从注入的容器取依赖

这样依赖变成单向：`app → engine`，引擎对主应用零知识。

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

## 7. 验收标准

- [ ] `grep -rn "from app\." analysis_engine/src` 返回空
- [ ] 引擎可在不 import 任何 `app.*` 的前提下被 pytest 直接 import
- [ ] 现有测试全绿（无行为变更，纯结构重构）
- [ ] `analysis_engine/pyproject.toml` 要么更新为真实的内嵌子包描述，要么删除
- [ ] `src/api/main.py` 独立入口明确标注为"历史残迹"或删除
