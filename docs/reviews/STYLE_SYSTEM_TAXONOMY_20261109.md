# 文风系统声音家族分类学（STYLE SYSTEM TAXONOMY）

> 版本：v1.0 ｜ 研究：style-analyst ｜ 日期：2026-11-09
> 范围：LazilyNovel/backend/app/data/writing_packs/styles 的 24 个文风包、backend/app/services/prompt_presets.py 的 24 条官方预设、STYLE_PRESETS.md、STYLE_PACK_AUDIT_20261108.md、HUMAN_WEB_NOVEL_STYLE_GUIDE_20261108.md
> 性质：只读研究与重构提案，未改任何源码。

## 0. 给决策层的一句话

**24 个“文风包”不是 24 种声音，而是 4 个不同层的东西被塞进了同一个下拉框：8 个声音包、10 个题材/关系包、4 个方法/格式包、2 个关系/同人约束包。继续扩 24 个只会让“文风”更像标签；正确做法是先把声音层收敛成 8 个家族，其余维度拆出去。**

建议的 8 个声音家族：

1. 热爽短打（hot-short-burst）
2. 冷峻克制（cold-restraint）
3. 古典雅致（classical-elegance）
4. 文学留白（literary-restraint）
5. 甜宠轻喜（sweet-romcom）
6. 女频沉浸（female-interiority）
7. 硬核流程（hardcore-procedural）
8. 日常治愈（slice-of-life）

核心判断：**声音家族负责“句子怎么长、段落怎么断、对话怎么接、比喻和身体反应多少”；题材负责“写什么世界、什么冲突”；方法负责“怎么打脸、怎么埋线索、怎么升级”；格式负责“短剧/短篇/长篇/平台”。四层混在一起，才会出现“选了文风包但正文不像这个文风”的问题。**

---

## 1. 定义：什么才算一个“声音”

### 1.1 四层模型

| 层 | 代号 | 回答的问题 | 典型内容 | 是否应进“文风”选择器 |
|---|---|---|---|---|
| 声音层 | L0 Voice | “这段文字读起来是什么质地？” | 句长、段落、对话比例与话轮形态、比喻密度、身体反应密度、语体/叙述者姿态 | **是** |
| 题材层 | L1 Genre | “这个故事发生在什么世界、靠什么冲突成立？” | 玄幻境界、仙侠门派、历史官阶、科幻航行、游戏副本、年代票据、穿书原剧情 | 否，单独选题材 |
| 方法层 | L2 Method | “这一章用什么技巧推进？” | 打脸四拍、身份分层、悬疑线索公平、规则推理、数据流、动作代心理、甜宠心跳点 | 否，作为可选方法 |
| 格式/约束层 | L3 Format / Constraint | “交付形态和边界是什么？” | 短剧剧本格式、短篇/长篇、平台字数、同人原著约束、双男主关系结构 | 否，交给平台/格式/关系配置 |

> 一个包可以同时包含多层，但它的**主层**只能有一个。判断标准不是名字里有没有“文风”，而是：把它的规则单独抽出来，能不能在任意题材的一段 500 字里执行并被读者感知。

### 1.2 声音包的准入标准

我把“声音”拆成 6 个可观察维度。一个包至少明确 3 个维度，才算声音包；只描述剧情、人物关系或世界观的，不算。

| 维度 | 具体问题 | 示例指标 |
|---|---|---|
| V1 句法 | 平均句长多少？长短句怎么交错？ | avg_sentence_len、sentence_len_sd |
| V2 段落 | 一段几段句？短段占比多少？最长段多少？ | paragraph_len_median、short_para_ratio、para_max_chars |
| V3 对话 | 对话占比多少？独立成行吗？话轮多长？有没有口头禅/抢话/改口？ | dialogue_ratio、dialogue_density、dialogue_words_per_turn |
| V4 比喻/意象 | 每千字几个比喻？喻体来自生活还是文学套词？ | simile_per_1000、metaphor_source |
| V5 身体反应 | 身体反应多少？是具体动作还是“指节泛白/瞳孔一缩”模板？ | body_reaction_per_1000、template_body_hits |
| V6 语体/叙述者 | 口语/半文半白/文学腔？第三人称贴身还是远观？解释多还是留白多？ | register、pov、inner_thought_per_1000、explain_theme |

**硬性判定：**

- 只写“人物要立体、感情要真实、剧情要紧凑” → 不是声音包，是创作原则。
- 只写“每章一个爽点、反派要被打脸、结尾留钩子” → 是方法/节奏包，不是声音包。
- 只写“古代称谓、官阶、服饰符合时代” → 是题材考据包，不是声音包。
- 只写“严格贴合原著、不 OOC” → 是同人约束，不是声音包。
- 只写“前 3 秒立冲突、台词 80% 信息量、场景 90 秒” → 是格式/平台包，不是声音包。

### 1.3 人味护栏：所有声音家族都不能突破的底线

来自 HUMAN_WEB_NOVEL_STYLE_GUIDE_20261108.md 的实测锚点（quality_benchmark.py v1.0.0 口径）：

| 指标 | 真人锚点（家宴文/雨夜代驾/去AI版） | 当前 28 篇 AI 稿 | 声音系统的全局护栏 |
|---|---:|---:|---:|
| 平均句长 | 8.4–12.7 字 | 19.7 字 | 任何家族 ≤16 字；古典/文学可放宽到 20 |
| 对话占比 | 28.3%–38.5% | 18.0% | 任何家族 ≥15%；主流叙事 ≥25% |
| 段落中位 | 16.5–24 字 | 57.0 字 | 任何家族 ≤35 字；古典/文学可放宽到 50 |
| 短段（≤20字）占比 | 57.5%–63.9% | 24.8% | 任何家族 ≥40%；古典可放宽到 35%，文学可放宽到 30% |
| 比喻句/千字 | 0–1.3 | 6.3 | 任何家族 ≤3；常规 ≤1.5 |
| 模板身体反应/千字 | 0–0.16 | 1.14 | 任何家族 ≤1.0；常规 ≤0.8 |

**一句话：家族可以有自己的声音，但不能回到“长句 + 大段 + 高比喻 + 高身体反应”的 AI 共相。** 如果某个家族参数超出了这张表，它不是“更有风格”，而是“更不像人”。

---

## 2. 24 个包的逐项判定

### 2.1 判定表

> 主层 = 这个包主要解决哪一层问题；次层 = 它顺带提供的特征；是否声音 = 是否满足 1.2 的 3 个以上声音维度。  
> “去向”列说明如果它不是声音包，应移到哪个维度。

