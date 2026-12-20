"""章节交付契约：把「这一章要交什么」变成一份**显式清单**（零 LLM）。

## 为什么要有这个东西

2026-09-23 审计发现，跑偏治理的真实问题不是「缺检测」，而是**清单没被写下来**：
- 有「告诉了写手却不检查」的：章末钩子（节拍卡要求 `ending_hook`，没人验）、
  禁止提前（只注入提示词）、出场纪律（写前过滤、写后不问）、视角（`story.perspective`
  **从来没进过提示词**）；
- 有「检查了却没告诉写手」的：模板词零容差、伏笔 seed 必须字面出现、主角名必须出现、
  章纲事件覆盖率 ≥60%、字数 ±200 的实测口径；
- 同一个概念还有两个来源：主角名（圣经 `protagonist.name` vs 蓝图 `characters_state[0]`）、
  本章剧情（`stories.plots` 的节点 vs 蓝图 `chapters[].story`）、伏笔（圣经 `foreshadowing_plan`
  vs 蓝图 `foreshadowing`）。

契约把上面这些**统一成一份对象**，三处共用：
1. 注入写手提示词（当作交付清单，让初稿就照着写）；
2. 写后逐条核对（`check_contract`，Tier A 全零成本）；
3. 驱动修复路由（`chapter_repair`：哪条没达标 → 用最省的手段补哪条）。

严重度沿用 `chapter_quality` 的两档语义：
- **hard**：客观、无歧义、值得花一次 LLM 修复（字数区间、主角规范名）；
- **style**：启发式信号（章纲事件和伏笔描述的词面覆盖、钩子是否落在计划上、应出场人物是否缺席、禁止提前可疑、
  视角人称、机械 AI 指纹）—— 只报告 + 交给语义检查复核，不单独触发修复。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from app.services.chapter_text import count_draft_words
from app.services.style_constraint_schema import parse_constraint

SEVERITY_HARD = "hard"
SEVERITY_STYLE = "style"
WORD_GATE_TOLERANCE_RATIO = 0.02

# 章纲事件覆盖阈值：与 blueprint_service._consistency 的历史口径保持一致（句子级 3-gram 命中率）
STORY_COVERAGE_MIN = 0.6

# 「禁止提前」的揭示性词：机械层只找「实体 + 揭示词」同句共现这种**可疑信号**，
# 不做硬判定 —— 提到某个人物不等于揭他的底，最终由语义检查复核。
_REVEAL_WORDS = ("就是", "其实是", "原来是", "真相", "幕后", "主使", "凶手", "真凶",
                 "叛徒", "内鬼", "身份", "其实并", "早已", "才是")

_QUOTE_CHARS = "「」“”‘’\"'"


@dataclass(frozen=True)
class ContractItem:
    """一条交付要求。requirement 是给人/模型看的原话，check 是机械判据的标识。"""
    id: str
    kind: str          # delivery | fact | style
    severity: str
    source: str        # 出处（人类可读）：「蓝图·第7章章纲」/「圣经·禁止提前 2」
    requirement: str
    check: str
    params: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ContractResult:
    item_id: str
    severity: str
    ok: bool
    detail: str
    source: str = ""


@dataclass(frozen=True)
class ChapterContract:
    story_id: int
    chapter_number: int
    target_words: int | None
    items: tuple[ContractItem, ...]

    def with_items(self, extra: list[ContractItem]) -> "ChapterContract":
        known = {i.id for i in self.items}
        return replace(self, items=self.items + tuple(i for i in extra if i.id not in known))

    def by_id(self, item_id: str) -> ContractItem | None:
        for i in self.items:
            if i.id == item_id:
                return i
        return None

    @property
    def hard_items(self) -> tuple[ContractItem, ...]:
        return tuple(i for i in self.items if i.severity == SEVERITY_HARD)


# ─── 低层判据（与 blueprint_service._consistency 共用同一套实现） ───────────

def seed_hit(body: str, seed: str) -> bool:
    """伏笔描述的词面线索是否出现在正文（不能证明语义落实）。"""
    for i in range(0, max(1, len(seed) - 2)):
        gram = seed[i:i + 3]
        if len(gram) >= 2 and gram in body:
            return True
    return False


def coverage_ratio(story: str, body: str) -> float:
    """章纲要点的词面线索命中率；改写后只要有分散线索也可命中。"""
    story = re.sub(r"^(?:铺垫与钩子|核心事件|反转|转折|高潮)[：:]\s*", "", story.strip())
    sentences = [s for s in re.split(r"[，。！？；、\n]", story) if len(s.strip()) >= 3]
    if not sentences:
        return 1.0
    def _hit(sentence: str) -> bool:
        if any(sentence[i:i + 3] in body for i in range(len(sentence) - 2)):
            return True
        # 同义叙述常把「明日车票」拆为「车票……日期写着明日」。
        # 两处相隔的双字线索仅作词面信号，不能据此证明事件语义成立。
        offsets = [i for i in range(len(sentence) - 1) if sentence[i:i + 2] in body]
        return bool(offsets and offsets[-1] - offsets[0] >= 3)

    hit = sum(_hit(s.strip()) for s in sentences)
    return hit / len(sentences)


def name_present(body: str, keys: list[str]) -> bool:
    return any(k and k in body for k in keys)


def _plain(text: str) -> str:
    raw = text or ""
    raw = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    raw = re.sub(r"</p\s*>", "\n\n", raw, flags=re.IGNORECASE)
    return re.sub(r"<[^>]+>", "", raw)


def _word_count(text: str) -> int:
    return count_draft_words(text)


def word_range_bounds(target_words: int) -> tuple[int, int]:
    """交付契约与写入前校验共用同一目标字数区间。"""
    return target_words - 200, target_words + 200


def word_gate_bounds(target_words: int) -> tuple[int, int]:
    """允许 2% 工程容差，避免只差几字就整章拒写；展示区间仍用精确区间。"""
    lo, hi = word_range_bounds(target_words)
    slack = max(1, int(target_words * WORD_GATE_TOLERANCE_RATIO))
    return lo - slack, hi + slack


def extract_beat_field(beats_text: str, label: str) -> str:
    """从节拍卡渲染文本里取一个字段（如「- 章末钩子：…」）。取不到返回空串。"""
    m = re.search(
        rf"^\s*(?:[-*•]\s*)?{re.escape(label)}[：:]\s*(.+)$",
        beats_text or "",
        re.MULTILINE,
    )
    return m.group(1).strip() if m else ""


def _chapter_node(bp: dict, chapter_number: int) -> dict:
    """取该章的章纲节点（契约形态：long 取 acts[].volumes[].chapters）。"""
    from app.services.blueprint_service._schema import _contract_chapters

    length_type = (bp or {}).get("length_type") or "long"
    for act in (bp or {}).get("acts") or []:
        if not isinstance(act, dict):
            continue
        for c in _contract_chapters(act, length_type):
            if isinstance(c, dict) and c.get("number") == chapter_number:
                return c
    return {}


def key_chapter_numbers(bp: dict | None) -> frozenset[int]:
    """关键章 = 每卷的首章与末章（零 LLM，纯蓝图数据）。

    为什么是这两个位置：卷首章要立住新阶段的目标与人物，卷末章要收束本卷并留钩子，
    写偏了后面整卷都建在错的地基上。语义检查（Tier B，最贵的一环）优先覆盖这里，
    而不是按章号取模（旧实现 `% 5`，与风险无关）。
    取不到卷结构时返回空集合 —— 调用方退回「其余判据 + 报告态」，不会因此漏检硬伤。
    """

    def _nums(chapters: object) -> list[int]:
        return [
            c["number"]
            for c in (chapters or [])
            if isinstance(c, dict) and isinstance(c.get("number"), int)
        ]

    out: set[int] = set()
    for act in (bp or {}).get("acts") or []:
        if not isinstance(act, dict):
            continue
        volumes = [v for v in (act.get("volumes") or []) if isinstance(v, dict)]
        groups = [v.get("chapters") for v in volumes] if volumes else [act.get("chapters")]
        for chapters in groups:
            nums = _nums(chapters)
            if nums:
                out.add(min(nums))
                out.add(max(nums))
    return frozenset(out)


# ─── 构建 ────────────────────────────────────────────────────────────────

def build_chapter_contract(
    *,
    story_id: int,
    chapter_number: int,
    bp: dict | None,
    bible: dict | None,
    story=None,
    target_words: int | None = None,
    beats_text: str = "",
    canon=None,
    style_template_active: bool | None = None,
) -> ChapterContract:
    """从蓝图/圣经/作品行派生本章交付清单（零 LLM，纯数据）。

    `beats_text` 可选：节拍卡在第 1 步才生成，拿到后可用 `with_beats` 追加钩子项。
    """
    bp = bp or {}
    bible = bible or {}
    items: list[ContractItem] = []

    # 1) 字数（hard）
    if target_words:
        lo, hi = word_range_bounds(target_words)
        items.append(ContractItem(
            id="length", kind="delivery", severity=SEVERITY_HARD,
            source="作品圣经·每章字数" if (bible.get("word_count")) else "蓝图 spec",
            requirement=f"{lo}~{hi} 字",
            check="word_range",
            params={
                "lo": lo, "hi": hi,
                "gate_lo": word_gate_bounds(target_words)[0],
                "gate_hi": word_gate_bounds(target_words)[1],
            },
        ))

    node = _chapter_node(bp, chapter_number)

    # 2) 章纲核心事件（style）：词面覆盖不能判断否定和因果，不能触发昂贵的硬伤修订。
    story_text = str(node.get("story") or "").strip() or str(node.get("summary") or "").strip()
    if len(story_text) >= 6:
        items.append(ContractItem(
            id="story_event", kind="delivery", severity=SEVERITY_STYLE,
            source=f"蓝图·第{chapter_number}章章纲",
            requirement=story_text,
            check="story_coverage", params={"story": story_text, "min": STORY_COVERAGE_MIN},
        ))

    # 3) 伏笔埋/收（style）：seed 常是一句描述而非正文必用原词，词面未命中
    # 不能证明未落实。QA 130 第 4 章实际写出时钟停摆与时间异常，却被误判
    # 为硬伤并触发昂贵修订；保留为待复核信号，不能独立驱动硬性修复。
    plans: list[dict] = []
    for f in (bp.get("foreshadowing") or []):
        if isinstance(f, dict) and f.get("seed"):
            plans.append({"seed": str(f["seed"]), "setup": f.get("setup_chapter"),
                          "payoff": f.get("payoff_chapter"), "status": str(f.get("status") or "")})
    for f in (bible.get("foreshadowing_plan") or []):
        if isinstance(f, dict) and f.get("seed"):
            seed = str(f["seed"])
            if not any(p["seed"][:8] == seed[:8] for p in plans):
                plans.append({"seed": seed, "setup": f.get("setup_chapter"),
                              "payoff": f.get("payoff_chapter"), "status": ""})
    for idx, p in enumerate(plans):
        if p["setup"] == chapter_number:
            items.append(ContractItem(
                id=f"foreshadow_setup_{idx}", kind="delivery", severity=SEVERITY_STYLE,
                source="伏笔账本", requirement=f"埋设伏笔：{p['seed']}",
                check="seed_present", params={"seed": p["seed"]},
            ))
        if p["payoff"] == chapter_number and p["status"] != "resolved":
            items.append(ContractItem(
                id=f"foreshadow_payoff_{idx}", kind="delivery", severity=SEVERITY_STYLE,
                source="伏笔账本", requirement=f"回收伏笔：{p['seed']}",
                check="seed_present", params={"seed": p["seed"]},
            ))

    # 4) 主角规范名（hard）：名字以圣经为准，别名集合来自蓝图 aliases
    hero = str((bible.get("protagonist") or {}).get("name") or "").strip()
    names = [c.get("name") for c in (bp.get("characters_state") or []) if isinstance(c, dict)]
    if not hero and names:
        hero = str(names[0] or "").strip()
    aliases = (bp.get("aliases") or {}).get(hero) or []
    keys = [hero] + [str(a).strip() for a in aliases if str(a).strip()]
    if hero:
        first_person = _pov_person(getattr(story, "perspective", "") or "") == "first"
        items.append(ContractItem(
            id="hero_name", kind="delivery", severity=SEVERITY_HARD,
            source="故事圣经·主角卡",
            requirement=(f"角色提到主角时用规范名「{hero}」；第一人称叙述不必自报姓名" if first_person else
                         f"主角必须用规范名「{hero}」" + (f"（别名 {'、'.join(keys[1:])} 也算）" if len(keys) > 1 else "")),
            check="name_present",
            # registered：本章所有登记角色名。修复路由用它做**排除名单** —— 只有当正文里
            # 「某个反复出现、但不是任何登记角色名」的串与主角名仅一字之差时，才敢零成本替换
            # （否则会把另一个真角色的名字改成主角名）。
            params={"keys": keys, "hero": hero, "registered": [str(n) for n in names if n],
                    **({"allow_unnamed_narrator": True} if first_person else {})},
        ))

    # 4b) 设定里的亲属/角色名（hard）：计划写「姐姐林岚」，正文不能叫「顾湘」
    from app.services.canon_names import build_canon_snapshot

    canon = canon or build_canon_snapshot(bp, bible)
    registered_names = [str(n) for n in names if n] + list(canon.names)
    for index, (role, expected) in enumerate(canon.roles.items()):
        items.append(ContractItem(
            id=f"canon_role_{index}", kind="delivery", severity=SEVERITY_HARD,
            source="设定·人物关系",
            requirement=f"{role}必须叫「{expected}」，不得改名",
            check="role_name_present",
            params={
                "role": role, "expected": expected,
                "registered": registered_names,
                "aliases": {name: list(values) for name, values in canon.aliases.items()},
            },
        ))

    # 5) 视角（style）：只有明确写了第一/第三人称才判，认不出一律跳过
    person = _pov_person(getattr(story, "perspective", "") or "")
    if person:
        items.append(ContractItem(
            id="pov", kind="style", severity=SEVERITY_STYLE,
            source="作品设定·视角",
            requirement="第一人称（我）叙述" if person == "first" else "第三人称叙述（对白外不用「我」）",
            check="pov_person", params={"person": person},
        ))

    # 5b) 文风包参数（style）：建书时已经把用户选中的包快照进 style_constraint。
    # 这里把其中能机械验收的项并入同一份交付清单，写手先看到、写后再核对。
    constraint: dict = {}
    # 已选文风模板时，模板正文是主文风指令；但旧建书包的参数仍作为参考项保留。
    # 两套风格可能冲突，因此这些项只做 style 级提示，不自动修稿、不阻断落库。
    if style_template_active is None:
        style_template_active = bool(getattr(story, "style_template_id", None))
    if getattr(story, "style_constraint", ""):
        constraint = parse_constraint(story.style_constraint)
    style_name = str(constraint.get("tone") or constraint.get("style_pack_id") or "作品文风")
    params = constraint.get("params") or {}
    if isinstance(params, dict):
        from app.services.style_families import resolve_voice_vector

        # 与写作 prompt/评分同一口径：包 params 覆盖家族向量后的唯一数值源。
        vector = resolve_voice_vector(
            str(constraint.get("style_pack_id") or ""), params, constraint.get("voice_vector"),
        )
        dialogue = vector.get("dialogue_ratio")
        if isinstance(dialogue, (list, tuple)) and len(dialogue) == 2:
            lo, hi = float(dialogue[0]), float(dialogue[1])
            items.append(ContractItem(
                id="style_dialogue_ratio", kind="style_pack", severity=SEVERITY_STYLE,
                source=f"文风包·{style_name}",
                requirement=f"对话占比 {lo:.0%}~{hi:.0%}",
                check="dialogue_ratio_range", params={"lo": lo, "hi": hi},
            ))
        para_max = params.get("para_max_chars")
        if isinstance(para_max, (int, float)) and para_max > 0:
            items.append(ContractItem(
                id="style_para_max", kind="style_pack", severity=SEVERITY_STYLE,
                source=f"文风包·{style_name}",
                requirement=f"每段不超过 {int(para_max)} 字",
                check="paragraph_max_chars", params={"max": int(para_max)},
            ))
        sentence_max = params.get("sentence_max_chars")
        if isinstance(sentence_max, (int, float)) and sentence_max > 0:
            items.append(ContractItem(
                id="style_sentence_max", kind="style_pack", severity=SEVERITY_STYLE,
                source=f"文风包·{style_name}",
                requirement=f"单句不超过 {int(sentence_max)} 字",
                check="sentence_max_chars", params={"max": int(sentence_max)},
            ))
        if params.get("opening_type") == "conflict_dialogue":
            items.append(ContractItem(
                id="style_opening_dialogue", kind="style_pack", severity=SEVERITY_STYLE,
                source=f"文风包·{style_name}",
                requirement="开篇 120 字内直接出现冲突性对话",
                check="opening_dialogue", params={"chars": 120},
            ))
        if params.get("ending_type") == "hook_dialogue":
            items.append(ContractItem(
                id="style_ending_dialogue", kind="style_pack", severity=SEVERITY_STYLE,
                source=f"文风包·{style_name}",
                requirement="结尾 240 字内用钩子式对话收束",
                check="ending_dialogue", params={"chars": 240},
            ))

    # 6) 禁止提前（style）：只在「本章还在禁令覆盖范围内」时列，且只报可疑信号
    forbidden = [str(f).strip() for f in (bp.get("progress") or {}).get("forbidden") or [] if str(f).strip()]
    forbidden += [str(f).strip() for f in (bible.get("forbidden") or []) if str(f).strip()]
    scoped = []
    known_entities = [str(n) for n in names if n] + ([hero] if hero else [])
    for f in dict.fromkeys(forbidden):
        scope = _forbidden_scope(f)
        if scope is not None and chapter_number >= scope:
            continue  # 禁令已过期（写到这里可以揭了）
        scoped.append(f)
    if scoped:
        items.append(ContractItem(
            id="forbidden", kind="fact", severity=SEVERITY_STYLE,
            source="蓝图·禁止提前",
            requirement="；".join(scoped[:4]),
            check="forbidden_signal",
            params={"items": scoped[:4], "entities": known_entities[:20]},
        ))

    # 7) 本章应出场（style）：章纲文本里点到、且档案里有的角色
    cast = [n for n in known_entities if n and n != hero and n in story_text]
    if cast:
        items.append(ContractItem(
            id="cast", kind="delivery", severity=SEVERITY_STYLE,
            source=f"蓝图·第{chapter_number}章章纲",
            requirement="本章应出场：" + "、".join(cast[:6]),
            check="cast_present", params={"names": cast[:6]},
        ))

    contract = ChapterContract(
        story_id=story_id, chapter_number=chapter_number,
        target_words=target_words, items=tuple(items),
    )
    if beats_text:
        contract = contract.with_beats(beats_text)
    return contract


def _pov_person(perspective: str) -> str | None:
    text = (perspective or "").strip()
    if "第一" in text or text.lower() in ("first", "first_person"):
        return "first"
    if "第三" in text or text.lower() in ("third", "third_person"):
        return "third"
    return None


def _forbidden_scope(text: str) -> int | None:
    """从「第9章前不得揭晓…」里解析出禁令覆盖到第几章（解析不到返回 None = 全程有效）。"""
    m = re.search(r"第\s*(\d+)\s*章\s*(?:前|之前)", text or "")
    if m:
        return int(m.group(1))
    return None


def with_beats(contract: ChapterContract, beats_text: str) -> ChapterContract:
    """节拍卡就绪后追加「章末钩子」项（style）——节拍卡在第 1 步才生成。"""
    hook = extract_beat_field(beats_text, "章末钩子")
    if len(hook) < 6:
        return contract
    return contract.with_items([ContractItem(
        id="hook", kind="delivery", severity=SEVERITY_STYLE,
        source="本章节拍卡·章末钩子",
        requirement=f"章末钩子落到计划点：{hook[:80]}",
        check="hook_present", params={"hook": hook[:120]},
    )])


# 兼容：ChapterContract 上的便捷方法（dataclass 里定义需要前向引用，这里补挂）
ChapterContract.with_beats = with_beats  # type: ignore[attr-defined]


# ─── 渲染给写手：交付清单 ─────────────────────────────────────────────────

_WRITER_ORDER = ("length", "story_event", "foreshadow_setup", "foreshadow_payoff",
                 "hero_name", "pov", "hook", "cast", "forbidden")


def render_for_writer(contract: ChapterContract) -> str:
    """给写手的交付清单（写完会逐条核对）。空的项不出现，避免噪音。"""
    lines: list[str] = []
    for item in contract.items:
        if item.kind == "style" and item.check == "pov_person":
            lines.append(f"- 视角：{item.requirement}")
        elif item.kind == "style_pack":
            lines.append(f"- 文风包：{item.requirement}")
        elif item.id == "length":
            lines.append(f"- 字数：{item.requirement}（硬要求）")
        elif item.id == "story_event":
            lines.append(f"- 本章核心事件（必须写出）：{item.requirement}")
        elif item.check == "seed_present":
            lines.append(f"- {item.requirement}")
        elif item.id == "hero_name":
            lines.append(f"- {item.requirement}，且正文里必须出现")
        elif item.check == "role_name_present":
            lines.append(f"- {item.requirement}")
        elif item.id == "hook":
            lines.append(f"- {item.requirement}")
        elif item.id == "cast":
            lines.append(f"- {item.requirement}")
        elif item.id == "forbidden":
            lines.append(f"- 禁止提前（本章不得揭晓）：{item.requirement}")
    if not lines:
        return ""
    return (
        "【本章交付清单（写完后会逐条机械核对，请逐条落实）】\n"
        + "\n".join(lines)
    )


# ─── 写后核对（Tier A：全部零 LLM） ──────────────────────────────────────

def check_contract(body: str, contract: ChapterContract) -> list[ContractResult]:
    """逐条核对（零 LLM）。返回所有条目的结果（含通过的，便于汇总展示）。"""
    text = _plain(body)
    compact = re.sub(r"\s", "", text)
    results: list[ContractResult] = []
    for item in contract.items:
        # 字数直接核对保存形态，不能先剥标签再转HTML，避免 &amp; 被二次转义。
        ok, detail = _check_item(item, body if item.check == "word_range" else text, compact)
        results.append(ContractResult(
            item_id=item.id, severity=item.severity, ok=ok, detail=detail, source=item.source,
        ))
    return results


def _check_item(item: ContractItem, text: str, compact: str) -> tuple[bool, str]:
    p = item.params
    if item.check == "word_range":
        n = _word_count(text)
        lo, hi = int(p["lo"]), int(p["hi"])
        gate_lo = int(p.get("gate_lo", lo))
        gate_hi = int(p.get("gate_hi", hi))
        return (
            gate_lo <= n <= gate_hi,
            f"字数={n}，要求 {lo}~{hi}（工程容差 {gate_lo}~{gate_hi}）",
        )
    if item.check == "story_coverage":
        ratio = coverage_ratio(str(p["story"]), text)
        return ratio >= float(p["min"]), (
            f"章纲核心事件「{str(p['story'])[:40]}」的词面线索覆盖率 {ratio:.0%}"
            f"（参考阈值 ≥{p['min']:.0%}；仅为词面信号，不能证明情节缺失，需读正文复核）"
        )
    if item.check == "seed_present":
        return seed_hit(text, str(p["seed"])), (
            f"伏笔「{str(p['seed'])[:24]}」未见词面线索"
            "（仅提示复核，不能证明未埋设或未回收）"
        )
    if item.check == "name_present":
        keys = [str(k) for k in p.get("keys") or []]
        hero = str(p.get("hero") or "")
        ok = name_present(text, keys)
        if not ok and p.get("allow_unnamed_narrator"):
            return True, f"第一人称叙述未自报姓名；规范名仍为「{hero}」"
        return ok, (
            f"正文已出现主角规范名「{hero}」" if ok
            else f"正文未出现主角规范名「{hero}」（含别名）"
        )
    if item.check == "role_name_present":
        from app.services.canon_names import role_name_mismatches

        role = str(p.get("role") or "")
        expected = str(p.get("expected") or "")
        mismatches = role_name_mismatches(
            text, {role: expected}, set(p.get("registered") or []),
            {name: set(values) for name, values in (p.get("aliases") or {}).items()},
        )
        if not mismatches:
            return True, f"{role}使用规范名「{expected}」"
        written = "、".join(sorted({m["written"] for m in mismatches}))
        return False, f"{role}被写成「{written}」，设定为「{expected}」"
    if item.check == "pov_person":
        person = p["person"]
        outside = _dialogue_stripped(text)
        rate = outside.count("我") * 1000 / max(len(re.sub(r"\s", "", outside)), 1)
        if person == "first":
            return rate >= 1.0, f"第一人称叙述里「我」出现频率过低（{rate:.1f}/千字）"
        return rate <= 12.0, f"第三人称叙述里对白外出现较多「我」（{rate:.1f}/千字，上限 12）"
    if item.check == "dialogue_ratio_range":
        ratio = _dialogue_ratio(text)
        lo, hi = float(p["lo"]), float(p["hi"])
        return lo <= ratio <= hi, f"对话占比 {ratio:.1%}，要求 {lo:.0%}~{hi:.0%}"
    if item.check == "paragraph_max_chars":
        longest = _max_paragraph_chars(text)
        limit = int(p["max"])
        return longest <= limit, f"最长段落 {longest} 字，要求 ≤{limit}"
    if item.check == "sentence_max_chars":
        longest = _max_sentence_chars(text)
        limit = int(p["max"])
        return longest <= limit, f"最长单句 {longest} 字，要求 ≤{limit}"
    if item.check == "opening_dialogue":
        chars = int(p.get("chars") or 120)
        ok = bool(_DIALOGUE_PATTERN.search(text[:chars]))
        return ok, f"开篇前 {chars} 字未出现对话"
    if item.check == "ending_dialogue":
        chars = int(p.get("chars") or 240)
        ok = bool(_DIALOGUE_PATTERN.search(text[-chars:]))
        return ok, f"结尾后 {chars} 字未出现钩子式对话"
    if item.check == "hook_present":
        hook = str(p["hook"])
        tail = _last_sentences(text, 3)
        hit = any(hook[i:i + 3] in tail for i in range(0, max(1, len(hook) - 2)))
        return hit, f"章末钩子「{hook[:40]}」未落在正文结尾"
    if item.check == "cast_present":
        names = [str(n) for n in p.get("names") or []]
        missing = [n for n in names if n not in text]
        return not missing, "章纲点到但本章未出场：" + "、".join(missing)
    if item.check == "forbidden_signal":
        hits = _forbidden_hits(text, p.get("items") or [], p.get("entities") or [])
        return not hits, "禁止提前可疑：" + "；".join(hits[:2])
    return True, ""


# 与 quality_metrics 的对话统计同口径：全角弯引号 / 直角引号 / 双直角引号 / 半角双引号
_DIALOGUE_PATTERN = re.compile(r"“[^”\n]*”|「[^」\n]*」|『[^』\n]*』|\"[^\"\n]*\"")


def _dialogue_stripped(text: str) -> str:
    """去掉引号内对白（按同种成对引号剥离，防止段内单引号翻转配对把叙述删成对白）。"""
    return _DIALOGUE_PATTERN.sub("", text)


def _dialogue_ratio(text: str) -> float:
    """复用唯一指标源 quality_metrics 的对话占比口径（不含引号本身）。"""
    from app.services.quality_metrics import analyze_text

    return float(analyze_text(text).get("dialogue_ratio") or 0.0)


def _max_paragraph_chars(text: str) -> int:
    paragraphs = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    return max((len(re.sub(r"\s", "", p)) for p in paragraphs), default=0)


def _max_sentence_chars(text: str) -> int:
    sentences = [s.strip() for s in re.split(r"[。！？…]+", text) if s.strip()]
    return max((len(re.sub(r"\s", "", s)) for s in sentences), default=0)


def _last_sentences(text: str, n: int) -> str:
    sentences = [s for s in re.split(r"[。！？…]", text) if s.strip()]
    return "。".join(sentences[-n:])


def _forbidden_hits(text: str, items: list, entities: list) -> list[str]:
    """禁止提前的可疑信号：同一句里出现「档案里有的实体 + 揭示性词」。

    刻意只做信号（severity=style）：提到某个人物不等于揭他的底，
    硬判定会误伤，交语义检查复核。
    """
    hits: list[str] = []
    if not entities:
        return hits
    for sentence in re.split(r"[。！？\n]", text):
        if not sentence.strip():
            continue
        if not any(w in sentence for w in _REVEAL_WORDS):
            continue
        for name in entities:
            if name and name in sentence:
                hits.append(f"「{name}」在「{sentence.strip()[:30]}」里和揭示性表述同句")
                break
        if len(hits) >= 3:
            break
    return hits


# ─── 汇总（给流水线/UI/修复路由共用） ────────────────────────────────────

def summarize(results: list[ContractResult]) -> dict:
    """把逐条结果汇总成一句话 + 分类清单（未达标项）。"""
    failed = [r for r in results if not r.ok]
    hard = [r for r in failed if r.severity == SEVERITY_HARD]
    style = [r for r in failed if r.severity == SEVERITY_STYLE]
    return {
        "ok": not failed,
        "total": len(results),
        "failed": [
            {"item_id": r.item_id, "severity": r.severity, "detail": r.detail, "source": r.source}
            for r in failed
        ],
        "hard_failed": [r.item_id for r in hard],
        "style_failed": [r.item_id for r in style],
        "line": "；".join(r.detail for r in failed[:3]),
    }
