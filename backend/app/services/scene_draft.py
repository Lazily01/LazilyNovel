"""按场景组织整章材料。规划与成文共用同一份已隔离的章节输入。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any


def engine_name() -> str:
    return os.getenv("LAZILY_PROSE_ENGINE", "legacy").strip().lower()


def enabled(ctx: dict[str, Any]) -> bool:
    return ctx.get("length_type") != "script" and engine_name() == "scene"


PLAN = """你是小说的场景编辑，替第一次读这本书的人检查这章能否跟上。只交一份 JSON 短细纲。
从人物眼前想办成的事情出发，写清他为什么到这里、眼前能用什么、谁出于什么打算挡了他、他怎么应对。用一个具体动作或答复让局面改变。让人物可以说谎，也可以不当场弄懂原因。不要发明新的幕后势力来连接无关事件。
读原文再看章纲。已执行的决定、交接、获知的消息不当成新事件重新安排。若【上章已落地事实卡】里人物已经亲耳听见了震撼原话或关键揭示（如身世、关系、约定），而本章章纲慢半拍没接上，必须优先让人物当面追问或回应刚听见的话，绝不退回去假装没听见！若计划重叠，保留已发生的结果，写它带来的难处；确实是第二次的，要能看出这次的区别。回忆、误会和当事人尚未得知的消息须区别对待。
核对四件硬事再交纲：
1. 时间、天气、地点和人物性别/称呼（他/她、谁的爹、不可对男性主角喊“小丫头”）必须全章一致，不凭空跳天或突变天气。
2. 取走与留下的物件先核对是否为同一件；必要时写清当场交付、留存或取回过程。道具状态只能向前走：已经烧毁、交出、带走、丢弃或用完的东西，不得再被主角拿起、出售、点燃或重复发生；不要在同一条里把一个动作写两遍（例如既写“投进炉里”又写“捻起它点火”）。
3. 核对人物诉求极性：求雨的人不会因雨小了欢呼，求晴的人不会因雨大了庆幸。
4. 防闷场独角戏：禁止整章只写主角关在屋里独自摸纸、翻旧盒、自言自语；至少安排一次面对面交锋、来访、电话或外部阻力，用有来有回的口语对话把信息逼出来。
必须包含：
- 一条“时点约束”：写明本章起止时间、天气、地点和在场人物；若有倒计时/缴费窗口/期限，必须写清还剩几天（控制在 90 字内）；
- 一条“原目标”（80 字内）；
- 1~2 条“行动转折”（每条 120 字内，推进具体动作与对手反应，多用当面对话碰撞）；
- 一条“结尾状态”（90 字内，写读者最后亲眼看见的变化）。
后续章如有需要承接的关键事实，可加一条“前文完成”，text 只能逐字摘录上章短句（10~40 字），不加引号或解释。
输出 {"items":[{"tag":"时点约束","text":"..."},{"tag":"原目标","text":"..."},{"tag":"行动转折","text":"..."},{"tag":"结尾状态","text":"..."}]}。总数 4~6 条，每条简短完整，不写半截话。"""

_OPEN = """写小说的第一章。直接用一个具体动作、对话或眼前的麻烦开场，让读者一眼看清主角正忙什么、想保住或争什么、哪儿不对劲。先让人物做事和说话，背景顺手带出，别站着交代家史。陌生人进场时用他和眼前事情的关系介绍他。"""
_NEXT = """写连载的下一章。从前文造成的新处境往下写。上一章的结尾和【上章已落地事实卡】里的关键原话、已读线索已经发生——人物既然亲耳听见了，就必须带着这个认知行动或追问，严禁假装没听见、也不得把已经读完认出的字条/线索重演一遍。换了时间或地点，第一句就交代清楚，严禁把夜里发生的会面说成“白天”。有人第一次听说某事时写他的反应，读者已经知道的经过可以略过。"""
_COMMON_BASE = """作者明确设定和正文里的事实优先，推测、谎言、未兑现的约定与计划要保留原本的性质。若蓝图沿用了已经完成的动作，以正文为准，从结果之后展开。不要让角色凭空知道别人或读者才知道的事。
硬连续性底线：时间、地点、天气、人物性别与称谓（例如“我爹”别写成“你爹”）、道具去向前后一致。已经烧毁、交出、丢弃的物品不得凭空复原或再点一次；如果角色没有合理的办法，要把他为什么不能选最直观的做法写实。"""

_COMMON_PLAIN = """写给人看的大白话叙事，不是散文诗：
1. 直接写动作、结果、算盘和对话，少造装饰性比喻。不要动不动用“像……/仿佛……/犹如……/如同……/……似的”形容气氛、眼神、雨滴或情绪；整章比喻尽量不超过 2 处，非用不可时也用具体日常事物。
2. 优先用有来有回的口语对话和当面碰撞推进场面，别靠大段独白和旁白总结情绪。有他人在场或能联络上人时，主动写出真实交谈（目标对话占比不少于 15%，避免全章只有一两句台词的哑剧独角戏）；不同角色说话腔调有区分。
3. 句子干脆、段落好读：自然段多数控制在 1~3 句（30~65 字），严禁写出超过 130 字的砖头段；对话独立成段。
4. 严禁 AI 式总结收尾与空屋独白：
   - 章末**不要**写自言自语立志/表态（禁写“声音很轻，像在对自己说话：‘这底片不能卖’”）；
   - 章末**不要**替读者总结悬念（禁写“他开始想这个数字会指向……”“他不知道的是……”“这一刻他明白……”）；
   - 直接停在一个具体动作、对方来的一句话、响起的敲门/电话声，或者局面突变的那一刻，让读者自己往下猜。
   - 独处时别对着空气说出推理结论，也别补“他在心里把这句话过了一遍”“他没有收回那句话”这类旁白表态。
