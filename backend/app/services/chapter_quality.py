"""质量评估标尺：LLM 按固定五维给章节打分，防「写崩」。

零副作用：纯函数调用 LLM，返回 dict 或 None（失败不抛错）。
写作链路接入由主流程决定；本模块只提供标尺本身。
"""
from __future__ import annotations

import re

from app.services.deai_rules import build_flavor_pattern, build_template_pattern
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json
from app.services.chapter_text import count_draft_words

DIMENSIONS = ("pace", "hook", "dialogue", "tension", "deviation")

_QUALITY_SYSTEM = """你是网文质量评估专家。给一章正文按五个维度打分，每维 0-10 的整数。

五维：
- pace 节奏：信息密度与情节推进速度是否匹配本章目标（太快像大纲/太慢流水账都低分）
- hook 钩子：章末是否留下悬念/转折/情绪悬念，读者是否想翻下一章
- dialogue 对话密度：对话占比是否合理（全对话或全叙述都低分）
- tension 情绪张力：情绪起伏是否明确、有无高低潮（平淡流水账低分）
- deviation 偏离度：是否紧扣主线 premise（写无关支线/跑题低分；0=完全偏离，10=紧扣）

严格输出 JSON，不要 markdown 代码块、不要解释：
{"scores":{"pace":8,"hook":7,"dialogue":6,"tension":5,"deviation":9},"summary":"一句话总评","weakest":"最弱一维"}

summary 不超过 40 字。weakest 必须是五维英文名之一。"""


def _parse_rubric(raw: str) -> dict | None:
    """容错解析：优先 JSON（含代码块），失败返回 None。"""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        data = parse_llm_json(text, expect=dict)
    except LLMJSONParseError:
        return None
    scores = data.get("scores")
    if not isinstance(scores, dict):
        return None
    normalized: dict[str, int] = {}
    for dim in DIMENSIONS:
        v = scores.get(dim)
        if not isinstance(v, (int, float)):
            return None
        normalized[dim] = max(0, min(10, int(v)))
    return {
        "scores": normalized,
        "summary": str(data.get("summary") or "")[:80],
        "weakest": str(data.get("weakest") or "")[:20],
    }


async def build_quality_rubric(
    chapter_title: str,
    chapter_body: str,
    story_premise: str,
    target_words: int | None,
    cfg: TextModelConfig,
) -> dict | None:
    """五维质量打分。任何失败返回 None（调用方决定是否提示）。"""
    body = (chapter_body or "").strip()
    if not body:
        return None
    user = (
        f"【章节标题】{chapter_title or '（无）'}\n"
        f"【目标字数】{target_words or '未设定'}\n"
        f"【主线 premise】{story_premise or '（未提供）'}\n"
        f"【正文】\n{body[:20_000]}"
    )
    try:
        raw = await complete_chat(
            [{"role": "system", "content": _QUALITY_SYSTEM}, {"role": "user", "content": user}],
            cfg,
            timeout=120,
            max_tokens=600,
        )
    except Exception:
        return None
    return _parse_rubric(raw)
from dataclasses import dataclass


PERC_PATTERN = re.compile(
    r"听见|听得|闻到|闻见|看清|觉着|觉得|心里|心口|胸口|胃里|嗓子眼|"
    r"后脖|后背|手心|眼前|鼻子里|才明白|明白过来|回过神|忽然想起|"
    r"想起|盘算|算了算|怕的是"
)
BODY_PATTERN = re.compile(
    r"饿|渴|冷|疼|酸|累|腥|馊|发软|发涩|发凉|发紧|打颤|哆嗦|"
    r"咽了口|口水|抽了一下|喘"
)
ANON_PATTERN = re.compile(
    r"有人小声|有人嘀咕|众人|旁边有人|人群里有人|不知谁|有人低声"
)
NOT_IS_PATTERN = re.compile(r"不是[^。！？\n]{1,20}[，]?是")
EVEN_PATTERN = re.compile(r"连[^。！？\n]{1,15}[都也]")
# 来源：writing-and-revision.md 去AI味——「没有A，没有B」工整模板
NO_NO_PATTERN = re.compile(r"没有[^。！？\n]{1,15}[，,]?没有")
SILENCE_PATTERN = re.compile(r"没说话|沉默了|没有表情|没有回答|没吭声|不吭声")
SIMILE_PATTERN = re.compile(r"像[一二]?[个台块只场道条把]")
ENUM_PATTERN = re.compile(r"[^。！？\n]+、[^。！？\n]+、[^。！？\n]+")
TEMPLATE_PATTERN = build_template_pattern()
FLAVOR_PATTERN = build_flavor_pattern()

