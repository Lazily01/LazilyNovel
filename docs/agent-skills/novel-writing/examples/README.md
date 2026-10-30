# 示例

这组文件演示**一次完整的单章闭环**：输入 → 计划 → 节拍 → 正文 → 审稿 → 记忆增量。

- `example.md`：正文样例。压缩过的短章（454 字），只为演示契约，不代表推荐章节长度。
- `example.bundle.json`：同一章的计划、节拍、审稿、记忆增量。
- `input.example.json`：平台调用时传给技能的输入样例。

## 跑校验

```bash
python3 -I scripts/check_bundle.py examples/example.bundle.json --manuscript examples/example.md
```

期望输出：

```text
chapter 12 《裂表》
length: 454 CJK (target 454 ± 10%)
scenes: 3 | issues: 1 (must_fix 0) | memory: 7
OK 契约通过（未检查文采、动机、节奏与伏笔质量）
```

## 怎么读这份 bundle

| 字段 | 这一章里的作用 |
|---|---|
| `plan.goal` | 林晚要确认屋里有没有第二个人 |
| `plan.entry_state` → `exit_state` | 以为只有母亲 → 确认有第二个人，改住酒店 |
| `plan.info_gap` | 读者知道小票是两人份，母亲以为女儿没看见 |
| `plan.scenes[].turn` | 男表 → 咳嗽 → 小票，三次可见转折 |
| `plan.scenes[].anchors` | 正文里能逐字找到的落点，防止“计划写了、正文没写” |
| `plan.hook_quote` | 最后一句，章末落点 |
| `beats` | 时间、地点、在场者知识、物件状态、因果链 |
| `review` | 1 条建议、1 条优点；优点也必须引用原文 |
| `memory_delta` | 新增事实、变化事实、两条新伏笔、人物状态 |

## 它没有展示什么

- 3000 字标准章的实际密度；样例压缩到 454 字，转折密度偏高。
- 多轮修复。`revisions` 为空，因为这是审稿后的最终状态；真实流程里若改过稿，应记录 `round`、`issue_ids`、`mode` 和一句 `summary`。
- 与作品记忆/人物卡的对接。真实使用时，`source` 应能回到章节或原文。

## 替换成自己的作品

1. 复制 `input.example.json`，填本章输入。
2. 按 `SKILL.md` 产出 `plan`、`beats`、`manuscript`、`review`、`memory_delta`。
3. 把 `memory_delta` 写回作品记忆或 `memory-ledger.md`。
4. 跑校验器；有 `E_` 错误先修，`W_` 警告逐条判断。
