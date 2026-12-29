"""剧本质量门：shuohao-skills 确定性校验的 Python 移植（剧本写作用）。

骨架门（skeleton）：角色三档上限 / 主场景上限 / 爽点间隔与真空 / 大爆点不压最后一集。
分集门（episodes）：三栏齐全 / 叙述体无对白引号 / 引用完整 / 三人同框拆解 / 生成难点预警 / 无失业角色与空转场景。
剧本门（episode text）：时长折算（台词 4.5 字/秒 + 动作节拍 2.5 秒/拍，±15%）/ 单句台词 ≤ 35 字 / 每场至少一个动作节拍 / 开场 3 拍内落台词。

原创剧本没有「砍线合人」，adaptation 只要求 core 非空；改编流程仍可复用同套门。
"""
from __future__ import annotations

import math
import re

# ── 阈值与参数（对应他 novel-outline / novel-script 的默认值） ──

DEFAULT_THRESHOLDS = {
    "max_leads": 5,
    "max_support": 10,
    "max_functional": 10,
    "max_beat_gap": 3,
}

DURATION_PARAMS = {
    "chars_per_second": 4.5,   # 中文口语偏快档
    "action_seconds": 2.5,     # 每个动作节拍估时
    "tolerance": 0.15,         # 时长容差 ±15%
    "max_line_chars": 35,      # 单句台词上限
}


def duration_targets(seconds: float) -> tuple[int, int]:
    """Dialogue characters and action beats using the validator's timing model."""
    actions = max(1, round(seconds * 0.4 / DURATION_PARAMS["action_seconds"]))
    dialogue = max(1, round(
        max(0, seconds - actions * DURATION_PARAMS["action_seconds"])
        * DURATION_PARAMS["chars_per_second"]
    ))
    return dialogue, actions

# 叙述体里不允许出现的对白引号（他 episode-pass 的越界判定）
DIALOGUE_QUOTES = ("「", "」", "『", "』", "“", "”")

# 生成难点关键词（与他 novel-outline.mjs 的检测词表完全一致）
WARNING_KEYWORDS = {
    "雨戏": re.compile(r"雨"),
    "肢体接触": re.compile(r"吻|拥抱|相拥|牵手|贴身|扭打|搂"),
    "人群": re.compile(r"人群|围观|众人|满堂|满座|集市|人山"),
    "手部特写": re.compile(r"手部|指尖|十指|特写.{0,4}手"),
}


def primary_scene_cap(episodes: int) -> int:
    """主场景上限随集数动态：4 + ⌈集数/10⌉，夹在 5–15。"""
    return min(max(4 + math.ceil(episodes / 10), 5), 15)


def _gate(name: str, ok: bool, detail: str = "") -> dict:
    return {"name": name, "ok": ok, "detail": detail}


# ── 骨架门 ─────────────────────────────────────────

