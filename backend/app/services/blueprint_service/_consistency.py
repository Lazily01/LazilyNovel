"""写完章后零 LLM 对照蓝图：伏笔埋收 / 章故事体现度 / 主角名一致性。"""
from __future__ import annotations

from ._schema import _contract_chapters


# ─── 连续性自检：写完章零 LLM 对照蓝图（伏笔埋收是否兑现） ─────────
def _seed_hit(body: str, seed: str) -> bool:
    """伏笔关键词是否出现在正文（3-gram 滑动，容忍轻微改写）。"""
    for i in range(0, max(1, len(seed) - 2)):
        gram = seed[i:i + 3]
        if len(gram) >= 2 and gram in body:
            return True
    return False


def check_chapter_consistency(body: str, bp: dict, chapter_number: int) -> list[str]:
    """写完章后零 LLM 对照蓝图：本章该埋/该收的伏笔是否真的写了。

    返回警告列表（不阻塞写作，附在写完结果里给作者/对话 agent）。
    """
    warnings: list[str] = []
    for f in bp.get("foreshadowing") or []:
        seed = str(f.get("seed") or "").strip()
        if not seed:
            continue
        setup = f.get("setup_chapter")
        payoff = f.get("payoff_chapter")
        status = str(f.get("status") or "")
        if setup == chapter_number and not _seed_hit(body, seed):
            warnings.append(f"本章应埋伏笔「{seed[:12]}」但正文未见")
        if payoff == chapter_number and status != "resolved" and not _seed_hit(body, seed):
            warnings.append(f"本章应回收伏笔「{seed[:12]}」但正文未见")
    return warnings


def check_chapter_names(body: str, bp: dict, chapter_number: int) -> list[str]:
    """写完章后零 LLM 对照人物名单：规划里的主角名本章是否真的用上了。

    2026-09-22 实测症状：同一本书里规划叫「陈默」，正文写成「林墨」——单看某一处
    都不算错，三五章之后读者就懵了。这里守最硬的一条：主角名必须出现在正文里
    （含别名）。不出现就提醒作者核对，正文里是不是换了名字。
    人名会随剧情自然增加，所以只查「规划里已定的人」在不在，不做新名字的拦截。
    """
    hero = ""
    for c in bp.get("characters_state") or []:
        name = str((c or {}).get("name") or "").strip()
        if len(name) >= 2:
            hero = name
            break
    if not hero:
        return []
    keys = [hero] + [
        str(a).strip()
        for a in ((bp.get("aliases") or {}).get(hero) or [])
        if len(str(a).strip()) >= 2
    ]
    if any(k in body for k in keys):
        return []
    return [
        f"本章正文未出现规划主角名「{hero}」（含别名 { '、'.join(keys[1:]) }）"
        if len(keys) > 1 else
        f"本章正文未出现规划主角名「{hero}」——若正文里换了别的名字，请统一回规划里的名字"
    ]


def check_chapter_story_adherence(body: str, bp: dict, chapter_number: int) -> list[str]:
    """写完章后零 LLM 对照蓝图「本章要讲的故事」：故事要点是否真的写了。

    按句子级检测（story 按中文标点切句，每句再用 3-gram 细测）：
    句子级命中率 <60% 视为跑偏。容忍轻微改写（3-gram 滑动）。
    故事为空（未规划）→ 跳过，不打扰作者。
    """
    import re as _re

    length_type = bp.get("length_type") or "long"
    story = ""
    for act in bp.get("acts") or []:
        for c in _contract_chapters(act, length_type):
            if c.get("number") == chapter_number:
                story = str(c.get("story") or "").strip()
                break
        if story:
            break
    if not story or len(story) < 6:
        return []
    # 句子级：按中文标点切句，长句太长时再取前 3 个 3-gram 采样
    sentences = [s for s in _re.split(r"[，。！？；、\n]", story) if len(s.strip()) >= 3]
    if not sentences:
        sentences = [story]
    hit = sum(1 for s in sentences if any(s[i:i + 3] in body for i in range(0, max(1, len(s) - 2))))
    if hit / len(sentences) < 0.6:
        return [f"本章故事「{story}」在正文中未见体现——若作者要补，请按此故事定向补写相关段落"]
    return []