SIMILE_PATTERN = re.compile(r"像[一二]?[个台块只场道条把]")
DIALOGUE_PATTERN = re.compile(r"“[^”]*”|「[^」]*」")
ENUM_PATTERN = re.compile(r"[^。！？\n]+、[^。！？\n]+、[^。！？\n]+")
POSTURE_PATTERN = re.compile(r"你自己想|你会知道的|到时候你就明白|我不解释")
MARKDOWN_PATTERN = re.compile(r"^\s*[>*|+-]\s|`|\*\*", re.MULTILINE)
NUMBER_UNIT_PATTERN = re.compile(r"[一二两三四五六七八九十百千]+(?:秒|分钟|时辰|遍|次|步|口)")
# 去AI味：禁止「那」字开头的句子（作者正文规范），全章 ≤1 允许一句自然口语
THAT_START_PATTERN = re.compile(r"^那[^。！？\n]{0,6}", re.MULTILINE)
# 架构层（sepia/StoryScope）：结尾「成长+和解+点题」三件套是最强 AI 指纹；
# 高信号句只出现在结尾 400 字符内才计（剧情中「他终于明白真相」是合法动作）
THESIS_ENDING_PATTERN = re.compile(
    r"他终于(明白|懂得|知道|想通)|她终于(明白|懂得|知道|想通)|"
    r"这就是(生活|人生|命运|爱情)|一切都会过去|都会好起来|"
    r"学会了(放下|接受|原谅)|终于(释然|放下)|原来(爱|人生|命运|时间)才是"
)


@dataclass(frozen=True)
class Rule:
    label: str
    key: str
    op: str
    limit: float | tuple[float, float]


# ─── 问题严重度（决定「要不要花 LLM 修」与「修完算不算更好」） ───────────
SEVERITY_HARD = "hard"    # 交付层：字数越界（客观、必须达标）
SEVERITY_STYLE = "style"  # 表达层：硬性 AI 指纹（产品卖点，但不阻断合格）


@dataclass(frozen=True)
class QualityItem:
    """一条机械检查问题（带严重度，便于验收判据按严重度而非条数比较）。"""
    code: str
    severity: str
    message: str


# ─── 规则分层（架构原则：AI指纹=硬性，全风格通用；风格偏好=软性，只展示不判失败） ───
# 硬性（出现即影响"合格"判定）：模板词、工整句式、金句收尾、破折号滥用、
# 字数偏差、重复时间量词——这些是 AI 指纹，任何风格都不该有。
# 软性（仅 metrics 展示，供风格模板/作者参考）：感知句密度、身体感官、比喻、
# 沉默回应、主角名连用、句长分布——这些是风格偏好（古龙流/对话流/极简流
# 都不会堆感知细节），不该由检测器强制，应交由「风格模板」决定。
HARD_RULES = (
    Rule("没有A没有B", "no_a_no_b", "le", 1),
    Rule("不是A是B", "not_is", "le", 1),
    Rule("连…都/也", "even", "le", 1),
    Rule("那字开头句", "that_start", "le", 1),
    Rule("装逼不解释", "posture", "le", 0),
    Rule("结尾升华句", "thesis_tail", "le", 0),
    Rule("Markdown残留", "markdown", "le", 0),
    Rule("模板高频词", "template_phrase", "le", 0),
    Rule("AI味词密度/500字", "flavor_per_500", "le", 1),
    Rule("顿号三连", "triple_enum", "le", 1),
    Rule("破折号", "dash", "le", 5),
    Rule("对话占比%", "dialogue_pct", "range", (0, 75)),
)

