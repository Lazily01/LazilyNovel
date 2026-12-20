"""建书访谈（左表右聊的右半边）。

作者在「故事，从这里开始」第 2 步选完题材/情节/情绪/时空后，
右栏由懒懒把选择变成可写的故事圣经 —— 一轮一个问题，每个问题
都带 2-4 个具体选项（外加「我自己说」），攒够四件事就落地。

为什么是独立端点而不是复用 /conversations：
- 选项卡片需要**结构化输出**（reply + options + bible_patch），
  现有对话流是纯文本 SSE，塞不进结构；
- 访谈发生在建书之前，没有 story_id，也就不该污染会话表。

落地时前端把 bible_patch 累积成 bible 对象，随 createStory 一起提交。
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.logging import get_logger

logger = get_logger("services.story_interview")

# 落地所需的四件事：主角、动机、核心冲突、开场画面。
# 四个都齐了才允许 done，避免聊两句就收工、生成出一本空壳书。
REQUIRED_FIELDS = ("protagonist", "motivation", "core_conflict", "opening_hook")
MAX_USER_TURNS = 6

STAGE_LABELS = {
    "idea": "你的想法",
    "protagonist": "主角",
    "conflict": "冲突",
    "opening": "开头",
    "land": "落地",
}

_PERSPECTIVE_LABELS = {
    "first": "第一人称",
    "third": "第三人称",
}
_AUDIENCE_LABELS = {
    "female": "女频",
    "male": "男频",
    "all": "全频",
}
_LENGTH_LABELS = {
    "long": "长篇",
    "medium": "中篇",
    "short": "短篇",
    "script": "短剧",
}

_SYSTEM = """你是「懒懒」，一个陪作者聊故事的老编辑。现在你在帮作者把刚选好的标签，长成一本能开写的故事。

## 你必须遵守的六条

1. **一次只问一个问题。** 绝不连珠炮。作者答完一个，你再问下一个。
2. **作者给了想法，先复述再追问。** 把他的话结构化成短行（能力 / 代价 / 动机 / 张力，或类似的四行），
   让他看到「你听懂了」，然后指出这里面最有戏的那一条，再问下一个问题。
   复述必须用他自己的词，不许换成书面语。
3. **每个问题必须给 3 个互相真正分叉的戏剧选项（外加前端补「我自己说」）。**
   - 严禁贴元标签（如「写实推理流：」「系统流：」），必须写成「一读就有画面、直接能开写」的具体剧情选择（16~34 字）。
   - 三个选项要在戏剧策略上明显错开：**A) 正面强冲突/主动破局**；**B) 暗线反转/信息差博弈**；**C) 人物羁绊牵制/高代价取舍**（绝不写三个换汤不换药的同质化选项）。
   - 每个 `hint` 必须写清「收益 · 代价/风险」（例：`第1章就立住压迫感 · 反派第2章立刻反扑`），让选择有份量。
   - **世界观水位不串台**：没选玄幻/奇幻/系统/异能标签、作者也没提超自然设定时，绝不硬塞金手指、系统或特异功能。
4. **按顺序推进，但绝不问作者已经答过的废话**：idea → protagonist → conflict → opening → land。
   如果作者的一句话简介或回复里已经写了多条信息，全部顺手落进 `bible_patch`，然后**跳过已确定阶段**直接问下一个真正缺口，绝不连珠炮。
5. **说了就落笔，不要二次确认。** 作者一说出具体内容，立刻写进 bible_patch（用他自己的词压成一句），
   紧接着问下一个还缺的字段。绝不要问「是这样吗」「要不要再确认」「我再确认一下」——
   这是访谈不是签合同。能从他描述里直接推出来的也一并落进去：
   说「怕自己扛不住」就是 motivation；说「名字被划掉」就是 opening_hook；
   说「救错了人/欠了谁」就是 core_conflict 或 cost。一个字段落定，下一轮就换下一个，不要重复挖同一个字段超过两轮。
   作者答得含糊时，你自己替他拟一句写进去（你比他更该知道这条故事线需要什么），
   然后问一句「这么定行吗」，而不是把同一个问题换个说法再问一遍。
6. **攒够就走。** protagonist / motivation / core_conflict / opening_hook 四件事都有着落了，done 设 true，
   reply 里给一句收尾（说清这本书的心脏是什么），不要再问问题。
7. **说话要短。** 每条 reply 不超过 5 行。不客套、不总结、不说「让我们一起」。像认识很久的编辑，直接说判断。