| # | id | 名称 | 主层 | 次层 | 独立声音包？ | 去向 |
|---:|---|---|---|---|---|---|
| 1 | action-not-psych | 动作代心理（通用正文） | 方法（动作代心理） | 声音（短句/动作化） | 否（方法包，但有声音副作用） | 方法层；作为 F1/F2 的方法插件 |
| 2 | dual-hero-tension | 双男主·克制张力 | 关系结构 | 题材（双男主） | 否 | 关系结构层（不占文风名额） |
| 3 | fanfic-canon | 同人·原著向 | 同人约束 | — | 否 | 约束层（不占文风名额） |
| 4 | fantasy-romance | 女频幻情·仙侠言情 | 题材（女频幻情） | 声音（默认 F6 女频沉浸） | 否 | 题材层，默认挂 F6 |
| 5 | female-growth | 女频成长·关系拉扯 | 题材（女频成长） | 关系结构 | 否 | 题材层，默认挂 F6 |
| 6 | game-esports | 游戏·竞技 | 题材（游戏竞技） | 方法（操作流程） | 否 | 题材层，默认挂 F7 |
| 7 | guyan-elegant | 女频古言·典雅 | **声音（古典语体）** | 题材（古言） | **是（强声音）** | 保留在声音层 F3 |
| 8 | history-scheme | 历史·权谋穿越 | 题材（历史权谋） | 方法（制度博弈）、语体（时代感） | 否 | 题材层，默认挂 F3（制度/流程方法可叠 F7） |
| 9 | infinity-rules | 无限流·规则怪谈 | 题材（无限流） | 方法（规则推理） | 否 | 题材层，默认挂 F2 |
| 10 | light-novel-heal | 轻小说·日常治愈 | **声音（日常治愈）** | 题材（轻小说） | **是（调性声音）** | 保留在声音层 F8 |
| 11 | literary-restraint | 文学·留白克制 | **声音（文学留白）** | — | **是（强声音）** | 保留在声音层 F4 |
| 12 | period-family | 年代·家长里短 | 题材（年代） | 方法（生活流） | 否 | 题材层，默认挂 F6 |
| 13 | romance-sweet | 现言·甜宠 | **声音（甜宠轻喜）** | 题材（现言） | **是（调性声音）** | 保留在声音层 F5 |
| 14 | scifi-apocalypse | 科幻·末世星际 | 题材（科幻末世） | 方法（设定自洽） | 否 | 题材层，默认挂 F7 |
| 15 | script-strong | 短剧·强冲突 | 格式（短剧） | 平台（红果）、方法（强冲突） | 否 | 格式层；内容节奏借用 F1 |
| 16 | suspense-mystery | 悬疑·灵异推理 | **声音（冷峻悬疑）** | 题材（悬疑） | **是（强声音）** | 保留在声音层 F2 |
| 17 | tomato-fast | 番茄快节奏 | **声音（热爽短打）** | 方法（打脸四拍） | **是（强声音）** | 保留在声音层 F1 |
| 18 | tomato-serial-burst | 番茄长篇·连载爆点 | 格式（长篇连载） | 方法（爽点节奏） | 否 | 格式/平台层；声音借用 F1 |
| 19 | tomato-short-hook | 番茄短篇·强钩子 | 格式（短篇） | 方法（钩子） | 否 | 格式/平台层；声音借用 F1 |
| 20 | transmigrate-quick | 穿书·快穿 | 题材（穿书快穿） | 关系结构 | 否 | 题材层，默认挂 F6 |
| 21 | urban-war-god | 都市·战神赘婿 | **声音（热爽短打）** | 方法（打脸/身份分层） | **是（强声音）** | 保留在声音层 F1 |
| 22 | wuxia-dataflow | 武侠·数据流成长 | 题材（武侠） | 方法（数据流） | 否 | 题材层，默认挂 F7 |
| 23 | xianxia-classical | 仙侠·古典修真 | **声音（古典语体）** | 题材（仙侠） | **是（强声音）** | 保留在声音层 F3 |
| 24 | xuanhuan-levelup | 玄幻·热血升级 | 题材（玄幻升级） | 方法（数值升级） | 否 | 题材层，默认挂 F7 |

### 2.2 统计结论

- **8/24 是声音包**：审计明确点名的 6 个（tomato-fast、urban-war-god、romance-sweet、guyan-elegant、literary-restraint、suspense-mystery）+ 本报告追加的 2 个语体/调性候选（xianxia-classical 半文半白、light-novel-heal 日常治愈）。后 2 个必须补句长/段落/对话参数才可验收。
- **10/24 是题材/关系包**：fantasy-romance、female-growth、game-esports、history-scheme、infinity-rules、period-family、scifi-apocalypse、transmigrate-quick、wuxia-dataflow、xuanhuan-levelup。
- **4/24 是方法/格式包**：action-not-psych、tomato-serial-burst、tomato-short-hook、script-strong。
- **2/24 是关系/同人约束**：dual-hero-tension、fanfic-canon。

这与 STYLE_PACK_AUDIT_20261108.md 的“24 个包不是 24 种声音，而是 24 个题材/套路包”方向一致，但更细：**不是“全部都是题材”，而是 8 个声音 + 16 个非声音**。审计已经指出只有 6 个包带可机械验收参数、只有 3 个包做过盲评；本报告把“声音”与“题材/方法/格式/约束”分开后，声音包只剩 8 个，才具备逐一补参数和验收的条件。

### 2.3 四个典型误分类

1. **tomato-short-hook / tomato-serial-burst 不是两种声音，是两种格式。** 它们讲的是“前三句/每 600-900 字翻转/章末未完成”这类节奏与篇幅规则；tomato 平台包已经定义了 chapter_words、hook_within_ratio、payoff_every_chapters。再让它们占“文风”名额，用户会以为“短篇文风”和“长篇文风”是两种语言质地，实际只是篇幅/钩子密度不同。
2. **script-strong 不是文风，是格式。** 它要求场景标题、时间地点、人物、动作、台词分行；hongguo 平台包已经有 opening_conflict_seconds=3、scene_max_seconds=90、dialogue_ratio=[0.8,1.0]。它应该出现在“格式/平台”而不是“文风”。
3. **action-not-psych 不是一种独立文风，是“动作代心理”这个通用方法。** 它的核心规则是“不写‘他感到愤怒’，改写摔门/按灭烟/手指停在半空”，这可以服务热爽短打，也可以服务冷峻悬疑。把它固定成一个“文风”，会让所有题材都被迫写成同一种短句动作流。注意：该包里 dialogue_ratio≥60% 是方法包的旧参数，不应带进 F1/F2 的家族向量；迁移时只取“动作代心理”指令，对话占比归目标家族。
4. **dual-hero-tension / fanfic-canon 不是文风，是关系结构与同人约束。** 双男主的“克制张力”是关系写法；同人的“不 OOC”是边界约束。它们应决定“人物关系怎么搭”“哪些不能改”，而不是“句子该多长”。

