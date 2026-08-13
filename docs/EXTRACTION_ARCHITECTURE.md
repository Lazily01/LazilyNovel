# LazilyNovel 提取架构：从现状到企业级

> 日期：2026-08-09
> 状态：方案设计

## 一、现状（已补的后处理）

当前构建流程：
```
灌入章节（Graphiti add_episode）
  -> 伏笔状态对账
  -> 同名实体合并
  -> 别名归并（LLM）
  -> 摘要合并概括（LLM）     ← 新补
  -> 边合并 + 类型修正（LLM） ← 新补
  -> 清缓存
  -> 完成
```

**已补的**：摘要合并、边合并、类型修正、自序过滤、裸节点过滤、attributes 解析。
**还没做的**：社区检测、质量门、增量更新优化、预分类。

## 二、Graphiti 自带但没开的企业能力

Graphiti 0.29.2 内部有但 LazilyNovel **默认没开**的：

| 能力 | 位置 | 现状 |
|---|---|---|
| 社区检测（Leiden 算法） | `community_operations.py: get_community_clusters` | 没调 |
| 社区层级摘要 | `community_operations.py: build_communities` | 没调 |
| 社区增量更新 | `community_operations.py: update_community` | add_episode 的 `update_communities=False` |
| 摘要对合成 | `summarize_nodes.py: summarize_pair` | 内部用，阈值 2000 字符才触发 |
| 实体语义去重 | `node_operations.py: resolve_extracted_nodes` | 内部用，但跨章效果有限 |

**一行改动就能开的**：`add_episode` 传 `update_communities=True`，Graphiti 会自动建社区 + 社区摘要。这是最大的免费升级。

## 三、行业方案对比

| 方案 | 类型 | 核心思路 | 适合 LazilyNovel 吗 |
|---|---|---|---|
| **Microsoft GraphRAG** | 开源 | 多阶段管线：抽取→实体消解→社区检测（Leiden）→层级摘要→全局/局部搜索 | 思路最佳，但全量重建，不适合增量 |
| **Zep Cloud**（MiroFish 用的） | 商业 | 黑盒：发文本进去，自动抽取+摘要+合并 | 省事但不可控、要付费 |
| **Graphiti**（当前用的） | 开源 | 时序知识图谱，有社区检测但默认关 | 基础在，缺后处理（已补） |
| **LightRAG** | 开源 | 轻量，双层检索（实体+关系），无社区 | 太简单，缺深度 |
| **LlamaIndex KG** | 开源 | 积木式，需自己拼管线 | 太底层，要大量开发 |

**结论**：不用换框架。Graphiti 的底子够，缺的后处理已补，再开社区检测就是准企业级。GraphRAG 的多阶段思路可以借鉴但不必照搬（它是全量重建，不支持增量）。

## 四、目标架构（企业级）

```
┌──────────────────────────────────────────────────────┐
│ 1. 预处理                                              │
│    ├─ 章节分类：正文 / 自序 / 后记（LLM 或规则）          │
│    ├─ 自序章节标记 skip，不灌入图谱                       │
│    └─ 正文分块（句子边界 + 4000 字符）                   │
├──────────────────────────────────────────────────────┤
│ 2. 抽取（Graphiti add_episode）                         │
│    ├─ 严格 schema：CharacterEntity 等 Pydantic 模型      │
│    ├─ 质量约束 prompt：「不要提取」清单 + 事件优先         │
│    ├─ update_communities=True ← 开社区检测              │
│    └─ skip_fact_appending=True ← 强制 LLM 概括摘要       │
├──────────────────────────────────────────────────────┤
│ 3. 实体消解                                            │
│    ├─ 同名合并（merge_duplicate_entities）              │
│    ├─ 别名归并（merge_alias_entities，LLM 语义）        │
│    └─ 裸节点过滤（filter_defined_entities）             │
├──────────────────────────────────────────────────────┤
│ 4. 边整理                                              │
│    ├─ 重复边合并（consolidate_edges，LLM 合成 fact）     │
│    ├─ 关系类型修正（按 target 类型自动重标）              │
│    └─ 自序噪声边删除                                    │
├──────────────────────────────────────────────────────┤
│ 5. 摘要合并                                            │
│    ├─ 角色摘要概括（consolidate_entity_summaries，LLM）  │
│    └─ 统一属性 schema（full_name/role_type/...）         │
├──────────────────────────────────────────────────────┤
│ 6. 社区检测（Graphiti build_communities）               │
│    ├─ Leiden 算法聚类                                   │
│    ├─ 社区层级摘要（社区级概括）                          │
│    └─ 支持全局检索（「这本书讲什么」级别的问答）           │
├──────────────────────────────────────────────────────┤
│ 7. 质量门                                              │
│    ├─ 实体数/关系数/类型分布统计                          │
│    ├─ 空摘要/裸节点检查                                  │
│    ├─ 重复率检查（同目标多边 > 3 报警）                   │
│    └─ 产物质量报告（写入 task result）                   │
└──────────────────────────────────────────────────────┘
```

## 五、优先实施顺序

| 步骤 | 优先级 | 工作量 | 已做？ |
|---|---|---|---|
| 预处理：自序跳过 | P0 | 0.5 天 | prompt 已改，代码过滤未加 |
| 抽取：update_communities=True | P0 | 1 行 | ❌ |
| 实体消解：同名+别名 | P0 | 已有 | ✅ |
| 裸节点过滤 | P0 | 已有 | ✅ |
| 边合并+类型修正 | P0 | 已有 | ✅ |
| 摘要合并概括 | P0 | 已有 | ✅ |
| 社区检测+层级摘要 | P1 | 开参数+测试 | ❌ |
| 质量门 | P1 | 0.5 天 | ❌ |
| skip_fact_appending | P2 | 需改 Graphiti 源码或 monkey-patch | ❌ |

## 六、和 MiroFish 的最终对比

| 维度 | MiroFish（Zep Cloud） | LazilyNovel（Graphiti） | 差距 |
|---|---|---|---|
| 抽取 | Zep 黑盒 | Graphiti + 质量约束 prompt | 持平（都靠 LLM） |
| schema 约束 | Pydantic + Zep API 强制 | Pydantic 模型（LLM 不完全遵守） | 需后处理修正 |
| summary 合并 | Zep 自动做 | consolidate_entity_summaries（已补） | ✅ 已补齐 |
| 边去重 | Zep 自动做 | consolidate_edges（已补） | ✅ 已补齐 |
| 裸节点过滤 | filter_defined_entities | 已抄 | ✅ |
| 社区检测 | Zep 有 | Graphiti 有但没开 | ❌ 开了就齐 |
| 别名归并 | 没有 | 有（LLM 语义） | LazilyNovel 更好 |
| 自序过滤 | 没有 | prompt 已改 | LazilyNovel 更好 |
| 成本 | 付费 | 自托管 | LazilyNovel 更省 |

**结论**：开了社区检测后，LazilyNovel 的提取管线在功能上超过 MiroFish（多了别名归并 + 自序过滤），不需要换框架。