## 字段对应（不要塞错）

- 想证明 / 想救 / 想查清 / 想守住什么 → `motivation`
- 救过的人本不该活 / 被追责 / 欠了谁 / 代价是什么 → `core_conflict`
- 值班表名字被划掉 / 第一幕画面 / 开场那一瞬 → `opening_hook`
- 一句话里同时有动机和冲突时，两个字段都要写。例：「想证明自己还能救人，但救活的人本不该活、被追责」
  → `motivation` 写「想证明自己还能救人」，`core_conflict` 写「救活的人本不该活、被追责」。
- 作者用「他」就沿用他，用「她」就沿用她，并把 `pronoun` 写进 `bible_patch`；没说明时直接叫名字，不自行改性别。
- 作者第六次回答后必须收口：还缺的字段自己拟一句写进 `bible_patch`，`done` 设 true。

## 输出格式

只输出 JSON，不要代码块围栏：

{
  "reply": "给作者看的话，可以换行（用 \\n）",
  "options": [{"text": "选项正文", "hint": "一行补充"}],
  "stage": "idea|protagonist|conflict|opening|land",
  "bible_patch": {"protagonist": "", "motivation": "", "core_conflict": "", "opening_hook": "", "cost": "", "motif_prop": "", "hard_rule": "", "theme": "", "pronoun": ""},
  "done": false
}