---

## 3. 建议的 8 个声音家族

### 3.0 家族总表

| 家族 id | 中文名 | 一句话定义 | 代表包 | 核心读者感受 |
|---|---|---|---|---|
| hot-short-burst | 热爽短打 | 短句、短段、高对话、强情绪回报，推着读者往前跑 | tomato-fast、urban-war-god | “别停，下一页” |
| cold-restraint | 冷峻克制 | 信息缺口 + 有限视角 + 动作化情绪，越关键越短 | suspense-mystery、infinity-rules | “不对劲，但我想知道哪里不对” |
| classical-elegance | 古典雅致 | 古典语体、器物光影、身份礼数，以景衬情 | guyan-elegant、xianxia-classical、history-scheme（题材包借语体） | “像旧时光里的人在说话” |
| literary-restraint | 文学留白 | 低解释、高潜台词，主题从行为后果里长出来 | literary-restraint | “读完才回味过来” |
| sweet-romcom | 甜宠轻喜 | 关系微差 + 日常小动作 + 轻幽默，甜而不腻 | romance-sweet | “嘴角自己翘起来” |
| female-interiority | 女频沉浸 | 女性目标、边界、关系成本，情绪有来路 | female-growth、fantasy-romance、transmigrate-quick、period-family | “她就是我，或者我认识的人” |
| hardcore-procedural | 硬核流程 | 规则、数据、操作、制度细节推动，爽点来自解决问题 | xuanhuan-levelup、wuxia-dataflow、game-esports、scifi-apocalypse | “这一步怎么做到的” |
| slice-of-life | 日常治愈 | 低冲突、五感细节、轻快对话，小事推进关系 | light-novel-heal | “像晒过太阳的被子” |

### 3.1 家族 1：热爽短打（hot-short-burst）

- **定义**：以“短句 + 短段 + 高对话 + 高情绪回报”为第一优先的推进型叙述。读者的每一次“爽”都要有具体动作/台词兑现，不靠旁白总结。
- **代表包**：tomato-fast（盲评 8.0，当前最成熟）、urban-war-god（修订后 7.4）。tomato-short-hook、tomato-serial-burst 是格式变体，不单独占家族。
- **独有写法特征**：
  - 句长 8–15 字，70% 句子 ≤20 字；单句超过 60 字必须拆。
  - 段落中位 15–30 字，短段（≤20字）≥50%，单段 ≤80 字；打脸/反转处允许单句成段。
  - 对话 35–50%，独立成行，每话轮 ≤30 字；必须有语气词、抢话、改口、口头禅，至少 1/5 对话带“不完美毛边”。
  - 比喻 ≤1/千字，最好 0；用生活化比喻，不用“像被橡皮擦过”。
  - 模板身体反应 ≤0.8/千字，只给打脸/受伤的关键一下；禁止“指节泛白/瞳孔一缩”。
  - 叙述贴着主角，允许内心吐槽；每 500–800 字一个情绪波动/爽点；章末短对话钩子。
- **独有桥段**：打脸四拍（轻蔑→反差→失态→收账）、身份分层暴露、爽点类型轮换。
- **不负责**：世界设定、职业考据、平台字数；这些交题材/平台层。

### 3.2 家族 2：冷峻克制（cold-restraint）

- **定义**：用信息缺口、有限视角和动作化情绪制造压力。越恐怖/越紧张，句子越短，解释越少；不靠血浆、尖叫和抒情。
- **代表包**：suspense-mystery、infinity-rules；action-not-psych 作为“动作代心理”方法插件，可叠加到任何冷叙事场景。
- **独有写法特征**：
  - 句长 8–16 字，短句为主，长句只用于规则/线索说明。
  - 段落中位 15–30 字，短段 ≥50%；关键句单独成段。
  - 对话 20–35%，短问短答、答非所问、沉默有功能；不解释设定。
  - 比喻 ≤0.8/千字，偏物理、冷硬（“像一根断掉的手指”可以，但要少）；禁“心中一凛”类模板。
  - 模板身体反应 ≤0.5/千字，只写手、脚、呼吸、后颈等具体动作。
  - 叙述者视角受限：主角只知道看到/听到/推断出的；每章 1 个悬念钩子，同时悬置疑问 ≤3。
- **独有桥段**：线索公平（所有依据提前出现）、规则不确定感、旧谜未解不开新谜。
- **不负责**：恐怖场面堆砌、血浆、怪物设定；这些是题材/场景层。

### 3.3 家族 3：古典雅致（classical-elegance）

- **定义**：用古典语体、器物光影和身份礼数承载情绪的雅致叙述。古韵不晦涩、雅致不堆砌；情绪靠感官与留白，不靠现代口语。
- **代表包**：guyan-elegant、xianxia-classical；history-scheme 可以借用其语体，但主层仍是历史题材。
- **独有写法特征**：
  - 句长 10–20 字，四字短语与长句错落；不要通篇短句，也不要通篇长句。
  - 段落中位 20–40 字，短段 ≥35%；允许比热爽稍长的段落。
  - 对话 20–35%，称谓、自称、礼数符合身份；禁现代词汇、网络梗、西式表达。
  - 比喻 1–3/千字，喻体必须是器物、光影、气味、节气等古典意象；禁用“像被橡皮擦过”等现代/通用比喻。
  - 模板身体反应 ≤0.5/千字，用“指尖凉/喉间涩/心口微窒”只在情绪峰值，不能每段一次。
  - 以景衬情；结尾留画面/余韵，不用现代金句总结。
- **独有桥段**：以物寄情、身份礼数、话不说透、以景收束。
- **不负责**：历史制度考据（交历史题材包）、仙侠力量体系（交仙侠题材包）。

### 3.4 家族 4：文学留白（literary-restraint）

- **定义**：低解释、高潜台词的叙述。主题不点破，从人物选择和后果里显现；结尾留余波，不替读者总结。
- **代表包**：literary-restraint。
- **独有写法特征**：
  - 句长 10–20 字，句法可以比网文松，但单句 ≤40 字为宜。
  - 段落中位 25–50 字，短段 ≥30%；允许长段承载回忆/心理，但每千字不超过 1–2 段。
  - 对话 15–30%，可停顿、回避、答非所问；每段对话必须改变关系/信息/行动可能。
  - 比喻 1–3/千字，必须来自人物经验或作品世界；禁用通用网文意象。
  - 模板身体反应 ≤0.3/千字，尽量用动作、物件、空间代替。
  - 叙述者不点题、不说教；结尾用余波/留白，不写“原来/他终于明白/生活还要继续”；单章情绪峰值 4–5，不全篇低温。