SOFT_RULES = (
    Rule("感知句", "perception", "ge", 12),
    Rule("感知/500字", "per_500", "ge", 2),
    Rule("身体反应", "body_feeling", "le", 1),
    Rule("无名反馈", "anonymous_feedback", "le", 0),
    Rule("主角名连用", "hero_repeat", "le", 3),
    Rule("沉默回应", "silence", "le", 3),
    Rule("比喻像…", "simile", "le", 3),
    Rule("对话占比%", "dialogue_pct", "ge", 20),
    Rule("平均句长", "avg_sentence", "range", (8, 20)),
    Rule("最长句", "longest_sentence", "le", 65),
    Rule("平均段长", "avg_paragraph", "range", (15, 40)),
)


def html_to_plain(html: str) -> str:
    """章节 HTML → 纯文本（统一实现，见 chapter_text.html_to_text）。"""
    from app.services.chapter_text import html_to_text

    return html_to_text(html)


def _hero_repeat_clusters(lines: list[str], hero: str) -> int:
    """主角名连用簇数：连续 3 句内主角名出现≥2 次计一个簇（动作复用代理指标）。

    来源：writing-and-revision.md 人工通读清单「情绪是否通过重复动作机械表达」。
    一句一行格式下，连续句都挂主角名做主语 = 机械排比/动作堆叠。
    """
    if not hero or len(lines) < 3:
        return 0
    clusters = 0
    i = 0
    while i <= len(lines) - 3:
        if sum(hero in lines[i + j] for j in range(3)) >= 2:
            clusters += 1
            i += 3  # 跳过该簇，避免重叠计数
        else:
            i += 1
    return clusters


def inspect_text(text: str, hero: str = "") -> dict:
    lines = [part.strip() for part in text.splitlines() if part.strip()]
    compact = re.sub(r"\s", "", text)
    word_count = len(compact)
    # 句长按「句子」统计，段长按「自然段」统计——两个口径分开，避免把整章当一段。
    sentences = [s.strip() for s in re.split(r"[。！？…]+", text) if s.strip()]
    sentence_lengths = [len(re.sub(r"\s", "", s)) for s in sentences]
    paragraphs = [p.strip() for p in text.splitlines() if p.strip()]
    paragraph_lengths = [len(re.sub(r"\s", "", p)) for p in paragraphs]
    perception = len(PERC_PATTERN.findall(text))
    number_units = NUMBER_UNIT_PATTERN.findall(text)
    repeated_units = sorted({item for item in number_units if number_units.count(item) > 1})
    flavor = len(FLAVOR_PATTERN.findall(text))
    return {
        "word_count": word_count,
        "dialogue_pct": round(sum(len(re.sub(r"\s", "", q)) for q in DIALOGUE_PATTERN.findall(text)) / max(word_count, 1) * 100, 1),
        "perception": perception,
        "per_500": round(perception / max(word_count / 500, 1), 1),
        "body_feeling": len(BODY_PATTERN.findall(text)),
        "anonymous_feedback": len(ANON_PATTERN.findall(text)),
        "dash": text.count("——"),
        "not_is": len(NOT_IS_PATTERN.findall(text)),
        "even": len(EVEN_PATTERN.findall(text)),
        "no_a_no_b": len(NO_NO_PATTERN.findall(text)),
        "hero_repeat": _hero_repeat_clusters(lines, hero),
        "silence": len(SILENCE_PATTERN.findall(text)),
        "simile": len(SIMILE_PATTERN.findall(text)),
        "triple_enum": len(ENUM_PATTERN.findall(text)),
        "template_phrase": len(TEMPLATE_PATTERN.findall(text)),
        "flavor": flavor,
        "flavor_per_500": round(flavor / max(word_count / 500, 1), 1),
        "that_start": len(THAT_START_PATTERN.findall(text)),
        "thesis_tail": len(THESIS_ENDING_PATTERN.findall(text[-400:])),
        "posture": len(POSTURE_PATTERN.findall(text)),
        "markdown": len(MARKDOWN_PATTERN.findall(text)),
        "avg_sentence": round(sum(sentence_lengths) / len(sentence_lengths), 1) if sentence_lengths else 0,
        "longest_sentence": max(sentence_lengths) if sentence_lengths else 0,
        "avg_paragraph": round(sum(paragraph_lengths) / len(paragraph_lengths), 1) if paragraph_lengths else 0,
        "longest_paragraph": max(paragraph_lengths) if paragraph_lengths else 0,
        "repeated_units": repeated_units,
    }