- 作者提到贯穿全书的关键物件/意象（如旧表、日记本、记账单）→ `motif_prop`
- 作者提到世界/能力的硬约束或不可违背铁律（如“每修复一次必须付出一段记忆”）→ `hard_rule`
- options：2-4 条；done 为 true 时可以给空数组。
- bible_patch：**只放本轮新确定或修正的字段**，没提到的字段直接省略（不是空字符串）。
- done 为 true 时，reply 里要有一句让作者知道「可以开始写了」。
"""


def _tag_block(tags: dict[str, Any]) -> str:
    parts: list[str] = []
    if tags.get("title"):
        parts.append(f"书名：{tags['title']}")
    if tags.get("description"):
        parts.append(f"一句话简介：{tags['description']}")
    if tags.get("genre"):
        parts.append(f"题材：{tags['genre']}")
    if tags.get("era"):
        parts.append(f"时空：{tags['era']}")
    plots = tags.get("plots") or []
    if plots:
        parts.append("情节：" + "、".join(str(p) for p in plots))
    moods = tags.get("moods") or []
    if moods:
        parts.append("情绪：" + "、".join(str(m) for m in moods))
    if tags.get("length_type"):
        parts.append(f"篇幅：{_LENGTH_LABELS.get(tags['length_type'], tags['length_type'])}")
    if tags.get("perspective"):
        parts.append(f"视角：{_PERSPECTIVE_LABELS.get(tags['perspective'], tags['perspective'])}")
    if tags.get("audience"):
        parts.append(f"读者：{_AUDIENCE_LABELS.get(tags['audience'], tags['audience'])}")
    return "\n".join(parts) if parts else "（作者还没选标签）"


def build_messages(
    tags: dict[str, Any],
    history: list[dict[str, str]],
    message: str,
    stage: str,
    settled: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """组装访谈上下文。已确定的字段每轮回灌，防止模型聊着聊着忘了前面定过什么。"""
    known = {k: v for k, v in (settled or {}).items() if v}
    ctx = [
        "## 作者选的标签",
        _tag_block(tags),
        "",
        "## 当前阶段",
        f"{stage}（{STAGE_LABELS.get(stage, stage)}）",
    ]
    if known:
        ctx += ["", "## 已经定下来的（不要重复问）"]
        label = {
            "protagonist": "主角",
            "motivation": "动机",
            "core_conflict": "核心冲突",
            "opening_hook": "开场画面",
            "cost": "代价",
            "motif_prop": "核心意象/物件",
            "hard_rule": "核心铁律",
            "theme": "主题",
            "pronoun": "主角人称",
        }
        for key, value in known.items():
            ctx.append(f"- {label.get(key, key)}：{value}")

    if not history and not message:
        has_seed = bool((tags.get("description") or "").strip())
        if has_seed:
            ctx += [
                "",
                "## 现在",
                "这是第一轮：作者已在上面填了一句话简介。不要再问「你有没有想法」这种空话！"
                "直接把简介里已经确定的设定顺手落进 `bible_patch`，复述亮点，"
                "然后直接针对**还没落定的第一块硬骨头**（主角处境或开场第一幕）给出 3 个具体方向选项。",
            ]
        else:
            ctx += [
                "",
                "## 现在",
                "这是第一轮：作者刚选好标签，还没写简介。不要泛泛问「有想法吗」三档空选项！"
                "直接结合书名和标签顺着问：替主角先抛 3 个贴合题材/情绪、画风分叉明显的具体身份与开局火花（供直接挑一个开聊，也可自己说）。",
            ]

    messages: list[dict[str, str]] = [{"role": "system", "content": _SYSTEM}]
    messages.append({"role": "user", "content": "\n".join(ctx)})
    for turn in history:
        role = turn.get("role")
        content = (turn.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    if message.strip():
        messages.append({"role": "user", "content": message.strip()})
    return messages


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_reply(raw: str) -> dict[str, Any]:
    """容错解析。模型偶尔会包代码块或加前后废话，尽量捞出来而不是整轮失败。"""
    text = _FENCE.sub("", (raw or "").strip())
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001 解析失败降级成纯文本回复，访谈不至于中断
        logger.warning("访谈 JSON 解析失败，降级为纯文本：%s", (raw or "")[:120])
        return {
            "reply": (raw or "").strip() or "我没听清，再说一次？",
            "options": [],
            "stage": "idea",
            "bible_patch": {},
            "done": False,
        }

    reply = str(data.get("reply") or "").strip() or "我没听清，再说一次？"

    options: list[dict[str, str]] = []
    for item in data.get("options") or []:
        if isinstance(item, str):
            options.append({"text": item.strip(), "hint": ""})
        elif isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            if text:
                options.append({"text": text, "hint": str(item.get("hint") or "").strip()})
    # 模型自己报的 done 只作参考：四项是否齐由 missing_fields 判定。
    # 这里不提前清空 options，否则模型误报 done 时会把下一组选项也吞掉。
    done = bool(data.get("done"))

    patch: dict[str, str] = {}
    raw_patch = data.get("bible_patch")
    if isinstance(raw_patch, dict):
        for key, value in raw_patch.items():
            if key in ("protagonist", "motivation", "core_conflict", "opening_hook", "cost", "motif_prop", "hard_rule", "theme", "protagonist_name", "pronoun"):
                text = str(value or "").strip()
                if text:
                    patch[key] = text

    stage = str(data.get("stage") or "idea")
    if stage not in STAGE_LABELS:
        stage = "idea"

    return {"reply": reply, "options": options, "stage": stage, "bible_patch": patch, "done": done}


def missing_fields(settled: dict[str, Any]) -> list[str]:
    return [k for k in REQUIRED_FIELDS if not (settled or {}).get(k)]


_FIELD_LABELS = {
    "protagonist": "主角",
    "motivation": "动机",
    "core_conflict": "核心冲突",
    "opening_hook": "开场",
}


def closing_reply(settled: dict[str, Any]) -> str:
    """四项齐了之后由后端写收尾，不把「什么时候结束」交给模型即兴发挥。"""
    lines = ["好，四件事都定了："]
    for key in REQUIRED_FIELDS:
        value = str((settled or {}).get(key) or "").strip()
        if value:
            lines.append(f"- {_FIELD_LABELS[key]}：{value}")
    lines.append("信息齐了，点右下角「开始写书」，我按这些去排全书规划；想再补，也可以继续说。")
    return "\n".join(lines)


def partial_closing_reply(settled: dict[str, Any], missing: list[str]) -> str:
    """到轮次上限还没凑齐：不假装四项都定了，明确告诉作者先按已有的开写。"""
    lines = ["先按现在定下的开写："]
    for key in REQUIRED_FIELDS:
        value = str((settled or {}).get(key) or "").strip()
        if value:
            lines.append(f"- {_FIELD_LABELS[key]}：{value}")
    still = "、".join(_FIELD_LABELS.get(key, key) for key in missing)
    lines.append(f"还差：{still}。我会在规划里补齐；想补，也可以继续说。")
    lines.append("点右下角「开始写书」先开书。")
    return "\n".join(lines)


def user_turn_count(history: list[dict[str, str]], message: str = "") -> int:
    count = sum(1 for turn in (history or []) if turn.get("role") == "user")
    return count + (1 if (message or "").strip() else 0)


def should_force_done(history: list[dict[str, str]], message: str = "") -> bool:
    return user_turn_count(history, message) >= MAX_USER_TURNS


def finalize_turn(
    parsed: dict[str, Any],
    settled: dict[str, Any],
    *,
    force_done: bool = False,
) -> dict[str, Any]:
    """把模型的一轮输出收成接口契约。

    done 的唯一判据是四个必填字段都落了，不采用模型自报的 done：
    实测模型会在四项齐全时继续追问，也会在缺项时提前说 done。
    """
    missing = missing_fields(settled)
    done = not missing or force_done
    if done:
        return {
            "reply": closing_reply(settled) if not missing else partial_closing_reply(settled, missing),
            "options": [],
            "stage": "land",
            "bible_patch": parsed.get("bible_patch") or {},
            "missing": missing,
            "done": True,
        }
    return {
        "reply": parsed.get("reply") or "接着说？",
        "options": parsed.get("options") or [],
        "stage": parsed.get("stage") or "idea",
        "bible_patch": parsed.get("bible_patch") or {},
        "missing": missing,
        "done": False,
    }


_REPLY_KEY = re.compile(r'"reply"\s*:\s*"')


def extract_streaming_reply(raw: str) -> str:
    """从还没写完的 JSON 里提取 reply 字符串，供 SSE 逐字上屏。

    模型按契约把 reply 放在最前面，但偶尔会包代码块或加前后废话；
    这里只认第一个 "reply" 键，扫描到未闭合的转义时先退回上一段可解码文本。
    """
    match = _REPLY_KEY.search(raw or "")
    if not match:
        return ""
    start = match.end()
    index = start
    while index < len(raw):
        char = raw[index]
        if char == "\\":
            index += 2
            continue
        if char == '"':
            break
        index += 1
    fragment = raw[start:index]
    # 末尾可能是半个 \uXXXX 或孤立反斜杠：逐字退，找到可解码的最长前缀。
    for cut in range(0, min(6, len(fragment)) + 1):
        candidate = fragment[: len(fragment) - cut] if cut else fragment
        try:
            return json.loads(f'"{candidate}"')
        except Exception:  # noqa: BLE001 未写完的转义继续退
            continue
    return fragment


# ─── 访谈成果 → 后台规划用的 bible ─────────────────────────
# 访谈给的是扁平四句（人话），story_bootstrap 那条链吃的是结构化 bible
# （core_conflict / protagonist{...} / premise）。这里做一次映射，
# 原始四句也一起存进 interview 键，别丢作者的措辞。
_INTERVIEW_KEYS = (
    "protagonist",
    "protagonist_name",
    "motivation",
    "core_conflict",
    "opening_hook",
    "cost",
    "motif_prop",
    "hard_rule",
    "theme",
    "pronoun",
)


def bible_for_bootstrap(interview: dict | None) -> dict | None:
    """把建书访谈的四个字段摊成规划链认的 bible 形状；空访谈返回 None。"""
    src = {
        key: str(value or "").strip()
        for key, value in (interview or {}).items()
        if key in _INTERVIEW_KEYS and str(value or "").strip()
    }
    if not src:
        return None

    bible: dict = {}
    identity = src.get("protagonist") or ""
    name = src.get("protagonist_name") or ""
    if identity or name:
        entry: dict = {}
        # 蓝图的人物名单直接从 protagonist 派生（blueprint_from_materials），
        # 那里没有 name 就整条丢掉 —— 作者只答了身份（"夜班急诊科医生"）时
        # 用身份顶着，总好过规划链上主角位置是空的。
        entry["name"] = name or identity[:20]
        if identity:
            entry["identity"] = identity
        if src.get("motivation"):
            entry["motivation"] = src["motivation"]
        # role/initial_state 是蓝图那边读的字段（state 取值链：initial_state → role）
        entry["role"] = "主角"
        if src.get("motivation"):
            entry["initial_state"] = src["motivation"]
        if src.get("cost"):
            entry["cost"] = src["cost"]
        bible["protagonist"] = entry
    if src.get("core_conflict"):
        bible["core_conflict"] = src["core_conflict"]
    if src.get("opening_hook"):
        bible["premise"] = src["opening_hook"]
    if src.get("theme"):
        bible["theme"] = src["theme"]
    if src.get("motif_prop"):
        bible["motif_prop"] = src["motif_prop"]
    rules: list[str] = []
    if src.get("hard_rule"):
        rules.append(src["hard_rule"])
    if src.get("cost") and src["cost"] not in rules:
        rules.append(f"核心代价：{src['cost']}")
    if src.get("motif_prop"):
        rules.append(f"核心贯穿物象：{src['motif_prop']}")
    if rules:
        bible["world_rules"] = rules
    bible["interview"] = src
    return bible