- **独有桥段**：潜台词、物件回环、留白结尾、情绪单峰。
- **不负责**：爽点密度、章末钩子、平台留存；这是文学向，不是番茄向。

### 3.5 家族 5：甜宠轻喜（sweet-romcom）

- **定义**：以关系微差、日常小动作和轻幽默驱动的暖调叙述。甜靠具体细节，不靠形容词和重复内心戏。
- **代表包**：romance-sweet（盲评 7.6）。
- **独有写法特征**：
  - 句长 8–15 字，短句为主，轻快；长句只在情绪升温处。
  - 段落中位 15–30 字，短段 ≥50%。
  - 对话 35–50%，轻快有梗，允许吐槽、双关、误解式幽默；不要每句都甜。
  - 比喻 ≤1/千字；身体反应 ≤0.8/千字，只给“距离变化/无意识照顾/心跳点”。
  - 内心 2–4/千字；每章至少一个心跳点；误会不过夜；关系分阶段（陌生→在意→试探→确认）。
  - 章末小动作/对话收尾，不总结。
- **独有桥段**：无意识照顾、距离变化、误会后靠近、关系阶段推进。
- **不负责**：大虐、强冲突、悬疑；这些交其他家族/题材。

### 3.6 家族 6：女频沉浸（female-interiority）

- **定义**：以女性主角的目标、边界、关系成本为中心的沉浸叙述。读者要能看见她的判断、代价和选择，而不是只看见她被爱。
- **代表包**：female-growth、fantasy-romance、transmigrate-quick、period-family；目前没有一个声音包完整承载这个家族，建议新建 canonical 包 female-interiority-v1。
- **独有写法特征**：
  - 句长 10–16 字，允许内心句稍长；段落中位 15–30 字，短段 ≥45%。
  - 对话 25–40%，有试探、回避、称呼变化；不同身份词汇不同。
  - 比喻 ≤1.5/千字，来自生活/关系，不用宏大抽象比喻。
  - 身体反应 ≤1.0/千字，只在情绪峰值；不要用身体反应代替判断。
  - 内心 3–6/千字；每章关系状态至少变化一次；女性友谊、职场能力、家庭责任、现实成本要具体存在。
  - 关键选择由女主做出；禁止连续误会、偷听、救场工具。
- **独有桥段**：边界试探、关系成本、女性互助、选择后果。
- **不负责**：纯甜宠（交 F5）、强爽打脸（交 F1）。

### 3.7 家族 7：硬核流程（hardcore-procedural）

- **定义**：用规则、数据、操作、制度细节推动的“可验证”叙述。爽点来自“这一步怎么做到的”，不是来自作者喊“他很强”。
- **代表包**：xuanhuan-levelup、wuxia-dataflow、game-esports、scifi-apocalypse；建议新建 canonical 声音包 hardcore-procedural-v1。
- **独有写法特征**：
  - 句长 8–16 字，动作句短促；段落中位 15–30 字，短段 ≥45%。
  - 对话 20–35%，以指令、谈判、信息交换为主；少寒暄、少解释。
  - 比喻 ≤0.5/千字；身体反应 ≤0.5/千字，只写动作结果。
  - 每 500 字至少 3 个具体流程/数据/物件；战斗写站位、招式、消耗、判断、应对；升级写代价与收益。
  - 每章一个可量化进展（拿到物资、修好设备、确认坐标、拿下一局）；章末落在新问题/决定。
  - 叙述者不抒情、不总结；数据面板只在升级/换装/受伤/战果节点。
- **独有桥段**：机制解释、资源代价、对手反制、量化进展。
- **不负责**：热血情绪口号、抒情升级；这些要落到具体动作/数据上。

### 3.8 家族 8：日常治愈（slice-of-life）

- **定义**：低冲突、五感丰富、对话轻快的日常流。靠小事推进关系，不靠大事件；情绪点到为止。
- **代表包**：light-novel-heal。
- **独有写法特征**：
  - 句长 8–14 字，短句为主；段落中位 15–30 字，短段 ≥50%。
  - 对话 40–55%，轻快有梗，允许吐槽、双关、误解式幽默；节奏舒缓。
  - 比喻 ≤1/千字；身体反应 ≤0.5/千字。
  - 每场 2–3 个五感细节（气味、温度、光线、声音）；每章一个日常小事件 + 关系微变化。
  - 内心 2–4/千字；角色各有小癖好/小执念；避免煽情与强行升华。
  - 章末小动作/对话，不总结。
- **独有桥段**：一起吃饭、借伞、修东西、误会式幽默、日常小癖好。
- **不负责**：强冲突、悬疑、爽点；这些交 F1/F2。

### 3.9 家族边界规则

1. **一个包只能有一个主家族**；允许 secondary_families 做叠加（例如 history-scheme 主 F3、可叠 F7 制度方法），但 UI 只展示一个主家族。
2. **家族不是题材**：F7 可以服务玄幻/科幻/历史/游戏；F6 可以服务现言/古言/年代/穿书。禁止把“玄幻”当声音家族。
3. **家族不是方法**：打脸四拍、数据流、线索公平、动作代心理都是方法；同一家族可以挂不同方法。
4. **家族不是格式**：短篇/长篇/短剧是格式；同一家族可以写短篇、长篇（但参数需按格式微调）。
5. **家族参数不能突破第 1.3 节的人味护栏**；超出即判“AI 共相”而不是“风格”。

---

## 4. 24 个包到声音家族的映射表

> 映射原则：优先按“文字质地”归主家族；题材/方法/格式包给一个默认主家族（用于没选声音包时兜底），但主层仍是题材/方法/格式。  
> “—”表示不进入声音家族，移到对应维度。

