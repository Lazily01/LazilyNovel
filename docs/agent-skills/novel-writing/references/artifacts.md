# 交付物结构

正文是交付物；计划、节拍、审稿、修复、记忆增量是**可检查的中间产物**。它们不是给作者看的报告，而是防止正文跑偏的约束。

## 一、`bundle` 总览

```json
{
  "chapter": 12,
  "title": "裂表",
  "pov": "林晚",
  "word_target": 3000,
  "tolerance": 0.1,
  "count_mode": "cjk",
  "status": "delivered",
  "plan": {},
  "beats": {},
  "review": {},
  "revisions": [],
  "memory_delta": {}
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `chapter` | 是 | 正整数，章节序号 |
| `title` | 是 | 章名；不写进正文 |
| `pov` | 是 | 视角人物或视角类型 |
| `word_target` | 是 | 目标字数（按 `count_mode`） |
| `tolerance` | 否 | 默认 0.1，允许 0–0.5 |
| `count_mode` | 否 | `cjk`（默认，只数汉字）或 `chars`（去空白字符） |
| `status` | 否 | `drafted` / `reviewed` / `patched` / `delivered` / `blocked` |
| `plan` | 是 | 本章计划，见下 |
| `beats` | 是 | 本节拍卡，见下 |
| `review` | 是 | 审稿记录，见下 |
| `revisions` | 否 | 修复轮次，默认 `[]` |
| `memory_delta` | 是 | 记忆增量，见下 |

`count_mode = cjk` 只统计汉字，不含标点、数字、英文；`chars` 去空白后计所有字符。两者都必须在 `word_target ± tolerance` 内。

## 二、`plan`

```json
{
  "goal": "本章主角想做什么，谁/什么在挡",
  "entry_state": "本章开始时最关键的既有状态",
  "exit_state": "本章结束时不可逆的变化",
  "info_gap": {
    "pov": ["视角人物知道什么"],
    "others": ["关键人物知道什么"],
    "reader": ["读者知道而角色不知道什么"]
  },
  "threads": {
    "plant": ["本章要埋的伏笔"],
    "payoff": ["本章要回收的伏笔"],
    "avoid": ["本章明确不碰的线"]
  },
  "scenes": [
    {
      "id": "S1",
      "goal": "本场目标",
      "obstacle": "本场阻力",
      "turn": "本场转折，必须不同于目标",
      "exit_state": "本场结束时改变了什么",
      "anchors": ["正文中必须逐字出现的锚点"],
      "words": 800
    }
  ],
  "hook": "章末钩子",
  "hook_quote": "钩子在正文中的原句",
  "forbidden": ["本章禁止提前发生的事件"],
  "risks": ["最容易写坏的地方 → 预案"]
}
```

规则：

- `scenes` 默认 2–5 场；短章可 1–3 场（校验时传 `--min-scenes 1`）。
- `exit_state` 不得等于 `entry_state`：本章必须留下不可逆变化。
- 每场 `turn` 不得是 `goal` 的同义复述。
- `anchors` 是正文里能逐字找到的词或短语（如 `"鞋柜"`、`"表盘裂了一道缝"`），不是大纲句。
- `hook_quote` 必须逐字出现在正文最后 20%；否则校验器给 `W_HOOK_EARLY`。
- `info_gap` 三个数组都不能为空。没有信息差，就没有读者要追的东西。

## 三、`beats`

```json
{
  "timeline": "本章发生的时间，与上一章的衔接",
  "location": "地点与空间限制",
  "cast": [
    {
      "name": "林晚",
      "knows": ["她此刻知道的事实"]
    }
  ],
  "items": [
    {
      "name": "裂表",
      "state": "在本章中的位置与状态"
    }
  ],
  "constraints": ["空间/时间/规则限制"],
  "causal_chain": ["因为A → 所以B"],
  "end_state": "本节拍结束时的局面"
}
```

规则：

- `cast` 至少一人；每个在场者都要写 `knows`，避免人物知道他不可能知道的事。
- `items` 只写会影响情节的物件；每个物件写清状态变化。
- `causal_chain` 至少一条；每条要能回答“为什么会走到下一步”。
- `end_state` 必须能对上 `plan.exit_state`，对不上就是计划与执行脱节。

## 四、`review`

```json
{
  "verdict": "pass",
  "issues": [
    {
      "id": "C1",
      "type": "continuity",
      "severity": "must_fix",
      "location": "第7段",
      "quote": "正文原句，逐字",
      "problem": "一句话说清哪里不对",
      "fix": "最小改法",
      "evidence": "依据：上一章/人物卡/大纲"
    }
  ],
  "strengths": [
    {
      "quote": "正文原句",
      "why": "为什么有效"
    }
  ],
  "not_checked": ["本轮没有检查的内容"]
}
```

### `verdict`

| 值 | 含义 | 下一步 |
|---|---|---|
| `pass` | 没有 `must_fix` | 交付 |
| `needs_revision` | 有 1–3 条 `must_fix`，可在本场/本章内改 | 修复后重审 |
| `re_plan` | 根因在计划层，或 `must_fix` 超过 3 条 | 回 `plan`，不逐句补丁 |

### `type`

`continuity`（连续性） · `contract`（违背本章目标/禁令） · `causality`（因果断裂） · `craft`（写法） · `voice`（语感/视角） · `reader`（读者理解与追读）

### `severity`

- `must_fix`：不修就不能交付；最多 3 条，超过则判 `re_plan`。
- `should_fix`：明显影响阅读，但可交付后修。
- `suggestion`：可选优化。

### 规则

- 总数 ≤ 7；不要逐句挑刺。
- 每条必须有 `quote`，且**逐字**来自正文；引文 8–80 字为宜，少于 6 字校验器报错。
- `problem` 和 `fix` 必须具体；禁止“节奏可以更好”“人物可以更立体”这类无法执行的判断。
- `strengths` ≤ 3 条；优点也必须引用原文。
- `not_checked` 必须存在；没查就写没查，不要留空数组冒充全查。

## 五、`revisions`

```json
[
  {
    "round": 1,
    "issue_ids": ["C1", "C2"],
    "mode": "patch",
    "summary": "补了玄关到厨房的过渡，删掉母亲解释裂表来历的两句"
  }
]
```

| `mode` | 适用 | 做法 |
|---|---|---|
| `patch` | 局部措辞、衔接、信息遗漏 | 只改相关句段，不动结构 |
| `scene_rewrite` | 场景目标/转折/在场者错误 | 重写该场，保留前后衔接 |
| `re_plan` | 根因在计划 | 回到 `plan`，重新拆场 |

规则：

- 每次修复记一轮；`issue_ids` 对应 `review.issues[].id`。
- 最多 2 轮；两轮仍不过，判 `re_plan` 或交作者决策。
- 修复后必须重审，不能“改完直接交付”。
- 不要用全局润色代替针对性修复；`summary` 要写清改了什么、没改什么。

## 六、`memory_delta`

```json
{
  "facts_added": [
    {"entity": "林晚", "fact": "看见裂表", "source": "正文原句"}
  ],
  "facts_changed": [
    {"entity": "母亲", "from": "独居", "to": "屋内有第二个人留宿", "cause": "咳嗽与小票", "source": "正文原句"}
  ],
  "threads_opened": [
    {"id": "T-07", "text": "裂表的主人是谁", "due": "第14章前"}
  ],
  "threads_closed": [
    {"id": "T-03", "text": "父亲留下的表为什么在母亲家", "source": "正文原句"}
  ],
  "character_states": [
    {"name": "林晚", "state": "确认有第二个人，改住酒店，选择不追问"}
  ],
  "timeline": "第12章凌晨四点，雨停后",
  "next_entry": "第二天中午，林晚回母亲家拿行李"
}
```

规则：

- 只写**本章新增或改变**的事实；不要重复整章摘要。
- 每条事实带 `source`，能回到正文原句或章节号。
- `facts_changed` 必须写 `from` → `to` 和 `cause`；只写 `to` 等于丢掉了变化原因。
- `threads_opened` 必须有 `due`（打算在哪章前回收）；没有期限的伏笔就是债。
- `threads_closed` 要写依据，避免“以为收了其实没收”。
- `next_entry` 是下一章的开场状态，不是剧情预告。
- 至少有一类非空；整章没有任何变化，说明本章没有推进。

## 七、校验器覆盖范围

`scripts/check_bundle.py` 检查：

- 必填字段与类型
- 场景数、场景 id 唯一、`turn ≠ goal`
- `anchors` / `hook_quote` / 审稿引文是否逐字出现在正文
- 字数是否在容差内
- `entry_state ≠ exit_state`
- 审稿结论与 `must_fix` 数量是否自洽
- 记忆增量是否为空、关键字段是否齐全
- 正文是否混入 Markdown 标题/代码块、重复段落、章名/“未完待续”等

它**不检查**：

- 文采、语感、对话是否像人
- 人物动机是否可信
- 伏笔是否真的埋得自然
- 章节与全书大纲的语义一致性
- 事实是否与作品记忆冲突（需要平台侧做事实比对）

这些仍由审稿清单和作者判断负责。校验器通过不等于章节好，只等于**没有交出一份自相矛盾的交付物**。
