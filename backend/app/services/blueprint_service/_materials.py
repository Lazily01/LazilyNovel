"""多份创作材料 → 蓝图 JSON（零正则，单一 LLM 调用）。"""
from __future__ import annotations

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

from ._schema import empty_blueprint, normalize_blueprint, _merge_blueprint

logger = get_logger("services.blueprint.materials")


# ─── 蓝图材料解析：多份创作材料 → 蓝图 JSON（零正则，LLM） ─────────

_BLUEPRINT_PARSE_SYSTEM = """你是网文创作蓝图整理专家。作者会粘贴多份创作材料（总体结构、卷章大纲、情绪节拍表、角色档案、进度汇总等），请把它们整理成一份完整的创作蓝图 JSON。

蓝图 = 作者的未来规划 + 当前写作状态。区分三层：
- 蓝图只收「规划与状态」：规格/主线/篇纲(acts)/节拍(beats)/伏笔埋收计划(foreshadowing)/人物当前状态/能力当前状态/进度/禁止提前/纪律
- 静态角色DNA（性格、弧线、恐惧、渴望、小动作）不进蓝图，属于故事圣经——本解析忽略或仅用于填充人物「当前状态」一句话
- 不编造原文没有的信息；缺失字段用空值

JSON 结构（全部输出）：
{
  "version": 1,
  "length_type": "long|medium|short|script",
  "spec": {"genre": "题材", "total_chapters": 总章数, "target_words": 单章目标字数, "pov": "视角", "core_experience": "核心体验一句话"},
  "value_tracks": [{"name":"轨道简称，首项为核心卖点","goal":"长期追求，不含结局真相","signals":["能表明变化的具体短语"],"setbacks":["倒退的具体短语"]}],
  "premise": "一句话主线",
  "mysteries": ["长线谜团，逐条"],
  "rules": ["世界核心规则/铁律，逐条（来自总体结构的规则部分）"],
  "acts": [
    {"name": "卷名", "range": [起,止], "theme": "场域与核心命题", "opponents": "主要对手",
     "cost": "主角代价", "climax": "卷末爆点与入口",
     "chapters": [{"number": 1, "name": "章名", "summary": "一章概要", "story": "这章要讲什么故事：2~4句（优先用材料里该章的一句话剧情扩写；材料没有就空字符串）"}]}
  ],
  "beats": [
    {"volume": "卷名", "segments": [{"range": "1-5", "start": 8, "end": 8, "emotion": "主情绪", "turn": "价值转折", "cost": "代价与信息变化"}]}
  ],
  "foreshadowing": [{"seed": "伏笔", "setup_chapter": 埋设章或null, "payoff": "回收方式", "payoff_chapter": 回收章或null, "status": "live/pending/unset"}],
  "characters_state": [{"name": "角色名", "state": "当前状态一句话（来自进度汇总/大纲，不是性格百科）"}],
  "aliases": {"角色规范名": ["别名1", "简称2"]},
  "ability_state": [{"ability": "能力名", "limit": "限制", "cost": "代价", "status": "当前状态（如 已确认未使用/已使用N次）"}],
  "progress": {
    "written_chapters": 已写章数, "current_act": "当前篇/卷名", "current_volume": "当前卷名",
    "next_entry": "下一章标题+一句话方向", "next_goals": ["近期目标"], "forbidden": ["禁止提前事项，逐条"]
  },
  "discipline": ["创作纪律/续写纪律，逐条"]
}

规则：
0. medium 中篇使用单层 chapters 平铺，不要生成 volumes；short/script 同属平铺形态
1. 只有卷级大纲的（「第X卷」标题+章节列表），填入对应 act 的 chapters
2. 卷章大纲里如果每章带一句话剧情/梗概，必须写进对应 chapter 的 story；没有的话 story 给空，等后续补齐
3. 有「二十卷长线规划」表的，每卷一行填 act（theme/opponents/cost/climax 从表取）
4. 节拍表（章节段/强度/主情绪/价值转折/代价）填入 beats
5. 伏笔总账与进度汇总中的伏笔入口/当前状态/新伏笔合并进 foreshadowing，status 按是否已落地判断
6. 禁止/不提前/不能揭示类约束 → progress.forbidden；创作纪律、每章要求 → discipline
7. aliases：为每个主要角色提取「规范名→别名/简称/称呼」映射（如 苏承业→[苏总,苏董]、王桂芬→[王婶]）；正文出现过的所有叫法都收录，没有别名则空数组
8. 只输出 JSON 对象本身，不要 markdown 代码块、不要任何解释"""


async def parse_blueprint_materials(
    materials: dict[str, str],
    cfg: TextModelConfig,
    length_type: str = "long",
) -> dict:
    """多份创作材料 → 完整蓝图 JSON（与 empty_blueprint 同构）。

    materials 形如 {"总体结构": "...", "第一卷50章大纲": "...", "节拍表": "...", "角色DNA": "...", "进度汇总": "..."}
    单一 LLM 调用；失败抛 UpstreamError。
    """

    sections: list[str] = []
    for key, value in materials.items():
        text = (value or "").strip()
        if text:
            sections.append(f"### {key}\n{text}")
    if not sections:
        raise BadRequest("材料为空，请至少粘贴一份创作材料")

    user_prompt = f"【作品形态】{length_type}\n\n" + "\n\n".join(sections)
    if len(user_prompt) > 60_000:
        raise BadRequest("材料过长（上限约6万字），请分批导入")

    raw = await complete_chat(
        [
            {"role": "system", "content": _BLUEPRINT_PARSE_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        cfg,
        timeout=240,
        max_tokens=16_000,
    )
    if not raw:
        raise UpstreamError("蓝图解析返回空内容，请稍后重试")

    try:
        data = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        raise UpstreamError("蓝图解析返回的不是有效 JSON，请重试") from exc

    blueprint = empty_blueprint(length_type)
    _merge_blueprint(blueprint, data)
    blueprint["version"] = 1
    blueprint["length_type"] = length_type
    blueprint["beats"] = blueprint.get("beats") or []
    if not isinstance(blueprint.get("aliases"), dict):
        blueprint["aliases"] = {}
    return normalize_blueprint(blueprint)


# ─── 别名归一匹配：名字/简称 → 在场判定 ───────────────────────
def _alias_match_keys(name: str, aliases: dict) -> set[str]:
    """角色名 + 别名展开（匹配用）：苏承业 → {苏承业, 苏总, 苏董}。"""
    keys = {name}
    for a in (aliases or {}).get(name, []) or []:
        if isinstance(a, str) and a.strip() and len(a.strip()) >= 2:
            keys.add(a.strip())
    return keys


# ─── 确定性滚动：写完一章后零 LLM 推进蓝图 ─────────────────────
def _plain_text(html: str) -> str:
    """HTML 转纯文本（判断章节是否有内容用）。"""
    import re as _re

    return _re.sub(r"<[^>]+>", "", html or "")