def style_quality_score(metrics: dict) -> float:
    """给“人味文风”一个可比较的粗分数，供候选重写择优。

    只做方向性排序，不代替盲评：对话/段落/句长/身体反应越接近真人区间，
    分数越高；满分 10。模板词与 AI 味词作为扣分项。
    """
    dialogue = float(metrics.get("dialogue_pct") or 0)
    avg_sentence = float(metrics.get("avg_sentence") or 0)
    avg_paragraph = float(metrics.get("avg_paragraph") or 0)
    body = float(metrics.get("body_feeling") or 0)
    template = float(metrics.get("template_phrase") or 0)
    flavor = float(metrics.get("flavor_per_500") or 0)
    score = 0.0
    if 25 <= dialogue <= 50:
        score += 3.0
    elif 20 <= dialogue < 25:
        score += 1.5
    elif 15 <= dialogue < 20:
        score += 0.5
    if avg_sentence and avg_sentence <= 15:
        score += 2.0
    elif avg_sentence and avg_sentence <= 18:
        score += 1.0
    if avg_paragraph and avg_paragraph <= 30:
        score += 2.0
    elif avg_paragraph and avg_paragraph <= 40:
        score += 1.0
    if body <= 1:
        score += 1.0
    score -= min(2.0, template * 0.8 + flavor * 0.4)
    return round(max(0.0, min(10.0, score)), 2)


def needs_style_retry(metrics: dict) -> bool:
    """首稿文风明显不达标时，允许生成第二个整章候选。"""
    return (
        float(metrics.get("dialogue_pct") or 0) < 20
        or float(metrics.get("avg_paragraph") or 0) > 40
        or float(metrics.get("body_feeling") or 0) > 2
    )


def _rule_passes(value: float, rule: Rule) -> bool:
    if rule.op == "le":
        return value <= float(rule.limit)
    if rule.op == "ge":
        return value >= float(rule.limit)
    low, high = rule.limit
    return low <= value <= high


def _limit_text(rule: Rule) -> str:
    if rule.op == "le":
        return f"≤{rule.limit}"
    if rule.op == "ge":
        return f"≥{rule.limit}"
    low, high = rule.limit
    return f"{low}~{high}"


def check_chapter_quality_items(
    html: str, *, hero: str = "", target: int | None = None
) -> tuple[dict, list[QualityItem]]:
    """机械检查（结构化版）：每条问题带严重度，供「要不要修 / 修完算不算更好」判定。

    严重度分两档（2026-09-23 定标，依据书 118 的 13 次真实修订调用）：
    - hard：**字数越界**。客观、必须达标，且值得为它花一次 LLM 修订。
    - style：**硬性 AI 指纹**（模板词/破折号/工整句式/重复量词…）。是产品卖点，
      值得修，但**不阻断合格**，也不该单独触发修复（1 条破折号花 25 秒去修不值）。
    修完择优时先比 hard、再比 style —— 旧实现只数总条数，导致「修好字数但多一条
    AI 味」被判无改善而丢掉，而「修好一条 AI 味但字数仍超标」却算改善照收
    （书 118 第 7 章 3354 字 vs 目标 2000 就是这样入的库）。
    """
    text = html_to_plain(html)
    metrics = inspect_text(text, hero)
    metrics["word_count"] = count_draft_words(html)
    items: list[QualityItem] = []
    if target is not None:
        count = int(metrics["word_count"])
        if not target - 200 <= count <= target + 200:
            items.append(QualityItem(
                code="length",
                severity=SEVERITY_HARD,
                message=f"字数={count}，要求 {target - 200}~{target + 200}",
            ))
    for rule in HARD_RULES:
        value = float(metrics[rule.key])
        if not _rule_passes(value, rule):
            items.append(QualityItem(
                code=rule.key,
                severity=SEVERITY_STYLE,
                message=f"{rule.label}={metrics[rule.key]}（要求 {_limit_text(rule)}）",
            ))
    repeated = metrics["repeated_units"]
    if repeated:
        items.append(QualityItem(
            code="repeated_time_unit",
            severity=SEVERITY_STYLE,
            message=f"重复时间量词={repeated}",
        ))
    return metrics, items