| # | 包 id | 主声音家族 | 主层 | 次层/备注 |
|---:|---|---|---|---|
| 1 | action-not-psych | **冷峻克制**（方法插件，也可叠加热爽） | 方法 | “动作代心理”是通用方法，不单独建家族 |
| 2 | dual-hero-tension | **—** | 关系结构 | 移到关系结构层；如写小说可默认挂 F6 |
| 3 | fanfic-canon | **—** | 同人约束 | 移到约束层；题材/家族由原作决定 |
| 4 | fantasy-romance | **女频沉浸** | 题材 | 女频幻情默认 F6；感情线方法另挂 |
| 5 | female-growth | **女频沉浸** | 题材 | 女频成长默认 F6 |
| 6 | game-esports | **硬核流程** | 题材 | 游戏竞技默认 F7 |
| 7 | guyan-elegant | **古典雅致** | 声音 | 强声音包 |
| 8 | history-scheme | **古典雅致**（可叠硬核流程方法） | 题材 | 历史权谋默认 F3；制度细节用 F7 方法 |
| 9 | infinity-rules | **冷峻克制** | 题材 | 规则怪谈默认 F2 |
| 10 | light-novel-heal | **日常治愈** | 声音 | 调性声音包 |
| 11 | literary-restraint | **文学留白** | 声音 | 强声音包 |
| 12 | period-family | **女频沉浸** | 题材 | 年代生活默认 F6；可叠 F8 日常 |
| 13 | romance-sweet | **甜宠轻喜** | 声音 | 调性声音包 |
| 14 | scifi-apocalypse | **硬核流程** | 题材 | 科幻末世默认 F7 |
| 15 | script-strong | **热爽短打**（仅内容节奏） | 格式 | 短剧格式层；平台参数归 hongguo |
| 16 | suspense-mystery | **冷峻克制** | 声音 | 强声音包 |
| 17 | tomato-fast | **热爽短打** | 声音 | 强声音包，已验证 |
| 18 | tomato-serial-burst | **热爽短打**（格式变体） | 格式 | 长篇连载格式；不独立占声音名额 |
| 19 | tomato-short-hook | **热爽短打**（格式变体） | 格式 | 短篇格式；不独立占声音名额 |
| 20 | transmigrate-quick | **女频沉浸** | 题材 | 穿书快穿默认 F6 |
| 21 | urban-war-god | **热爽短打** | 声音 | 强声音包，已验证 |
| 22 | wuxia-dataflow | **硬核流程** | 题材 | 数据流武侠默认 F7 |
| 23 | xianxia-classical | **古典雅致** | 声音 | 强声音包 |
| 24 | xuanhuan-levelup | **硬核流程** | 题材 | 玄幻升级默认 F7 |

**无法归类的两个包及去处：**

- dual-hero-tension：不是声音，是“双男主关系结构”。移到 relationship_structure 维度；它的“克制”可以作为 F6 女频沉浸或 F2 冷峻的叠加标签，但不应作为独立文风。
- fanfic-canon：不是声音，是“同人原著约束”。移到 constraint 维度；它决定不能改什么，不决定句子怎么写。

**格式/方法包的归处（同样不占 8 个声音名额）：**

- script-strong → format=short_drama；内容节奏借 F1，场景/平台参数来自 platforms/hongguo。
- tomato-serial-burst → format=long_serial；平台参数来自 platforms/tomato。
- tomato-short-hook → format=short_story；平台参数来自 platforms/tomato。
- action-not-psych → method=action_displaces_psychology；可挂 F1/F2。
- 预设侧的 短篇仿写·结构对照 → workflow=short_imitation（方法/工作流），不占 style 名额。

---

## 5. 每个声音家族必须新增的可验收参数

### 5.1 统一 voice_vector 结构

每个声音家族在 style_pack.params 之外新增一个 voice_vector，由以下字段组成（字段名对应 quality_benchmark.py，新增字段需在 v1.1 补齐）：

| 字段 | 含义 | 来源/计算 |
|---|---|---|
| avg_sentence_len | 平均句长（字符） | quality_benchmark.avg_sentence_len |
| sentence_len_sd | 句长标准差 | 同上 |
| paragraph_len_median | 段落长度中位 | 同上 |
| short_para_ratio | ≤20 字短段占比 | 新增计算 |
| para_max_chars | 单段最大字符 | 同上 |
| dialogue_ratio | 对话字数 / 全文字数 | quality_benchmark.dialogue_ratio |
| dialogue_density | 对话段内对话字占比 | 新增计算 |
| simile_per_1000 | 比喻句数/千字 | quality_benchmark.simile_sentence_count |
| body_reaction_per_1000 | 模板化身体反应/千字 | quality_benchmark.body_reaction_count（×2） |
| inner_thought_per_1000 | 直接心理句/千字 | 新增正则+人工复核 |
| opening_type | 开篇类型 | quality_benchmark.opening_type |
| ending_type | 章末类型 | quality_benchmark.ending_type |
| payoff_every_chars | 情绪兑现间隔（可选） | 题材/方法层，不强制所有家族 |

### 5.2 八个家族的硬参数矩阵（建议初始值）

> 数值是“建议初始区间”，需用每家族 20 段样章校准；校准后允许 ±20% 微调，但不得突破第 1.3 节的人味护栏。

| 家族 | avg_sentence_len | paragraph_len_median | short_para_ratio | dialogue_ratio | dialogue_density | simile_per_1000 | body_reaction_per_1000 | inner_thought_per_1000 | para_max_chars |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| F1 热爽短打 | 8–15 | 15–30 | ≥50% | 35–50% | ≥55% | ≤1.0 | ≤0.8 | 1–3 | ≤80 |
| F2 冷峻克制 | 8–16 | 15–30 | ≥50% | 20–35% | ≥45% | ≤0.8 | ≤0.5 | 0.5–2 | ≤100 |
| F3 古典雅致 | 10–20 | 20–40 | ≥35% | 20–35% | ≥40% | 1.0–3.0 | ≤0.5 | 1–3 | ≤120 |
| F4 文学留白 | 10–20 | 25–50 | ≥30% | 15–30% | ≥35% | 1.0–3.0 | ≤0.3 | 1–3 | ≤150 |
| F5 甜宠轻喜 | 8–15 | 15–30 | ≥50% | 35–50% | ≥50% | ≤1.0 | ≤0.8 | 2–4 | ≤80 |
| F6 女频沉浸 | 10–16 | 15–30 | ≥45% | 25–40% | ≥45% | ≤1.5 | ≤1.0 | 3–6 | ≤100 |
| F7 硬核流程 | 8–16 | 15–30 | ≥45% | 20–35% | ≥45% | ≤0.5 | ≤0.5 | 0.5–2 | ≤100 |
| F8 日常治愈 | 8–14 | 15–30 | ≥50% | 40–55% | ≥50% | ≤1.0 | ≤0.5 | 2–4 | ≤80 |

### 5.3 开篇/章末/节奏参数

