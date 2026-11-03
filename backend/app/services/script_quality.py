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
    for i, e in enumerate(eps, 1):
        e["ep"] = i

    scene_ids = {s.get("id") for s in (outline.get("scenes") or [])}
    char_ids = {c.get("id") for c in (outline.get("characters") or [])}
    used_scenes: set[str] = set()
    used_chars: set[str] = set()
    for e in eps:
        e["sceneIds"] = [sid for sid in (e.get("sceneIds") or []) if sid in scene_ids]
        e["characterIds"] = [cid for cid in (e.get("characterIds") or []) if cid in char_ids]
        used_scenes.update(e["sceneIds"])
        used_chars.update(e["characterIds"])
        synopsis = str(e.get("synopsis") or "")
        found = {k for k, rx in WARNING_KEYWORDS.items() if rx.search(synopsis)}
        declared = set(e.get("warnings") or [])
        if found - declared:
            e["warnings"] = sorted(declared | found)

    outline["scenes"] = [s for s in (outline.get("scenes") or []) if s.get("id") in used_scenes]
    outline["characters"] = [c for c in (outline.get("characters") or []) if c.get("id") in used_chars]
    if n > 0:
        outline["beats"] = [b for b in (outline.get("beats") or []) if 1 <= int(b.get("episode") or 0) <= n]
    outline["episodes"] = eps
    return outline


# ── 剧本正文门（节拍流文本形态） ────────────────────

SCENE_RE = re.compile(r"^场\s*\d+")
LINE_RE = re.compile(r"^[^\s△场].{0,15}?[：:]")
ACTION_RE = re.compile(r"^△")


def split_beats(text: str) -> list[tuple[str, str]]:
    """把剧本正文切成节拍：(kind, content)。kind ∈ scene/line/action/blank/other。"""
    beats: list[tuple[str, str]] = []
    for raw in text.splitlines():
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


def validate_episode_text(text: str, minutes_per_episode: int = 3) -> dict:
    """按他的时长引擎折算剧本正文，返回质量报告。"""
    beats = split_beats(text)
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
            _gate("单句台词 ≤ 35 字", not overlong, f"超长：{overlong}" if overlong else ""),
            _gate("每场至少一个动作节拍", not missing_scenes,
                  f"缺动作场次：{missing_scenes}" if missing_scenes else ""),
            _gate("开场 3 拍内落台词（钩子）", hook_ok),
            _gate("剧本节拍格式可识别", not unparsed,
                  f"{len(unparsed)} 行未识别；对白须补说话人，动作须用△，不要输出散文段落" if unparsed else ""),
        ],
    }
