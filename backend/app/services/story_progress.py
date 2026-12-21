"""规划与已写事实分开计算。轨道只记录原文证据，未匹配不等于没有进展。"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

DIMENSIONS = ("cause", "goal", "choice", "cost", "effect", "complication")


def _signals(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(s.strip() for s in raw if isinstance(s, str) and 2 <= len(s.strip()) <= 20))[:12]


def tracks_for(bp: dict) -> list[dict]:
    result = []
    raw = bp.get("value_tracks")
    for track in raw if isinstance(raw, list) else []:
        if not isinstance(track, dict):
            continue
        name = str(track.get("name") or "").strip()[:24]
        if not name or any(t["name"] == name for t in result):
            continue
        result.append(
            dict(
                name=name,
                goal=str(track.get("goal") or "")[:100],
                signals=_signals(track.get("signals")),
                setbacks=_signals(track.get("setbacks")),
            )
        )
        if len(result) == 4:
            break
    return result


def fingerprint(card: dict) -> dict[str, str]:
    return {k: str(card.get(k) or "").strip()[:120] for k in DIMENSIONS}


def similar_conflict(a: dict, b: dict) -> bool:
    def clean(s: str) -> str:
        return re.sub(r"[\W_]+", "", s)

    pairs = [(clean(a.get(k, "")), clean(b.get(k, ""))) for k in DIMENSIONS]
    return sum(min(len(x), len(y)) >= 2 and SequenceMatcher(None, x, y).ratio() >= 0.72 for x, y in pairs) >= 4


def movement(track: dict, body: str) -> dict:
    # 最近一次有依据的信号，可供作者复核。没有证据绝不自动判定兑现。
    for sentence in reversed(re.split(r"[。！？\n]", body)):
        for label, key in (("倒退", "setbacks"), ("推进", "signals")):
            for term in track[key]:
                pos = sentence.rfind(term)
                if pos >= 0 and not re.search(
                    r"未能?|没能?|没有|如果|打算|准备|一旦|假如|能否|想要", sentence[max(0, pos - 9) : pos]
                ):
                    return {"direction": label, "quote": sentence[max(0, pos - 24) : pos + 32].strip()}
    return {"direction": "未见变化", "quote": ""}


def track_row(tracks: list[dict], body: str) -> dict:
    return {t["name"]: movement(t, body) for t in tracks}


def outline_drift(bp: dict, nodes: list[dict]) -> str:
    tracks = tracks_for(bp)
    if not tracks or not tracks[0]["signals"] or len(nodes) < 3:
        return ""
    primary = tracks[0]
    planned = "\n".join(str(n.get("story") or n.get("summary") or "") for n in nodes)
    if planned.strip() and not movement(primary, planned)["quote"]:
        return f"大纲未找到「{primary['name']}」变化的明确线索，请核对主线。"
    return ""


def planning_notes(bp: dict, nodes: list[dict], number: int, recent: list[str]) -> list[str]:
    tracks = tracks_for(bp)
    notes = []
    if tracks:
        notes.append("价值线（随剧情自然变化）：" + "；".join(f"{t['name']}·{t['goal']}" for t in tracks))
        primary = tracks[0]
        if warning := outline_drift(bp, nodes):
            notes.append(warning)
        if primary["signals"] and len(recent) >= 3 and all(not movement(primary, t)["quote"] for t in recent[-3:]):
            notes.append(f"近三章未见「{primary['name']}」变化，可借本章选择推进或有意留白。")
    by_num = {int(n["number"]): fingerprint(n) for n in nodes if str(n.get("number", "")).isdigit()}
    prior = [(n, by_num[n]) for n in sorted(by_num) if number - 3 <= n < number]
    current = by_num.get(number, {})
    if any(similar_conflict(current, fp) for _, fp in prior) or (
        len(prior) >= 2 and similar_conflict(prior[-1][1], prior[-2][1])
    ):
        notes.append("近期冲突至少四项相近，可改变解法、受益人或代价，无需强换结果。")
    return notes