def validate_skeleton(outline: dict) -> list[dict]:
    gates: list[dict] = []
    params = outline.get("params") or {}
    episodes = int(params.get("episodes") or 0)
    th = {**DEFAULT_THRESHOLDS, **(params.get("thresholds") or {})}

    core = ((outline.get("adaptation") or {}).get("core") or "").strip()
    gates.append(_gate("创作核心非空", bool(core), "adaptation.core 是全局剧眼，不能为空"))

    characters = outline.get("characters") or []
    leads = [c for c in characters if c.get("tier") == "lead"]
    supports = [c for c in characters if c.get("tier") == "support"]
    functionals = [c for c in characters if c.get("tier") == "functional"]
    gates.append(_gate(
        f"主角组 1–{th['max_leads']} 人", 1 <= len(leads) <= th["max_leads"],
        f"当前 {len(leads)} 人",
    ))
    gates.append(_gate(
        f"重要配角 ≤ {th['max_support']} 人", len(supports) <= th["max_support"],
        f"当前 {len(supports)} 人",
    ))
    gates.append(_gate(
        f"功能性角色 ≤ {th['max_functional']} 人", len(functionals) <= th["max_functional"],
        f"当前 {len(functionals)} 人",
    ))
    missing_arc = [c.get("name") for c in leads + supports if not (c.get("arc") or "").strip()]
    gates.append(_gate("lead/support 人物弧必填", not missing_arc, f"缺弧：{missing_arc}" if missing_arc else ""))

    scenes = outline.get("scenes") or []
    cap = primary_scene_cap(episodes)
    primaries = [s for s in scenes if s.get("primary")]
    gates.append(_gate(
        f"主场景 ≤ {cap}", len(primaries) <= cap, f"当前 {len(primaries)} 个",
    ))

    beats = outline.get("beats") or []
    majors = [b for b in beats if b.get("weight") == "major"]
    ep_nums = sorted({int(b.get("episode") or 0) for b in beats if b.get("episode")})
    if ep_nums and episodes:
        gaps_ok = True
        bad = ""
        prev = 1
        for ep in ep_nums:
            if ep - prev > th["max_beat_gap"]:
                gaps_ok = False
                bad = f"{prev}→{ep} 间隔超 {th['max_beat_gap']} 集"
                break
            prev = ep
        if ep_nums[-1] < episodes - th["max_beat_gap"] + 1 and ep_nums[-1] != episodes:
            # 结尾无真空：最后一个爽点离结尾不超过 max_beat_gap
            if episodes - ep_nums[-1] > th["max_beat_gap"]:
                gaps_ok = False
                bad = f"结尾 {ep_nums[-1]}→{episodes} 真空"
        gates.append(_gate(
            f"爽点间隔 ≤ {th['max_beat_gap']} 集且无真空", gaps_ok, bad,
        ))
    gates.append(_gate("至少一个大爆点", bool(majors), f"当前 {len(majors)} 个 major"))
    if majors and episodes:
        earliest_major = min(int(b.get("episode") or episodes) for b in majors)
        gates.append(_gate(
            "最早大爆点不压在最后一集", earliest_major < episodes,
            f"最早 major 在第 {earliest_major} 集",
        ))
    gates.append(_gate("第 1 集有钩子", 1 in ep_nums or any(
        bool((e or {}).get("hook")) for e in (outline.get("episodes") or [])[:1]
    ), "第 1 集必须挂住观众"))

    return gates


# ── 分集门 ─────────────────────────────────────────

def validate_episodes(outline: dict) -> list[dict]:
    gates: list[dict] = []
    params = outline.get("params") or {}
    episodes = int(params.get("episodes") or 0)
    eps = outline.get("episodes") or []

    gates.append(_gate(
        "分集数量与总集数一致", episodes > 0 and len(eps) == episodes,
        f"声明 {episodes} 集，实际 {len(eps)} 集",
    ))

    bad_triple: list[int] = []
    bad_quote: list[int] = []
    for e in eps:
        ep = e.get("ep") or 0
        for field in ("synopsis", "hook", "suspense"):
            if not str(e.get(field) or "").strip():
                bad_triple.append(ep)
                break
        text = "".join(str(e.get(f) or "") for f in ("synopsis", "hook", "suspense"))
        if any(q in text for q in DIALOGUE_QUOTES):
            bad_quote.append(ep)
    gates.append(_gate(
        "每集三栏齐全", not bad_triple, f"缺栏集数：{sorted(set(bad_triple))}" if bad_triple else "",
    ))
    gates.append(_gate(
        "梗概是叙述体，无对白引号", not bad_quote,
        f"含引号集数：{sorted(set(bad_quote))}" if bad_quote else "",
    ))

    char_ids = {c.get("id") for c in (outline.get("characters") or [])}
    scene_ids = {s.get("id") for s in (outline.get("scenes") or [])}
    bad_ref: list[int] = []
    no_crowd: list[int] = []
    for e in eps:
        ep = e.get("ep") or 0
        if not set(e.get("sceneIds") or []) <= scene_ids or not set(e.get("characterIds") or []) <= char_ids:
            bad_ref.append(ep)
        if len(e.get("characterIds") or []) >= 3 and not (e.get("crowdPlan") or "").strip():
            no_crowd.append(ep)
    gates.append(_gate(
        "场景/角色引用完整", not bad_ref, f"引用越界集数：{bad_ref}" if bad_ref else "",
    ))
    gates.append(_gate(
        "三人以上同框有拆解方案", not no_crowd, f"缺 crowdPlan：{no_crowd}" if no_crowd else "",
    ))

    used_chars: set[str] = set()
    used_scenes: set[str] = set()
    missing_warn: list[int] = []
    for e in eps:
        ep = e.get("ep") or 0
        used_chars.update(e.get("characterIds") or [])
        used_scenes.update(e.get("sceneIds") or [])
        synopsis = str(e.get("synopsis") or "")
        found = {k for k, rx in WARNING_KEYWORDS.items() if rx.search(synopsis)}
        declared = set(e.get("warnings") or [])
        if found - declared:
            missing_warn.append(ep)
    gates.append(_gate(
        "生成难点已进预警", not missing_warn, f"漏报集数：{missing_warn}" if missing_warn else "",
    ))
    gates.append(_gate(
        "无失业角色", used_chars == char_ids,
        f"未出场：{sorted(char_ids - used_chars)}" if char_ids - used_chars else "",
    ))
    gates.append(_gate(
        "无空转场景", used_scenes == scene_ids,
        f"未使用：{sorted(scene_ids - used_scenes)}" if scene_ids - used_scenes else "",
    ))

    return gates


