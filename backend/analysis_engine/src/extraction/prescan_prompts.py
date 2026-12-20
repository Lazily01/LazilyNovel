"""Prompt templates for entity pre-scan Phase 2 LLM classification."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.models.entity_dict import EntityDictEntry

_SYSTEM_PROMPT = """\
你是一个小说实体分类专家。你的任务是对从一部小说中自动提取的高频专有名词候选列表进行分类。

## 任务
1. 仅保留**真正的命名实体**放入 `entities`：person（具体人物姓名/固定绰号，不含“医生/司机/老人/大家”等纯职业或泛称）、location（具体地名/建筑专名，不含“门口/车厢/楼道/站台”等通用场所）、item（具有专有名称的物品/功法/武器/关键证物，不含“手机/钥匙/外套/声音/屏幕”等普通日常物品）、org（具体组织/门派/公司/医院/学校/车队）、concept（专有世界观设定/体系/规则）
2. 识别明确的别名关系（同一实体的不同称呼，含西方译名简称与绰号）放入 `alias_groups`
3. 非实体日常词汇（如“然后/屏幕/声音/楼梯/车厢/钥匙/外套/司机”）**直接从 `entities` 省略即可**，无需在 `rejected` 中逐一列举，以大幅精简输出
4. 若可从高频实体清晰判断小说题材，补充 `genre_hint`（仅限：`fantasy` / `wuxia` / `historical` / `realistic` / `urban` / `mystery` / `scifi` / `western_fantasy`，无法判断留空字符串 `""`）

## 输出格式
输出严格的 JSON：
{
  "genre_hint": "realistic",
  "entities": [
    {"name": "韩立", "type": "person", "confidence": "high"},
    {"name": "七玄门", "type": "org", "confidence": "high"}
  ],
  "alias_groups": [
    ["孙悟空", "行者", "齐天大圣", "猴王"]
  ]
}

## 注意事项
- entities 中每个词只出现一次，**普通日常名词不要硬塞进 entities**
- alias_groups 中的词必须是真正指代同一实体的候选词；同姓不同人、亲属关系（父子/夫妻）绝对不要合组
- confidence: high（确定是专名实体）、medium（可能是实体）、low（不确定）
- 只输出合法 JSON，不要输出其他内容"""


def build_classification_prompt(
    candidates: list[EntityDictEntry],
    max_candidates: int = 200,
) -> tuple[str, str]:
    """Build system + user prompt for LLM entity classification.

    Returns (system_prompt, user_prompt).
    """
    # Take top candidates by frequency
    top = candidates[:max_candidates]

    lines = ["以下是从小说中自动提取的高频专有名词候选列表，请进行分类：", ""]
    lines.append("| 词 | 出现频次 | 来源 | 上下文示例 |")
    lines.append("|---|---------|------|----------|")

    for entry in top:
        ctx = (entry.sample_context or "")[:50]
        # Escape pipe characters in context
        ctx = ctx.replace("|", "\\|")
        lines.append(f"| {entry.name} | {entry.frequency} | {entry.source} | {ctx} |")

    user_prompt = "\n".join(lines)
    return _SYSTEM_PROMPT, user_prompt
