# 24 个文风包审计（2026-11-08）

## 结论

**24 个文风包不是 24 种已经成立的声音，而是 24 个题材/套路包。**

- `backend/app/data/writing_packs/styles/`：24 个文风包。
- `backend/app/services/prompt_presets.py`：另有 24 条官方风格预设，23 个名称与 writing_packs 重叠，但条目文本、字段和加载路径不同，存在双源漂移。
- `docs/STYLE_PRESETS.md` 头部仍写 18 条（文档滞后于代码的 24 条）。
- 24 个包里只有 6 个带至少一个可机械验收参数；18 个只有文字指令/forbid。
- 真实样章/盲评验证过的只有 `tomato-fast`、`urban-war-god`、`romance-sweet` 三组；其余 21 个没有同题样章盲评。

## 24 个包的逐项审计

| id | 名称 | 指令数 | 可机械验收参数 | 验证状态 | 判断 |
|---|---|---:|---|---|---|
| action-not-psych | 动作代心理（通用正文） | 10 | dialogue_ratio, sentence_max_chars | 仅静态 | 有方法特色，未盲评 |
| dual-hero-tension | 双男主·克制张力 | 6 | 无 | 仅静态 | 标签型，缺句段参数 |
| fanfic-canon | 同人·原著向 | 6 | 无 | 仅静态 | 题材约束型 |
| fantasy-romance | 女频幻情·仙侠言情 | 6 | 无 | 仅静态 | 题材型，未验证 |
| female-growth | 女频成长·关系拉扯 | 6 | 无 | 仅静态 | 题材型，未验证 |
| game-esports | 游戏·竞技 | 6 | 无 | 仅静态 | 题材型，未验证 |
| guyan-elegant | 女频古言·典雅 | 6 | 无 | 仅静态 | 语言特色明确，但缺样章 |
| history-scheme | 历史·权谋穿越 | 6 | 无 | 仅静态 | 题材型，未验证 |
| infinity-rules | 无限流·规则怪谈 | 6 | 无 | 仅静态 | 题材型，未验证 |
| light-novel-heal | 轻小说·日常治愈 | 6 | 无 | 仅静态 | 题材型，未验证 |
| literary-restraint | 文学·留白克制 | 5 | ending_type | 仅静态 | 声音特色强，但缺样章 |
| period-family | 年代·家长里短 | 6 | 无 | 仅静态 | 题材型，未验证 |
| romance-sweet | 现言·甜宠 | 6 | 无 | 已盲评 | 7.6，语气词/段落仍需修 |
| scifi-apocalypse | 科幻·末世星际 | 6 | 无 | 仅静态 | 题材型，未验证 |
| script-strong | 短剧·强冲突 | 6 | dialogue_ratio, ending_type | 仅静态 | 格式特殊，未独立盲评 |
| suspense-mystery | 悬疑·灵异推理 | 6 | 无 | 仅静态 | 规则特色强，未盲评 |
| tomato-fast | 番茄快节奏 | 6 | dialogue_ratio, para_max_chars, sentence_max_chars, opening_type, ending_type | 已盲评 | 8.0，当前最成熟 |
| tomato-serial-burst | 番茄长篇·连载爆点 | 6 | 无 | 仅静态 | 题材型，未验证 |
| tomato-short-hook | 番茄短篇·强钩子 | 6 | ending_type | 仅静态 | 题材型，未验证 |
| transmigrate-quick | 穿书·快穿 | 6 | 无 | 仅静态 | 题材型，未验证 |
| urban-war-god | 都市·战神赘婿 | 8 | dialogue_ratio, para_max_chars, sentence_max_chars | 已盲评 | 修订后 7.4，已接近人工网文 |
| wuxia-dataflow | 武侠·数据流成长 | 6 | 无 | 仅静态 | 题材型，未验证 |
| xianxia-classical | 仙侠·古典修真 | 6 | 无 | 仅静态 | 题材型，未验证 |
| xuanhuan-levelup | 玄幻·热血升级 | 6 | 无 | 仅静态 | 题材型，未验证 |

## 深入判断

### 1. 特色有，但大多停在“题材说明”

真正有声音差异的：`tomato-fast`（短句/对话/爽点）、`urban-war-god`（打脸四拍/身份分层）、`romance-sweet`（心动细节/关系阶段）、`guyan-elegant`（古言语感/以景衬情）、`literary-restraint`（留白/克制）、`suspense-mystery`（线索公平/恐怖克制）。
其余多数是“写什么”的题材规范，不是“句子怎么写”的声音规范。模型最终容易回到同一种短句对话流。

### 2. 只有 6/24 能被机器验收

只有 `action-not-psych`、`script-strong`、`tomato-fast`、`tomato-short-hook`、`urban-war-god`、`literary-restraint` 带了任何可机械检查的 `dialogue_ratio / para_max_chars / sentence_max_chars / opening_type / ending_type`。
其余 18 个包即使选中文风，系统也只能把文字规则塞进 prompt，无法在写后核对“像不像这个文风”。

### 3. 双源漂移

`writing_packs/styles/*.json` 的 24 个包和 `prompt_presets.py` 的 24 条预设，23 个名称重叠；一个通过 `/api/writing-packs` 进前端，一个通过 `prompt_templates` seed 进数据库。两套文本不完全一致，用户看到的名称和写作实际使用的指令可能不同。

### 4. 已测试的只有 3 个

真正跑过 2000 字盲评的是 `tomato-fast`（8.0）、`urban-war-god`（修订后 7.4）、`romance-sweet`（7.6）。其余 21 个没有同题盲评，不能把“包存在”当成“文风成立”。

## 建议

1. **先做 6 个声音家族，不扩 24 个题材包**：番茄快节奏、悬疑克制、现言甜宠、古言典雅、玄幻/仙侠热血、文学留白。
2. 每个声音包统一加 6 个可验收参数：平均句长、段落中位、短段占比、对话占比、比喻密度、身体反应密度；不要只写“冷峻/灵动”这类形容词。
3. 每个声音配 20 段原文范例（300-600 字，按开章/对白/心理/过渡/收尾分类），写作模型按场景取 2-3 段 few-shot，而不是只看规则。
4. 把 `writing_packs` 设为唯一事实源，`prompt_presets.py` 由它生成或合并，消除 24 vs 24 的双源漂移。
5. 每次新增文风，必须附一份同题 2000 字样章 + 双盲评；没有盲评的文风只能标为“试验包”。