def validate_outline(outline: dict) -> dict:
    gates = validate_skeleton(outline) + validate_episodes(outline)
    return {
        "passed": all(g["ok"] for g in gates),
        "gates": gates,
        "violations": [g for g in gates if not g["ok"]],
    }


def normalize_outline(outline: dict) -> dict:
    """生成后结构归一化 + 确定性自愈（能不用 LLM 修的都在这里修好）。

    1. episodes 截断到 params.episodes 并重编号；集数不足不补写（留给 LLM 重试）；
    2. 每集 sceneIds/characterIds 只保留已登记 id（引用越界直接过滤）；
    3. 清理未被任何集引用的角色/场景（失业角色、空转场景）；
    4. 生成难点漏报自动补进该集 warnings（与 validate_episodes 同套正则，宁可多报）；
    5. 爽点只保留 1..总集数 范围内的。
    """
    params = outline.get("params") or {}
    n = int(params.get("episodes") or 0)
    eps = outline.get("episodes") or []
    if n > 0 and len(eps) > n:
        eps = eps[:n]
    # adaptation.core（剧眼）为空时用剧名/前提兜底，避免为此整份重跑 LLM
    adapt = outline.setdefault("adaptation", {})
    if not isinstance(adapt, dict):
        adapt = outline["adaptation"] = {}
    if not str(adapt.get("core") or "").strip():
        adapt["core"] = (str(outline.get("source") or params.get("prompt") or "核心反转逆袭")[:60]).strip()

    for i, e in enumerate(eps, 1):
        e["ep"] = i
        # 三栏缺 hook/suspense 用相邻栏与梗概兜底（不是缺内容，只是模型没单列一栏）
        synopsis = str(e.get("synopsis") or "").strip()
        hook = str(e.get("hook") or "").strip()
        suspense = str(e.get("suspense") or "").strip()
        if not hook and suspense:
            e["hook"] = suspense
        elif not suspense and hook:
            e["suspense"] = hook
        if not str(e.get("suspense") or "").strip() and synopsis:
            e["suspense"] = "局势走向仍存变数"
        if not str(e.get("hook") or "").strip() and synopsis:
            e["hook"] = "下一步危机待解"
        # 梗概文本清除对话引号（仅影响梗概摘要展示，不改正文），满足叙述体约束
        for field in ("synopsis", "hook", "suspense"):
            val = str(e.get(field) or "")
            if any(q in val for q in DIALOGUE_QUOTES):
                e[field] = val.translate(str.maketrans("", "", "".join(DIALOGUE_QUOTES)))

    scene_ids = {s.get("id") for s in (outline.get("scenes") or [])}
    char_ids = {c.get("id") for c in (outline.get("characters") or [])}
    used_scenes: set[str] = set()
    used_chars: set[str] = set()
    for e in eps:
        e["sceneIds"] = [sid for sid in (e.get("sceneIds") or []) if sid in scene_ids]
        e["characterIds"] = [cid for cid in (e.get("characterIds") or []) if cid in char_ids]
        # 三人同框缺 crowdPlan 时给基础调度说明兜底，避免非内容缺失触发全量重试
        if len(e["characterIds"]) >= 3 and not str(e.get("crowdPlan") or "").strip():
            e["crowdPlan"] = "主角居中正面特写，对手与配角分左右两侧中景反应，台词交锋时切换正反打"
        used_scenes.update(e["sceneIds"])
        used_chars.update(e["characterIds"])
        synopsis = str(e.get("synopsis") or "")
        found = {k for k, rx in WARNING_KEYWORDS.items() if rx.search(synopsis)}
        declared = set(e.get("warnings") or [])
        if found - declared:
            e["warnings"] = sorted(declared | found)

    outline["scenes"] = [s for s in (outline.get("scenes") or []) if s.get("id") in used_scenes]
    outline["characters"] = [c for c in (outline.get("characters") or []) if c.get("id") in used_chars]
    # lead/support 人物弧漏填时按 role 兜底补齐（确定性修复，避免为此全量重跑一遍 LLM）
    for c in outline["characters"]:
        if c.get("tier") in ("lead", "support") and not (c.get("arc") or "").strip():
            c["arc"] = f"{c.get('role') or c.get('name') or '主角'}：从隐忍到反击、认清处境并掌握主动"
    if n > 0:
        outline["beats"] = [b for b in (outline.get("beats") or []) if 1 <= int(b.get("episode") or 0) <= n]
    outline["episodes"] = eps
    # 爽点间隔确定性自愈：若模型漏排某段导致间隔 >3 集或结尾真空，用该集梗概提炼一条 minor 爽点补齐
    th = {**DEFAULT_THRESHOLDS, **(params.get("thresholds") or {})}
    max_gap = int(th.get("max_beat_gap") or 3)
    if n > 0 and outline["beats"]:
        outline["beats"] = _fill_beat_gaps(outline["beats"], eps, n, max_gap)
    return outline