| 家族 | opening_type | ending_type | payoff/beat 间隔 | 额外硬规则 |
|---|---|---|---|---|
| F1 热爽短打 | conflict_dialogue（前 50 字） | hook_dialogue | 500–800 字一个情绪点 | 打脸四拍、身份分层、章末不总结 |
| F2 冷峻克制 | anomaly/action | new_anomaly_unresolved | 800–1200 字一个线索压力点 | 同时悬置疑问 ≤3、线索公平、视角受限 |
| F3 古典雅致 | scene/action（具体器物） | image/aftermath | 1000–1500 字一个情绪转折 | 禁现代词/网络梗、称谓分层、以景衬情 |
| F4 文学留白 | action/image | aftermath_open | 1500–2500 字一个情绪峰值 | 不点题、不说教、比喻来自人物经验 |
| F5 甜宠轻喜 | dialogue/action | small_action_dialogue | 600–900 字一个心跳点 | 误会不过夜、关系分阶段、甜而不腻 |
| F6 女频沉浸 | dialogue/interior | decision/emotional_turn | 800–1200 字一个关系变化点 | 女主选择、边界/成本、禁止连续误会 |
| F7 硬核流程 | action/process | new_problem_decision | 700–1000 字一个进展点 | 每章一个可量化进展、战斗写操作、升级写代价 |
| F8 日常治愈 | dialogue/action | small_action_dialogue | 800–1200 字一个日常小事件 | 五感细节、低冲突、不煽情 |

### 5.4 验收规则

1. **单章报告**：每章生成后计算 voice_vector，与家族目标区间比对；voice_fit = 1 - 平均归一化偏差。
   - voice_fit ≥0.75：通过；
   - 0.6–0.75：标记“风格漂移”，只提示作者，不自动改写；
   - <0.6：判“文风不合格”，按家族参考样章重写偏差段落（不整章重写）。
2. **连续章节**：同一本书连续 3 章 voice_fit <0.75，触发“家族错配”警告（可能选错家族，不是模型波动）。
3. **硬规则一票否决**：出现下列任一，直接判家族不符：
   - 全文模板身体反应 >1.5/千字；
   - 比喻 >4/千字；
   - 段落中位 >60 字；
   - 对话 <10%；
   - 章末出现“这一切才刚刚开始/命运的齿轮/注定”类总结。
4. **样例校准**：每个家族至少 20 段 300–600 字参考样章（开章 5、对白 5、心理 3、动作 3、过渡 2、收尾 2），由 2 名评审按 HUMAN_WEB_NOVEL_STYLE_GUIDE_20261108.md 7 维 rubric 打分 ≥6.5 才可作为该家族 reference。
5. **不自动改写风格**：与 QUALITY_PIPELINE_AUDIT_20261108.md 的结论一致——style-only 自动修复会磨平作者声音；voice 检查只做报告/建议，不进入自动 patch。

---

## 6. 两个 24 条来源的合并方案

### 6.1 现状：24 vs 24，不是对称复制

| 项目 | writing_packs/styles | prompt_presets.py | 结论 |
|---|---:|---:|---|
| 条目数 | 24 个 JSON | 24 条常量 | 数量相同，内容不同步 |
| 名称完全一致 | — | — | **14 条** |
| 名称不同但概念对应 | — | — | **9 条**（详见 6.3） |
| 仅 writing_packs 有 | 1 条：action-not-psych | 0 | 预设缺“动作代心理” |
| 仅 prompt_presets 有 | 0 | 1 条：短篇仿写·结构对照 | 包缺“结构仿写” |
| 结构化参数 | 6 个包有可机械验收参数 | 0 条有 params | 预设全是文本，无法验收 |
| 已盲评验证 | 3 个（tomato-fast 8.0、urban-war-god 7.4、romance-sweet 7.6） | 无独立验证记录 | 21 个包未验证 |
| STYLE_PRESETS.md | — | 文档写“共 18 条” | 文档滞后于 24 条 |
| 文本漂移实例 | urban-war-god 有 8 条指令 | 对应预设只有 6 条，缺“短句短段/对话 30-45%”两条 | 预设落后于包 |
| 旧文档参数 | tomato-fast 当前 35–55% | STYLE_PRESETS.md 旧文写“≥70%” | 同一预设存在两个口径 |

**根因：** writing_packs.py 是结构化数据层（build_constraint 会把 rules/params 写进 style_constraint，style_block 会把 params 渲染成“可核对参数”）；prompt_presets.py 是另一套手写文本，直接 seed 到 prompt_templates。两条路都能进写作链路，但互不知道对方存在，导致：
- 用户在向导里选的包，和写作时实际拿到的模板文本可能不是同一个版本；
- STYLE_PACK_AUDIT_20261108.md 所说的“双源漂移”；
- QUALITY_PIPELINE_AUDIT_20261108.md 根因 1 的“style_layer 存在时 style_note/style_profile 被清空”——包参数和模板文本互斥。