5. 克制重复小动作和结尾套路：同一个习惯动作（如捻/蹭/摩挲/攥紧）一章最多出现 1 次；不要连续两章用同款收尾镜头（如反复“走了几步回头看路灯/灰尘浮在光柱里”）。
6. 跟着本章最牵动人物的事往前推，让本章结束时局势确实有一点看得见的变化。
只交小说正文。使用中文双引号“”，自然段间空一行，省略章名和写作说明。"""

_COMMON_FIGURATIVE = """保留本书选定的文学/古典声线与留白气韵，同时守住可读性与真实感：
1. 允许贴合时代与人物处境的克制意象和比喻，但拒绝陈腐 AI 套话（如“空气凝固”“眼神一冷”“嘴角勾起一抹”），不空洞堆砌辞藻。
2. 人物对话合乎身份与教养，心理与氛围通过具体器物、动作停顿和未尽之语落地，不要大段替角色下结论。
3. 段落呼吸自然张弛，长短句交替，章末落在具体画面、动作或他人话音上，不要用“他开始想……/像在对自己说话/这一刻他明白……”总结点题。
4. 跟着本章最牵动人物的事往前推，让本章结束时局势或关系确实有一点看得见的变化。
只交小说正文。使用中文双引号“”，自然段间空一行，省略章名和写作说明。"""

_COMMON = _COMMON_BASE + "\n" + _COMMON_PLAIN


@dataclass(frozen=True)
class SceneMaterials:
    opening: bool
    shared: str
    planning: str
    voice: str
    previous: str
    preserves_figurative: bool = False

    def plan_request(self) -> tuple[str, str]:
        return PLAN, _join(self.shared, self.planning)

    def draft_request(self, outline: str, words: int, notes: str) -> tuple[str, str]:
        common = _COMMON_BASE + "\n" + (_COMMON_FIGURATIVE if self.preserves_figurative else _COMMON_PLAIN)
        system = (_OPEN if self.opening else _NEXT) + "\n" + common
        lo = max(600, round(words * 0.85))
        hi = round(words * 1.15)
        return system, _join(
            self.shared,
            _block("本章场面安排，遇到已发生的事从其结果续写", outline),
            self.voice,
            _block("作者的模型备注", notes),
            f"目标约 {words} 字（建议 {lo}~{hi} 字，抵达本章落点即自然收束，不要明显超写）。",
        )


def _join(*parts: str) -> str:
    return "\n\n".join(p for p in parts if p)


def _block(label: str, text: str) -> str:
    return f"【{label}】\n{text.strip()}" if text.strip() else ""


def _earlier_passages(ctx: dict, focus: str) -> str:
    """只从本章人物或情节命中的更早章节摘取原文；缺章时不推算来源章号。"""
    terms = {n for n in ctx.get("canon_names", []) if len(n) >= 2 and n in focus}
    terms.update(re.findall(r"[「《“]([^」》”\n]{2,12})[」》”]", focus))
    selected = []
    for number, text in ctx.get("earlier_chapters", ()):
        if number >= ctx["chapter_number"] - 1:
            continue
        paragraphs = [p.strip() for p in text.splitlines() if p.strip()]
        matches = [(sum(t in p for t in terms), i) for i, p in enumerate(paragraphs)]
        score, i = max(matches, default=(0, 0))
        if score:
            excerpt = "\n".join(paragraphs[max(0, i - 1) : i + 1])[-350:]
            selected.append(f"第{number}章摘录\n{excerpt}")
    return "\n".join(selected[-2:])


def assemble(
    ctx: dict,
    memory: list[str],
    guidance: str,
    *,
    handoff: str = "",
    landed_facts: str = "",
    reveal_override: str = "",
) -> SceneMaterials:
    """输入已经按章过滤。仅显式选择本阶段允许使用的字段，并保留 V2 交接/去重/必埋伏笔护栏。"""
    opening = ctx["chapter_number"] == 1
    previous = "" if opening else ctx.get("prev_text", "")
    perspective = {"third": "第三人称限知", "first": "第一人称", "omniscient": "全知视角"}
    pov = perspective.get(ctx.get("perspective"), "")
    summary = ctx.get("summary", "")
    card = ctx.get("card_text", "")
    focus = _join(summary, card, guidance)
    skills = ctx.get("stage_skills") or {}
    background = list(dict.fromkeys(x for x in (ctx.get("premise"), ctx.get("core_experience")) if x))
    fs_plan = str(ctx.get("memory_foreshadow_plan") or "")
    must_plant = [ln.strip() for ln in fs_plan.splitlines() if "本章要埋的伏笔" in ln][:3]
    shared = _join(
        f"第{ctx['chapter_number']}章《{ctx['title']}》 {ctx.get('genre', '')} {pov}".strip(),
        _block("故事方向，尚未发生的内容只作背景", "\n".join(background)),
        _block("本章相关人物，习惯只作参考", ctx.get("characters_text", "")),
        _block("世界规则", ctx.get("world_rules", "")),
        _block("作者资料（独立来源：CraftDoc）", str(ctx.get("author_docs") or "")[:900]),
        _block("视角边界", ctx.get("epistemic_guard", "")),
        *memory,
        _block("章节交接与时间/地名/道具锚点", handoff if not opening else ""),
        _block("本章物件核对", "\n".join(line for line in handoff.splitlines() if "交接与章末归属" in line) if opening else ""),
        _block("上章核验场景", ctx.get("memory_prev_setting", "") if not opening else ""),
        _block("早前原文", _earlier_passages(ctx, focus) if not opening else ""),
        _block("上章已写正文，结尾即本章的起点", previous),
        _block(
            "上章大纲，仅计划，缺少上章正文", ctx.get("prev_node_summary", "") if not previous and not opening else ""
        ),
        _block("上章已落地事实卡（本章必须承接，严禁假装没听见或重演）", landed_facts if not opening else ""),
        _block("剧情优先级修正（高于旧章纲顺序）", reveal_override if not opening else ""),
        _block("本章计划，服从已写正文", _join(summary, card)),
        _block("本章规划必埋伏笔（自然带出，勿提前揭底）", "\n".join(must_plant)),
        _block("作者本次要求", guidance[:800]),
    )
    planning = _join(
        _block("剧情优先级修正（高于旧章纲顺序）", reveal_override if not opening else ""),
        _block("规划参考", "\n".join(ctx.get("planning_notes") or [])),
        _block("作者规划要求", skills.get("planning", "")),
    )
    preserves_figurative = bool(ctx.get("preserves_figurative"))
    style_label = "本书文风（保留所选文学/古典声线意象）" if preserves_figurative else "本书文风（仅影响口吻节奏，仍须少造比喻、直白好读）"
    voice = _join(
        _block("题材表达倾向", ctx.get("genre_voice_hint", "")),
        _block(style_label, ctx.get("style_note", "")),
        _block("仅参考叙述口吻", ctx.get("style_reference", "")),
        _block("跨章去重备忘（避免复用前文比喻和口癖）", ctx.get("freshness_memo", "")),
        _block("作者写作要求", skills.get("drafting", "")),
    )
    return SceneMaterials(opening, shared, planning, voice, previous, preserves_figurative=preserves_figurative)