def _fill_beat_gaps(beats: list[dict], eps: list[dict], n: int, max_gap: int) -> list[dict]:
    eps_by_num = {int(e.get("ep") or i + 1): e for i, e in enumerate(eps)}
    existing = {int(b.get("episode")): b for b in beats if b.get("episode")}
    step = max(1, int(max_gap or 3))

    def add_ep(ep: int, tag: str) -> None:
        ep = max(1, min(n, ep))
        existing.setdefault(ep, {
            "id": f"B_AUTO_{ep}", "type": "推进", "weight": "minor",
            "episode": ep, "setup": tag,
            "payoff": (str((eps_by_num.get(ep) or {}).get("hook") or "局势出现新转折"))[:60],
        })

    # 起点真空：首个爽点集号 - 1 不得超过 step（对齐 validate_skeleton 中 prev 从 1 起算）
    if existing:
        add_ep(1, "开局危机")
        # 相邻差过大则在中点补一条，直到所有相邻间隔 <= step
        while True:
            nums = sorted(existing)
            bad_pair = next(((a, b) for a, b in zip(nums, nums[1:]) if b - a > step), None)
            if not bad_pair:
                break
            add_ep((bad_pair[0] + bad_pair[1]) // 2, "中段推进")
        # 结尾真空：最后一个爽点距离结尾 n 不得超过 step
        if n - max(existing) > step:
            add_ep(n, "收局推进")

    ordered = [existing[k] for k in sorted(existing)]
    used_ids: set[str] = set()
    for i, b in enumerate(ordered, 1):
        bid = str(b.get("id") or "")
        if not bid.startswith("B") or bid in used_ids:
            bid = f"B{i:02d}"
            while bid in used_ids:
                bid = f"B{len(used_ids) + 1:03d}"
        b["id"] = bid
        used_ids.add(bid)
    return ordered


# ── 剧本正文门（节拍流文本形态） ────────────────────

SCENE_RE = re.compile(r"^场\s*(\d+)")
LINE_RE = re.compile(r"^[^\s△场].{0,15}?[：:]")
ACTION_RE = re.compile(r"^△")

# 常见群演与身份代称：不作为「未登记具名角色」误报，更不阻断整集落库。
NON_REGISTERED_SPEAKER_EXACT = {
    "旁白", "画外音", "内心独白", "独白", "字幕", "音效", "众人", "大家", "所有人",
    "群演", "群众", "围观群众", "围观者", "路人", "宾客", "客人", "邻居", "众人甲",
    "OS", "VO", "O.S.", "V.O.", "os", "vo", "o.s.", "v.o.",
    "我", "你", "他", "她", "它",
}
# 身份称谓词（可单独出现，如「经理」「新郎」，也可带甲乙丙/数字/字母尾缀，如「宾客甲」「保安A」）
_ROLE_TITLES = (
    "宾客", "客人", "路人", "群众", "群演", "服务员", "侍应生", "侍者", "保安", "经理", "店长",
    "医生", "护士", "司机", "出租司机", "警察", "警官", "刑警", "律师", "法官", "记者",
    "秘书", "助理", "员工", "职员", "同事", "手下", "下属", "保镖", "打手", "前台",
    "快递员", "外卖员", "保洁", "保姆", "管家", "佣人", "护工", "老师", "教授", "校长",
    "学生", "家长", "家长甲", "村长", "村长夫人", "邻居", "大妈", "大爷", "大叔", "大婶",
    "老头", "老太太", "老人", "男人", "女人", "男子", "女子", "少年", "少女", "男孩", "女孩",
    "小男孩", "小女孩", "新郎", "新娘", "司仪", "主持人", "伴郎", "伴娘", "父亲", "母亲",
    "爸爸", "妈妈", "岳父", "岳母", "公公", "婆婆", "丈夫", "妻子", "前夫", "前妻",
    "总裁", "董事长", "老板", "老板娘", "总监", "主管", "队长", "领队", "导师", "学员",
    "选手", "嘉宾", "观众", "粉丝", "记者甲", "黑衣人", "蒙面人", "面具人", "神秘人",
)
_ROLE_PATTERN = re.compile(
    r"^(?:" + "|".join(re.escape(t) for t in sorted(set(_ROLE_TITLES), key=len, reverse=True)) + r")"
    r"(?:[甲乙丙丁戊己庚辛壬癸]|[0-9]{1,2}|[A-Za-z]|[一二三四五六七八九十]{1,2}人)?$"
)


def _is_extra_or_role(speaker: str) -> bool:
    name = speaker.strip()
    if not name:
        return True
    return name in NON_REGISTERED_SPEAKER_EXACT or bool(_ROLE_PATTERN.match(name))


def speaker_aliases(name: str) -> set[str]:
    """拆分角色卡名字中的括号标签，双向识别内外别名。

    例如「婆婆（王桂芬）」→ {婆婆, 王桂芬, 婆婆（王桂芬）}；
    「我（沈清霜）」→ {我, 沈清霜, 我（沈清霜）}。
    """
    raw = re.sub(r"\s+", "", str(name or ""))
    if not raw:
        return set()
    aliases = {raw}
    parts = re.split(r"[（(]", raw, maxsplit=1)
    head = parts[0].strip()
    if head:
        aliases.add(head)
    for m in re.finditer(r"[（(]([^）)]+)[）)]", raw):
        inner = m.group(1).strip()
        if inner:
            aliases.add(inner)
    # 去掉括号后的纯连写形态（少数模型写成「沈清霜沈小姐」时不强猜，仅标准两段）
    no_paren = re.sub(r"[（(][^）)]*[）)]", "", raw).strip()
    if no_paren:
        aliases.add(no_paren)
    return aliases


def _speaker_label(line: str) -> str:
    return re.split(r"[（(：:]", line, maxsplit=1)[0].strip()


def _split_overlong_dialogue(body: str, max_chars: int) -> list[str]:
    """把超长台词按标点优先切成 ≤max_chars 的小段，不丢字、不改字。"""
    chunks: list[str] = []
    rest = body
    while len(re.sub(r"\s+", "", rest)) > max_chars:
        # 取前 max_chars 字窗口，尽量在末尾标点处断开
        window = rest[:max_chars + 2]
        cut = max(
            (i + 1 for i, ch in enumerate(window) if i < max_chars and ch in "，。！？；、,.!?; "),
            default=max_chars,
        )
        piece = rest[:cut].strip()
        if not piece:
            cut = max_chars
            piece = rest[:cut].strip()
        if piece:
            chunks.append(piece)
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)
    return chunks