### 6.2 目标架构：一个事实源，两个投影

    writing_packs/styles/*.json  （唯一事实源；24 个注册项）
            │
            ├──> StyleRegistry（加载/校验/别名解析）
            │       ├──> API /api/writing-packs（前端选择器）
            │       └──> build_constraint() → style_constraint { rules, params, voice_vector }
            │
            ├──> prompt_presets.official_presets()  （自动生成，不再手写）
            │       └──> prompt_templates 表（kind=official）→ style_layer 文本
            │
            └──> STYLE_PRESETS.md（自动生成，不再手写）

**原则：**

1. **writing_packs 是唯一事实源**。任何风格变化先改 JSON；prompt_presets.py 只做投影，不存独立文案。
2. **prompt_presets 是兼容层**。保留 24 条的原因不是“再维护一套”，而是兼容现有 prompt_templates 表和 UI；每条必须带 source_pack_id、layer、voice_family。
3. **文档是生成物**。STYLE_PRESETS.md 从 registry 重新生成，禁止手改；头部计数从实际条目数取。
4. **旧名称是别名**。番茄快节奏、现言·甜宠、女频古言·典雅 等旧名全部进 aliases，保证老书和老草稿解析不变。
5. **冲突以包为准**。如果预设文本与包指令冲突，先修预设生成器；不允许“文本一套、参数一套”。

### 6.3 24 条来源对照与合并动作

| # | pack id | pack 名称 | 对应 prompt preset | 名称状态 | 文本差异 | 合并动作 |
|---:|---|---|---|---|---|---|
| 1 | action-not-psych | 动作代心理（通用正文） | — | 仅包 | — | 生成新增 preset“通用正文·动作代心理”，layer=method |
| 2 | dual-hero-tension | 双男主·克制张力 | 双男主·克制张力 | 完全一致 | 一致 | 保留，layer=relationship |
| 3 | fanfic-canon | 同人·原著向 | 同人·原著向 | 完全一致 | 一致 | 保留，layer=constraint |
| 4 | fantasy-romance | 女频幻情·仙侠言情 | 女频幻情·仙侠言情 | 完全一致 | 一致 | 保留，layer=genre，默认 F6 |
| 5 | female-growth | 女频成长·关系拉扯 | 女频成长·关系拉扯 | 完全一致 | 一致 | 保留，layer=genre，默认 F6 |
| 6 | game-esports | 游戏·竞技 | 游戏·网游竞技 | 改名 | 一致 | 统一显示名，aliases 保留 |
| 7 | guyan-elegant | 女频古言·典雅 | 女频古言·典雅细腻 | 改名 | 一致 | 统一显示名，aliases 保留 |
| 8 | history-scheme | 历史·权谋穿越 | 历史·权谋穿越 | 完全一致 | 一致 | 保留，layer=genre，默认 F3 |
| 9 | infinity-rules | 无限流·规则怪谈 | 无限流·规则怪谈 | 完全一致 | 一致 | 保留，layer=genre，默认 F2 |
| 10 | light-novel-heal | 轻小说·日常治愈 | 轻小说·日常治愈 | 完全一致 | 一致 | 保留，layer=voice（F8） |
| 11 | literary-restraint | 文学·留白克制 | 文学向·留白克制 | 改名 | 一致 | 统一显示名，layer=voice（F4） |
| 12 | period-family | 年代·家长里短 | 年代文·家长里短 | 改名 | 一致 | 统一显示名，layer=genre，默认 F6 |
| 13 | romance-sweet | 现言·甜宠 | 现代言情·甜宠 | 改名 | 一致 | 统一显示名，layer=voice（F5） |
| 14 | scifi-apocalypse | 科幻·末世星际 | 科幻·末世星际 | 完全一致 | 一致 | 保留，layer=genre，默认 F7 |
| 15 | script-strong | 短剧·强冲突 | 短剧剧本·强冲突 | 改名 | 一致 | 统一显示名，layer=format |
| 16 | suspense-mystery | 悬疑·灵异推理 | 悬疑·灵异推理 | 完全一致 | 一致 | 保留，layer=voice（F2） |
| 17 | tomato-fast | 番茄快节奏 | 番茄网文·快节奏 | 改名 | 一致（但 STYLE_PRESETS.md 旧文写 ≥70%） | 统一显示名，layer=voice（F1），更新旧文档 |
| 18 | tomato-serial-burst | 番茄长篇·连载爆点 | 番茄长篇·连载爆点 | 完全一致 | 一致 | 保留，layer=format |
| 19 | tomato-short-hook | 番茄短篇·强钩子 | 番茄短篇·强钩子 | 完全一致 | 一致 | 保留，layer=format |
| 20 | transmigrate-quick | 穿书·快穿 | 女频·穿书快穿 | 改名 | 一致 | 统一显示名，layer=genre，默认 F6 |
| 21 | urban-war-god | 都市·战神赘婿 | 都市·战神赘婿 | 完全一致 | **不一致：预设缺“短句短段/对话30-45%”2条** | 以包为准同步预设 |
| 22 | wuxia-dataflow | 武侠·数据流成长 | 数据流武侠·成长线 | 改名 | 一致 | 统一显示名，layer=genre，默认 F7 |
| 23 | xianxia-classical | 仙侠·古典修真 | 仙侠·古典修真 | 完全一致 | 一致 | 保留，layer=voice（F3） |
| 24 | xuanhuan-levelup | 玄幻·热血升级 | 玄幻·热血升级 | 完全一致 | 一致 | 保留，layer=genre，默认 F7 |
| — | —（仅 preset） | — | 短篇仿写·结构对照 | 仅预设 | — | 移入 workflows（方法/工作流），不占 style 名额 |

### 6.4 Schema v2 建议

在现有 JSON 上新增字段（不破坏旧字段）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| layer | enum: voice/genre/method/format/relationship/constraint | 是 | 主层 |
| voice_family | enum: 8 个 id 或 null | voice 层必填；其他层可填默认值 | 主声音家族 |
| secondary_families | string[] | 否 | 叠加家族，如 history 可叠 classical |
| voice_vector | object（5.1 字段） | voice 层必填 | 可验收参数 |
| status | enum: validated/experimental/deprecated | 是 | 只有 validated 可默认推荐 |
| reference_samples | array（20 条，300–600 字） | voice 层必填 | 用于 few-shot |
| preset_name | string | 是 | prompt_templates 显示名 |
| aliases | string[] | 是 | 旧名称/中文标签 |
| version | int | 是 | 合并版本 |
| source | string | 是 | 出处（白梦/人工/实测） |

**迁移后 24 个注册项仍是 24 个**：8 个 voice + 10 个 genre + 4 个 method/format + 2 个 relationship/constraint；短篇仿写移到 workflows，不增加 style 数量。这样既消除双源漂移，又不减少现有用户可选内容。

### 6.5 迁移步骤（不改代码也能先做的部分）

1. **先补字段，不改行为**：给 24 个 JSON 加 layer、voice_family、status、aliases；所有现有功能照旧。验收：list_packs("styles") 仍返回 24 个。
2. **对照表入库**：把 6.3 的映射写进一个 style_registry_map（报告/文档或迁移脚本草案），每条 pack_id ↔ preset_name；验收：24 条全部有 source_pack_id，2 条单边有 target_layer。
3. **生成 preset**：把 official_presets() 改为从 JSON 生成文本（读取 name、instructions、params、preset_name）；保留旧名称作为 aliases。验收：生成 24 条，内容与 pack 的 instructions 逐条一致（urban-war-god 必须补上 2 条）。
4. **DB 迁移**：prompt_templates 增加 source_pack_id（或按名称映射表），ensure_official_presets 先按 source_pack_id 匹配，再按 name 兜底；旧行不删除，只更新。验收：重启后 24 条官方模板全部存在，旧名称可查。
5. **文档生成**：STYLE_PRESETS.md 改为从 registry 自动生成，头部显示实际数量 24；删除旧“18 条”和旧“≥70%”。
6. **兼容测试**：老书 style_constraint.tone 里的旧中文名（如“热血爽文”“细腻文艺”）通过 find_style_by_label 命中 aliases；验收：所有旧标签都能解析到包。

---

## 7. 分阶段落地顺序与验收标准

### 7.1 阶段表

| 阶段 | 时间 | 动作 | 产出 | 验收标准 |
|---|---:|---|---|---|
| P0 冻结与标注 | 1–2 天 | 给 24 个 JSON 加 layer/voice_family/status/aliases；不改加载逻辑 | 24 个带层级的包；一份 registry 清单 | 24/24 有 layer；8 个 voice 包有 voice_family；旧 API 返回数量不变 |
| P1 拆层与 UI | 3–5 天 | “文风”选择器只显示 8 个 voice；题材/方法/格式/关系移入各自选择器；旧包保留兼容 | 新选择器；兼容层 | 新建书只能选 1 个 voice family；24 个包均可通过 API 取到；旧书 100% 解析成功 |
| P2 参数与样章 | 1 周 | 8 家族各补 voice_vector + 20 段 reference；跑 quality_benchmark；双盲评 | 8 份家族参数卡 + 160 段参考样章 | 8/8 有 vector；每家族 ≥1 个包盲评 ≥7.0；未验证包标 experimental |
| P3 双源合并 | 3–5 天 | 生成 prompt_presets；DB 加 source_pack_id；重新生成 STYLE_PRESETS.md | 单一事实源 + 24 条投影 | 24 条 preset 与 pack 指令逐条一致；urban-war-god 差异为 0；文档计数 24；旧名 100% 可解析 |
| P4 运行时接入 | 1 周 | style_constraint 带 voice_family/voice_vector；chapter contract 检查；quality gate 只报告不自动改风格 | 可验收的文风链路 | 8 家族各 20 章测试：voice_fit ≥0.75 占 ≥80%；盲评均分不低于当前基线；style-only 自动修复保持关闭 |
| P5 退役/标记 | 持续 | 21 个未验证包标 experimental；无样章不推荐；每季度复评 | 可信的 validated 集合 | 默认推荐只展示 validated；experimental 必须显示“试验”标签 |

### 7.2 量化验收标准

- **覆盖**：24/24 包有唯一 layer；8/8 voice family 有完整 voice_vector 和 20 段 reference。
- **一致**：pack ↔ preset 24 条一一对应（除 2 条单边按计划迁出/新增），文本 diff 为 0；STYLE_PRESETS.md 与 registry 同源。
- **可验收**：每家族至少 1 个包通过双盲评 ≥7.0；每家族 20 章测试中 voice_fit 中位数 ≥0.75；模板身体反应/比喻/段落中位不超第 1.3 节人味护栏。
- **不退化**：现有 3 个已验证包（tomato-fast 8.0、urban-war-god 7.4、romance-sweet 7.6）盲评分数下降不超过 0.3；老书风格标签解析成功率 100%。
- **用户可见**：新建书选“文风”时只看到 8 个声音家族；选题材/方法/格式时不会误以为在选文风；现有 24 个包的功能入口不丢失。

### 7.3 风险与回滚

| 风险 | 影响 | 对策 |
|---|---|---|
| 拆层导致老用户找不到原包 | 选择成本上升 | aliases + 旧标签映射；保留“全部包”高级视图 |
| 8 家族参数过严，生成被卡 | 返修增加 | 只报告不自动改；按 3 章滚动均值判定；作者可手动覆盖 |
| 预设生成丢失手写文案 | UI 文案变差 | 保留 description/tags 字段；生成器只替换正文，不替换展示名 |
| 题材包默认家族错配 | 选错声音 | 题材包给默认 voice_family，UI 明确显示“默认声音，可改” |
| 双源迁移出现半套 | 部分书风格丢失 | 迁移前快照 DB；按 source_pack_id 回填；保留旧行只增不删；回滚脚本按版本恢复 |

---

## 8. 结论

1. **24 个包不是 24 种声音。** 真正的声音包 8 个，其余是 10 个题材/关系、4 个方法/格式、2 个关系/同人约束。继续扩包只会把“题材”伪装成“文风”。
2. **建议 8 个声音家族**：热爽短打、冷峻克制、古典雅致、文学留白、甜宠轻喜、女频沉浸、硬核流程、日常治愈。每个家族用 voice_vector 的 8–10 个参数验收，不再用“冷峻/灵动/细腻”这类形容词。
3. **两个 24 条来源必须合并。** writing_packs 做唯一事实源，prompt_presets 做生成投影，STYLE_PRESETS.md 做生成文档；先补字段不改行为，再拆层，再生成，再迁移 DB。
4. **先做 8 个，不做 24 个。** 21 个未盲评的包只能标 experimental；没有样章和参数的“文风”不算资产，只是 prompt 文案。
5. **声音不是题材，也不是方法。** 把打脸四拍、数据流、线索公平、动作代心理留在方法层；把短剧、短篇、长篇、平台留在格式层；把同人、双男主留在约束/关系层。这样“选文风”才真的在选“文字听起来像谁”。

---

## 附录 A：24 个 JSON 清单（按文件名）

action-not-psych.json、dual-hero-tension.json、fanfic-canon.json、fantasy-romance.json、female-growth.json、game-esports.json、guyan-elegant.json、history-scheme.json、infinity-rules.json、light-novel-heal.json、literary-restraint.json、period-family.json、romance-sweet.json、scifi-apocalypse.json、script-strong.json、suspense-mystery.json、tomato-fast.json、tomato-serial-burst.json、tomato-short-hook.json、transmigrate-quick.json、urban-war-god.json、wuxia-dataflow.json、xianxia-classical.json、xuanhuan-levelup.json

## 附录 B：关键证据索引

- LazilyNovel/docs/reviews/STYLE_PACK_AUDIT_20261108.md：24 包审计；24 个包 = 24 个题材/套路包；6/24 有机械参数；3/24 盲评；21 个未验证。
- LazilyNovel/docs/reviews/HUMAN_WEB_NOVEL_STYLE_GUIDE_20261108.md：真人锚点与全局护栏（句长、对话、段落、比喻、身体反应）。
- LazilyNovel/docs/STYLE_PRESETS.md：旧文档写“共 18 条”；番茄预设旧文“对话占比 ≥70%”，与当前 prompt_presets.py 的 35–55% 不一致。
- LazilyNovel/backend/app/services/prompt_presets.py：24 条官方预设；official_presets() 在第 245 行；render_style_layer() 在第 425 行；预设无 params 字段。
- LazilyNovel/backend/app/services/writing_packs.py：style_block() 第 119 行、build_constraint() 第 162 行、creation_pack_block() 第 193 行；包数据有 instructions/params，但无 layer/voice_family。
- LazilyNovel/docs/reviews/QUALITY_PIPELINE_AUDIT_20261108.md：根因 1（style_layer 清空 style_note/style_profile）、根因 2（任意 style source 禁用 STYLE_RULES）、根因 5（style-only 不修 / hard 修复误伤风格）。