def check_chapter_quality(html: str, *, hero: str = "", target: int | None = None) -> tuple[dict, list[str]]:
    """机械检查章节质量。返回 (metrics, failures)。

    failures 只含**硬性 AI 指纹**（全风格通用：模板词/工整句式/破折号/字数）；
    风格性指标（感知句密度/句长/比喻等）在 metrics 里展示但不判失败——
    细节多少是风格模板的职责，检测器不越权。
    需要区分严重度时用 `check_chapter_quality_items`。
    """
    metrics, items = check_chapter_quality_items(html, hero=hero, target=target)
    return metrics, [item.message for item in items]


def severity_rank(items: list[QualityItem]) -> tuple[int, int]:
    """(hard 条数, style 条数)。元组比较即「先看硬伤，再看表达层」。"""
    hard = sum(1 for i in items if i.severity == SEVERITY_HARD)
    style = sum(1 for i in items if i.severity == SEVERITY_STYLE)
    return hard, style


def should_attempt_revision(
    items: list[QualityItem],
    *,
    max_items: int = 6,
    style_trigger: int = 3,
) -> tuple[bool, str]:
    """值不值得花一次 LLM 修订（纯函数）。返回 (是否修, 理由)。

    旧实现只看「有没有问题」，于是 1 条破折号也会调一次修订 —— 实测书 118 的
    9 章里 4 次属于这种（~25 秒/次，且其中八成没有带来改善）。
    """
    if not items:
        return False, "no-issue"
    hard, style = severity_rank(items)
    if hard > 0:
        return True, "hard"
    if len(items) > max_items:
        return False, "too-many"
    if style >= style_trigger:
        return True, "style-batch"
    return False, "below-threshold"


def accept_revision(
    *,
    cand_items: list[QualityItem],
    cur_items: list[QualityItem],
    cand_template_count: int = 0,
    cur_template_count: int = 0,
    cand_length_distance: int = 0,
    cur_length_distance: int = 0,
) -> tuple[bool, str]:
    """修订验收（纯函数）：候选稿是否比现稿更好。返回 (是否接受, 理由)。

    判据（2026-11-08 修订，避免「字数修好、文字变差」）：
    - 硬伤更少且表达层不增加 → 接受；
    - 硬伤更少但表达层变多/模板词回退 → 拒绝并标人工复核，不拿字数换文字质感；
    - 硬伤相同、字数仍越界 → 仅当净向区间靠近且没有新增硬伤、表达层或模板词才接受；
    - 其余硬伤相同 → 表达层更少 且 未引入新模板词 → 接受；
    - 硬伤变多 → 拒绝；
    - 两项都没变 → 拒绝（无改善，别再花下一次调用）。
    """
    hard_c, style_c = severity_rank(cand_items)
    hard_u, style_u = severity_rank(cur_items)
    if hard_c < hard_u:
        if style_c > style_u or cand_template_count > cur_template_count:
            return False, "hard-improved-style-regressed"
        return True, "hard-improved"
    if hard_c > hard_u:
        return False, "hard-regressed"
    cur_hard_codes = {item.code for item in cur_items if item.severity == SEVERITY_HARD}
    cand_hard_codes = {item.code for item in cand_items if item.severity == SEVERITY_HARD}
    if (
        "length" in cur_hard_codes
        and "length" in cand_hard_codes
        and cand_hard_codes <= cur_hard_codes
        and 0 < cand_length_distance < cur_length_distance
        and style_c <= style_u
        and cand_template_count <= cur_template_count
    ):
        return True, "length-closer"
    if style_c < style_u and cand_template_count <= cur_template_count:
        return True, "style-improved"
    if style_c < style_u:
        return False, "template-regressed"
    return False, "no-improvement"


def soft_warnings(metrics: dict) -> list[str]:
    """风格性指标的软性提示（不判失败，供作者/风格模板参考）。"""
    warns: list[str] = []
    for rule in SOFT_RULES:
        value = float(metrics[rule.key])
        if not _rule_passes(value, rule):
            warns.append(f"{rule.label}={metrics[rule.key]}（参考 {_limit_text(rule)}）")
    return warns