# 场次行末尾紧跟说话人台词（如「场 1 · 宴会厅 · 夜 · 内沈知微（冷笑）：…」）的拆分
_SCENE_DIALOGUE_JOIN_RE = re.compile(
    r"^(场\s*\d+[^\n：:]{0,60}?(?:[内外]景|[内外]))\s*"
    r"([^\s△：:（(]{1,6}(?:（[^）\n]{0,20}）)?[：:].*)$"
)


def _expand_scene_lines(text: str) -> list[str]:
    out: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        m = _SCENE_DIALOGUE_JOIN_RE.match(line)
        if m:
            out.extend([m.group(1).strip(), m.group(2).strip()])
        else:
            out.append(line)
    return out


def polish_episode_beats(text: str) -> str:
    """程序兜底清洗剧本正文（确定性、不丢剧情字）：

    1. 去 markdown 围栏与多余加粗；
    2. 场次行重编号为 1..N 连续（消除分段拼接处的跳号/重号）；
    3. 单句 >35 字台词按标点切分为多句并保留原说话人（避免超长句整集失败）；
    4. 纯对白引号行补「旁白：」、非格式散文行补「△」动作前缀（消除 unparseable 整集失败）。
    """
    cleaned_lines: list[str] = []
    scene_num = 0
    for raw in _expand_scene_lines(text):
        line = raw.strip().replace("**", "")
        if not line or line.startswith("```"):
            continue
        if SCENE_RE.match(line):
            scene_num += 1
            line = SCENE_RE.sub(f"场 {scene_num}", line, count=1)
            cleaned_lines.append(line)
            continue
        if ACTION_RE.match(line):
            cleaned_lines.append(line)
            continue
        if LINE_RE.match(line):
            m_colon = re.search(r"[：:]", line)
            prefix, body = line[: m_colon.end()], line[m_colon.end():].strip()
            for piece in _split_overlong_dialogue(body, DURATION_PARAMS["max_line_chars"]):
                cleaned_lines.append(f"{prefix}{piece}")
            continue
        # 非标准行：去掉首尾 markdown 井号与引号后归为动作/旁白，保证格式门可识别
        stripped = line.lstrip("#").strip()
        if stripped.startswith(("“", "「", '"')):
            cleaned_lines.append(f"旁白：{stripped.strip('“”\"「」『』')}")
        else:
            cleaned_lines.append(f"△{stripped}")
    return "\n".join(cleaned_lines)


def split_beats(text: str) -> list[tuple[str, str]]:
    """把剧本正文切成节拍：(kind, content)。kind ∈ scene/line/action/blank/other。"""
    beats: list[tuple[str, str]] = []
    for raw in _expand_scene_lines(text):
        line = raw.strip()
        if not line:
            continue
        if SCENE_RE.match(line):
            beats.append(("scene", line))
        elif ACTION_RE.match(line):
            beats.append(("action", line[1:].strip()))
        elif LINE_RE.match(line):
            beats.append(("line", line))
        else:
            beats.append(("other", line))
    return beats


def _line_chars(line: str) -> int:
    return len(re.sub(r"\s+", "", line))


def validate_episode_text(text: str, minutes_per_episode: int = 3, *, speakers: set[str] | None = None) -> dict:
    """按他的时长引擎折算剧本正文，返回质量报告。"""
    beats = split_beats(text)
    numbers = [SCENE_RE.match(line)[1].lstrip("0") for kind, line in beats if kind == "scene"]
    consecutive = bool(numbers) and beats[0][0] == "scene" and all(n == str(i) for i, n in enumerate(numbers, 1))
    lines = [b for b in beats if b[0] == "line"]
    actions = [b for b in beats if b[0] == "action"]

    # 台词只算冒号后的对白部分（说话人名不计入时长）
    def dialogue_chars(line: str) -> int:
        body = line.split("：", 1)[-1] if "：" in line else line.split(":", 1)[-1]
        return _line_chars(body)

    seconds = sum(dialogue_chars(c) / DURATION_PARAMS["chars_per_second"] for _, c in lines)
    seconds += len(actions) * DURATION_PARAMS["action_seconds"]
    seconds = round(seconds, 1)
    budget = minutes_per_episode * 60
    tol = DURATION_PARAMS["tolerance"]
    in_range = abs(seconds - budget) <= budget * tol

    overlong = [dialogue_chars(c) for _, c in lines if dialogue_chars(c) > DURATION_PARAMS["max_line_chars"]]

    # 每场至少一个动作节拍：相邻场次之间必须有 action 行
    current_scene = 1
    has_action = False
    pending = False
    missing_scenes: list[int] = []
    for kind, _ in beats:
        if kind == "scene":
            if pending:
                if not has_action:
                    missing_scenes.append(current_scene)
                current_scene += 1
            pending, has_action = True, False
        elif kind == "action":
            has_action = True
    if pending and not has_action:
        missing_scenes.append(current_scene)

    # 开场 3 拍内落台词（钩子前 3 拍的文本近似：前 3 个非场次节拍里有台词）
    first3 = [k for k, _ in beats[:6] if k != "scene"][:3]
    hook_ok = any(k == "line" for k in first3)
    unparsed = [content for kind, content in beats if kind == "other"]
    speaker_gates = []
    if speakers is not None:
        registered: set[str] = set()
        for name in speakers:
            registered |= speaker_aliases(name)
        actual = {_speaker_label(line) for _, line in lines}
        unknown = sorted(
            s for s in actual
            if s and s not in registered and not _is_extra_or_role(s)
        )
        speaker_gates.append(_gate("台词角色已登记", not unknown,
                                   "疑似未登记具名角色（已放行不阻断）：" + "、".join(unknown) if unknown else ""))

    return {
        "seconds": round(seconds, 1),
        "budget": budget,
        "in_range": in_range,
        "overlong_lines": overlong,
        "scenes_without_action": missing_scenes,
        "hook_in_first_3_beats": hook_ok,
        "unparsed_lines": unparsed,
        "gates": [
            _gate(
                f"时长 {seconds / 60:.2f} 分钟（{minutes_per_episode}:00 ±{int(tol * 100)}%）",
                in_range,
            ),
            *speaker_gates,
            _gate("场次从 1 开始且连续", consecutive, "" if consecutive else f"实际场次：{numbers}"),
            _gate("单句台词 ≤ 35 字", not overlong, f"超长：{overlong}" if overlong else ""),
            _gate("每场至少一个动作节拍", not missing_scenes,
                  f"缺动作场次：{missing_scenes}" if missing_scenes else ""),
            _gate("开场 3 拍内落台词（钩子）", hook_ok),
            _gate("剧本节拍格式可识别", not unparsed,
                  f"{len(unparsed)} 行未识别；对白须补说话人，动作须用△，不要输出散文段落" if unparsed else ""),
        ],
    }
