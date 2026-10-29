"""章节写作引擎：专注的网文正文生成提示词。

两段式写作（先锁事实，再写正文）：
1. generate_chapter_beats —— 短输出生成「节拍卡」（时间线/人物信息权限/道具状态/
   因果链/结尾落点）。3000 字正文一口气流式生成时模型记不住自己埋的细节，
   先立短字据再照着写，是治"章内自相矛盾"的结构性方案，不是提示词打补丁。
2. stream_chapter_body —— 按节拍卡 + 世界观锚点流式生成正文。

质量保证：
- 章名 + 本章剧情概要严格遵循大纲；
- 上一章结尾注入，保证衔接（人物状态/时间地点连续）；
- 文风约束注入（Story.style_constraint）。
"""
from __future__ import annotations

import re

from app.core.logging import get_logger
from app.services.deai_rules import STYLE_RULES
from app.services.narrative_rules import NARRATIVE_RULES
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

logger = get_logger("services.chapter_writer")

# 写章时的默认每章字数目标（范围用于提示词与校验）。
# ⚠️ 与 story_service.BIBLE_WORD_COUNT_*（用户设定 clamp 范围 500/20000）同名不同义，勿合并。
WRITER_WORD_TARGET_MIN = 1500
WRITER_WORD_TARGET_MAX = 3000

# 质量门阈值：LLM 五维（pace/hook/dialogue/tension/deviation，每维0-10，满分50）
# 总分低于此值视为"写崩"，触发一次自动修订。取值保守（70%）：
# 仅当明显偏低才修订，避免对尚可章节过度打磨（LLM 评分本身带噪声，且
# 机械硬规则失败已由 check_chapter_quality 单独兜底）。
QUALITY_GATE_MIN_TOTAL = 35
# 质量门最多自动修订轮数（代码级硬顶，防"检→修→再检"死循环）。
QUALITY_GATE_MAX_REVISE_ROUNDS = 1

_WRITER_SYSTEM = """你是网文作者。根据作品大纲与节拍卡，写指定章节的正文。

硬约束（必须遵守）：
- 只写这一章正文（{min_words}-{max_words}字），目标字数见本章要求
- 严格按「本章剧情」的核心事件写，不偏离、不提前上演后续章节的核心事件
- 蓝图是最新权威：锚点里「下一章方向/章节节拍/近期目标」指明的场景、地点、
  人物与事件，本章正文必须出现；与蓝图冲突时以蓝图为准，不得另起炉灶
- 「节拍卡」与「世界观锚点」是事实依据：时间、物品状态、人物关系、信息权限必须一致
- 若节拍卡的新情节与已发生正文或世界规则冲突，以已发生正文和世界规则为准；不得把永久不变的设定当作章末反转擅自改写
- 人物最近状态是写作起点；衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，无需全章维持或复述。死亡、羁押、重伤等持续处境不能无依据消失，转变须有合理原因、经过及时间支撑；作者明确的永久规则仍优先
- 与上一章同场景接续时保持当下时间；跨日或跳时必须写出过渡，不能把“明天”的约定写成当晚即将发生
- 锁定主角视角：只写主角看得见听得到推断得出的；角色只说其知道的事
- 角色出场纪律：只写节拍卡与大纲中本章出场的角色
- 角色命名：已命名角色只能用规范名（见世界观锚点的「角色规范名」清单），禁止用「女孩/男人/老人/年轻人」等泛称替代；要引入新角色必须给出明确的新名字
- 正文按自然段组织：段落之间用空行分隔，每段 3-6 句，短句与长句交错，避免每句单独成行（一句一行是机器排版，真人写作用自然段）
- 纯文本，不用 markdown；不写章名标题行

结构与节奏：
- 按「场景落地、动作、人物反应、必要解释、新冲突」组织内容；每 250-300 字完成一次信息、动作或情绪变化
- 每个剧情节点至少改变行动、信息、关系、情绪中的一项
- 超字数时依次删重复对话、解释性旁白、重复心理；保留承载空间/物件/人物状态的关键描写，不删核心冲突与有效对话

对话：
- 职业、阶层、年龄、利益决定用词与句长；不同角色不同腔调
- 让人物隐瞒、误解、抢话、改口、拒绝；威胁带现实后果，证据即反击，不写空泛狠话

打脸与爽点：
- 危险先写身体反应，再写解释；保留主角的判断、欲望和情绪

逻辑核算：
- 距离、时间、重量、价格、能力边界必须前后一致；角色来不及核实信息时，写足时间、地形、监视或风险条件

{narrative}

{deai_style}
"""

_BEATS_SYSTEM = """你是网文策划。在动笔前，为本章立一份「节拍卡」——把本章的事实与情绪弧提前锁定，供正文写作严格遵循。

输出严格 JSON（无 markdown 标记），格式：
{
  "timeline": "本章发生的时间点，及与上一章/已知事件的先后关系（20-40字）",
  "emotion": {"start": "起始情绪与强度1-10，如：窘迫/紧张（5）", "end": "结束情绪与强度1-10，如：扬眉吐气（7）"},
  "value_shift": "价值转折：主角处境从什么变成什么（20-40字）",
  "must_choice": "主角必须做出的选择及代价（20-40字）",
  "info_change": "本章信息变化：谁知道了什么（20-40字）",
  "characters": [
    {"name": "出场人物名", "relation": "与其他人物/主角的关系（必须明确）", "knows": "该人物在本章开始前已知道的信息；不知道的不要写进 knows"}
  ],
  "items": [
    {"name": "关键道具/物件名", "state": "本章中该物件的真实状态（如：两张未使用的戏票；一封已收到的信）"}
  ],
  "key_senses": "本章关键感官：2-3处具体身体感（如：寒毒发作时冰凉的手腕、主角手心冒汗）",
  "scene": "本章主场景落地：地点/时间/空间关系（门、窗、出口、远近）/关键物件在谁手里；再给2-3个可复用感官细节（气味、声音、触感、温度）",
  "causality": "本章事件的因果链：因什么发生→导致了什么（30-60字）",
  "foreshadow": "本章要埋或要回收的伏笔（没有写空字符串）",
  "ending_hook": "章末钩子的具体事件（20-40字，如：苏晚晴递来一张泛黄照片），不要写'他不知道的是'式廉价悬念"
}

规则：
- characters 必须覆盖本章所有戏份人物；首次见面的角色 knows 只能写"与主角初次见面，对主角一无所知"
- items 必须列出会影响剧情的关键物件及其准确状态，避免"未使用的票写成票根"这类自相矛盾
- scene 必须写出本章主场景的空间关系、关键物件位置和 2-3 个感官细节；不能只写"在仓库/在车里"
- 情绪强度曲线商业网文锯齿上行；ending_hook 类型不得与上一章相同
- 所有内容必须与给定的章名/剧情概要/前文/锚点一致
- 前文已发生事实和锚点中的固定规则优先于你新构思的转折、伏笔和章末钩子；没有明确变更要求时，不得让“永远停住”的钟走针等
- 人物最近状态是本章起点；衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，不要锁成全章恒定属性。死亡、羁押、重伤等持续处境的变化须安排合理原因、经过及时间支撑；作者明确的永久规则仍优先
- 与上一章同场景接续时，先锁定当下时间；若事件安排在次日，必须交代从当晚到次日的过渡，不得把“明天”的约定改成当晚倒计时
- 名称相近但来源、位置或状态不同的道具须分开列，不能合并成同一件
"""


_REVISE_FEEDBACK_SYSTEM = """你是网文编辑。作者对一章已完成的正文提出了修改意见，你在上稿基础上做**增量打磨**。

硬规则：
- 保留上稿的剧情走向、人物关系、事件顺序与章末落点，只针对作者意见做局部修改；
- 意见是风格/情绪类的（如「再狠一点」「太素了」「节奏慢」），用同剧情改写对应段落的强度与节奏，不新增剧情；
- 意见是事实/设定类的（如「他这时候不该知道这件事」），按作品逻辑修正对应细节与信息权限；
- 前文未说明某事，不等于明确没有发生。删除无据细节后保持未知，不反向肯定没进门/没见过等结论，不新增旧对话、站位或动作填补；新证据必须由本章真正揭示。
- 没提到的段落尽量保持原句，不要重写全章；
- 同时顺手清除 AI 模具句（见检查意见里的禁用词）与比喻句；
- 只输出修订后的完整正文本身，不要输出任何说明、注释、修改清单或括号备注。"""


async def revise_with_feedback(
    cfg,
    body: str,
    feedback: str,
    *,
    chapter_title: str,
    style_baseline: str = "",
    continuity_context: str = "",
    author_request: str = "",
    target_words: int | None = None,
) -> str:
    """按作者意见在上稿基础上增量打磨（不推翻剧情结构），失败返回原稿。"""
    from app.services.text_model import LONG_FORM_MAX_TOKENS, complete_chat

    fb = (feedback or "").strip()
    if not fb:
        return body
    try:
        from app.services.usage_tracker import usage_purpose
        length_note = ""
        if target_words:
            from app.services.chapter_contract import word_range_bounds
            lo, hi = word_range_bounds(target_words)
            length_note = f"本次作者指定修订字数：{target_words}字，允许{lo}～{hi}字。只在原稿范围内修复，不扩写无据往事。\n\n"

        # 成本可视化：这次调用算「按意见改」，与「写」分开记账
        with usage_purpose("revise"):
            raw = await complete_chat(
                [
                    {"role": "system", "content": _REVISE_FEEDBACK_SYSTEM},
                    {
                        "role": "user",
                        "content": (
                            f"章名：《{chapter_title}》\n\n"
                            f"作者意见：\n{fb[:2000]}\n\n"
                            + length_note
                            + (f"作者原始请求（优先于概述意见）：\n{author_request}\n\n" if author_request else "")
                            + (f"只读连续性源证据（不得混同转述、录像和亲眼现场）：\n{continuity_context}\n\n" if continuity_context else "")
                            + (f"{style_baseline}\n\n" if style_baseline else "")
                            + f"上稿正文：\n{body}"
                        ),
                    },
                ],
                cfg,
                timeout=300,
                max_tokens=LONG_FORM_MAX_TOKENS,
                # 按作者意见修订同样是散文改写，关思考（理由见 stream_chapter_body 处的实测注释）
                disable_reasoning=True,
            )
        revised = _strip_code_fence(raw)
        return revised if len(revised) >= 200 else body
    except Exception as exc:
        logger.warning("意见修订失败，保留原稿: %s", exc)
        return body


def _strip_code_fence(text: str) -> str:
    """剥离 markdown 代码块包裹与模型元输出尾注（如「（全文约N字，修正说明：…）」）。

    只按元输出特征截断：文末出现「（全文约N字…修正说明」或末 25% 内行首
    「修正说明/修改说明」——正文里角色讨论"说明"之类的合法内容不会被误伤。
    """
    body = (text or "").strip()
    if body.startswith("```"):
        lines = body.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        body = "\n".join(lines).strip()
    # 剥离开头的章名标题行：重写/修订时模型常把「## 第N章 章名」或
    # 「第N章 章名」作为标题吐在正文最前，统一去掉（模型无关的清洗）。
    for _ in range(3):
        first = body.split("\n", 1)[0].strip()
        stripped = re.sub(r"^#{1,6}\s*", "", first)
        if re.match(r"^第\s*[一二三四五六七八九十百千\d]+\s*章", stripped):
            body = body.split("\n", 1)[1].lstrip("\n") if "\n" in body else ""
        else:
            break
    body = body.strip()
    cut = None
    m = re.search(r"[（(]全文约\s*\d+\s*字[^）)]*修正说明", body)
    if m:
        cut = m.start()
    else:
        for m in re.finditer(r"^[（(]?(?:修正|修改)说明[：:]", body, re.MULTILINE):
            if m.start() > len(body) * 0.75:
                cut = m.start()
                break
    if cut is not None and body[:cut].strip():
        body = body[:cut].rstrip()
    return body


_REVISE_SYSTEM = """你是网文编辑。按检查意见修订一章正文。只改与问题相关的句子，不改动剧情、人物、事件顺序和章末落点。

按以下五层顺序修订（逐层过一遍，每层只做它该做的事）：

第一层·代入感：把场外报道改成视角人物的所见所闻所感；为核心事件补即时情绪和必要身体感；补少量符合人物经历的人味句。不改变剧情、人物关系和章末事件。

第二层·去AI味：删模具句与AI模板词（嘴角勾起、眼中闪过一丝、眼神深邃、心中一凛、不可置信、瞳孔剧烈收缩、深吸一口气、缓缓地说、不动声色、沉吟片刻、身躯一震、倒吸一口凉气、全场死寂、空气凝滞如铁、惊涛骇浪、时间仿佛被按下暂停、杀意弥漫、行云流水、不卑不亢、话锋一转、取而代之的是、修长的手指、轮廓分明、指节泛白、喉结滚动等）、零比喻（删所有「像/仿佛/如同/好像」比喻句）、工整对照（不是A是B、连…都/也、没有A没有B）、机械排比、重复数字、档案式人物介绍、复述刚发生之事的心理活动、「那」字开头句和「他不禁/他意识到/他明白」式直白心理句；把书面腔改写为口语化大白话。保留上一层补入的感知与情绪。

第三层·节奏：合并重复信息，缩短不改变局势的来回对话，删除无功能环境和解释。每个场景保留进入理由、冲突变化和离开后的新局面。

第四层·对话：让每个角色的用词句长符合其职业、阶层与利益；重要对话要有攻防与潜台词，不用整齐的一问一答。

第五层·环境与心理：让环境参与线索、阻碍、身份或情绪；让心理承担判断、欲望或即时反应；删纯装饰环境和已被动作表达过的重复解释。

硬规则：只输出修订后的正文本身，不要输出任何说明、注释、修正清单或括号备注。"""


def _plain_len(text: str) -> int:
    """纯文本字数（与机械检查口径一致：去标签、去空白）。"""
    return len(re.sub(r"\s", "", re.sub(r"<[^>]+>", "", text or "")))


def build_revise_user_prompt(
    *,
    chapter_title: str,
    failures: list[str],
    body: str,
    style_baseline: str = "",
    target_words: int | None = None,
    extra_instruction: str = "",
    max_failures: int = 8,
) -> str:
    """修订请求的用户提示词（纯函数，便于测「字数口径有没有传到位」）。

    2026-09-23 修：**修订者此前从不知道目标字数**（只在失败项里偶然看到一句
    「字数=3354，要求 1800~2200」），而系统提示词又明确禁止改动剧情 —— 让它在
    不改剧情的前提下去掉 1150 字，几乎不可能（书 118 第 7 章 3354 字就这么留下）。
    这里把生成提示词里那段「超字数删除顺序」复用过来，并补上偏短的补足口径。
    """
    parts = [f"章名：《{chapter_title}》", "", "检查意见："]
    parts += [f"- {f}" for f in failures[:max_failures]]
    if extra_instruction:
        # 交付契约的定向指令（补章纲事件/埋回收伏笔/统一主角名…）——
        # 比「- 某条不达标」更可执行，且明确允许为它腾地方（可压缩次要段落）。
        parts += ["", "【本次定向修改要求（优先满足）】", extra_instruction]
    if target_words:
        lo, hi = target_words - 200, target_words + 200
        current_words = _plain_len(body)
        parts += [
            "",
            f"【本章字数硬要求：{lo}~{hi} 字，当前 {current_words} 字】",
            "超长时按此顺序删：重复对话 → 解释性旁白 → 重复心理；"
            "保留承载空间/物件/人物状态的关键描写，不删核心冲突与有效对话，不改剧情与章末落点。",
            "偏短时把缺的那一拍写足：用动作、对话和必要的场景细节推进；不要用重复解释、重复心理或无关景物注水。",
        ]
        if current_words > hi:
            parts += [
                f"本轮至少净删 {current_words - hi} 字；压缩到 {hi} 字以内之前，"
                "不要补无关景物、重复心理或新桥段；已建立的空间/物件锚点要保留。若局部删改不够，合并重复场景和对话，"
                "但保留核心事件的因果与章末落点。",
            ]
    if style_baseline:
        parts += ["", style_baseline]
    # 修订者以前只有「改什么问题」，没有「改成什么样」——
    # 于是它只能往「更规范、更平均」改，这就是「改多了没原来的味」。
    parts += ["", "正文：", body]
    return "\n".join(parts)


async def revise_chapter_body(
    cfg,
    body: str,
    failures: list[str],
    *,
    chapter_title: str,
    style_baseline: str = "",
    target_words: int | None = None,
    extra_instruction: str = "",
) -> str:
    """按机械检查意见修订正文（去模具句/补感知/调字数），失败返回原稿。"""
    from app.services.text_model import LONG_FORM_MAX_TOKENS, complete_chat

    try:
        from app.services.usage_tracker import usage_purpose

        system_prompt = _REVISE_SYSTEM
        if target_words and _plain_len(body) > target_words + 200:
            system_prompt += (
                "\n\n本章已超出硬性字数上限。本轮先做减法，不执行第一层的补感知或其他扩写；"
                "净删到上限以内后，才处理其余表达问题。保留剧情因果与章末落点。"
            )

        # 成本可视化：自动修（机械意见/一致性意见）与首次落稿分开记账
        with usage_purpose("revise"):
            raw = await complete_chat(
                [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": build_revise_user_prompt(
                            chapter_title=chapter_title,
                            failures=failures,
                            body=body,
                            style_baseline=style_baseline,
                            extra_instruction=extra_instruction,
                            target_words=target_words,
                        ),
                    },
                ],
                cfg,
                timeout=300,
                max_tokens=LONG_FORM_MAX_TOKENS,
                # 修订也是散文改写，同样关思考（理由见 stream_chapter_body 处的实测注释）
                disable_reasoning=True,
            )
        revised = _strip_code_fence(raw)
        return revised if len(revised) >= 200 else body
    except Exception as exc:
        logger.warning("章节修订失败，保留原稿: %s", exc)
        return body


def _parse_beats_json(raw: str) -> dict:
    """宽松解析节拍卡 JSON：容错管线（围栏/杂text/截断/非法转义），失败返回空。"""
    try:
        return parse_llm_json(raw, expect=dict)
    except LLMJSONParseError:
        return {}


def _render_beats(data: dict) -> str:
    """节拍卡 dict → 注入正文的硬约束文本。"""
    lines: list[str] = []
    if data.get("timeline"):
        lines.append(f"时间：{data['timeline']}")
    emotion = data.get("emotion") or {}
    if emotion.get("start") or emotion.get("end"):
        parts = []
        if emotion.get("start"):
            parts.append(f"起始：{emotion['start']}")
        if emotion.get("end"):
            parts.append(f"结束：{emotion['end']}")
        lines.append("情绪·" + "，".join(parts))
    if data.get("value_shift"):
        lines.append(f"价值转折：{data['value_shift']}")
    if data.get("must_choice"):
        lines.append(f"必须的选择与代价：{data['must_choice']}")
    if data.get("info_change"):
        lines.append(f"信息变化：{data['info_change']}")
    for c in (data.get("characters") or [])[:8]:
        name = (c or {}).get("name")
        if not name:
            continue
        bits = [str(name)]
        if c.get("relation"):
            bits.append(f"关系：{c['relation']}")
        if c.get("knows"):
            bits.append(f"已知信息：{c['knows']}")
        lines.append("人物·" + "，".join(bits))
    for it in (data.get("items") or [])[:6]:
        name = (it or {}).get("name")
        if not name:
            continue
        bits = [str(name)]
        if it.get("state"):
            bits.append(f"状态：{it['state']}")
        lines.append("道具·" + "，".join(bits))
    if data.get("key_senses"):
        lines.append(f"关键感官：{data['key_senses']}")
    if data.get("causality"):
        lines.append(f"因果链：{data['causality']}")
    if data.get("foreshadow"):
        lines.append(f"伏笔：{data['foreshadow']}")
    if data.get("ending_hook"):
        lines.append(f"章末钩子：{data['ending_hook']}")
    if not lines:
        return ""
    return "\n".join(f"- {ln}" for ln in lines)


async def generate_chapter_beats(
    cfg,
    *,
    chapter_title: str,
    chapter_summary: str,
    style_note: str = "",
    prev_ending: str = "",
    prev_source_excerpt: str = "",
    author_request: str = "",
    guidance: str = "",
    genre: str = "",
    audience: str = "",
    anchors: str = "",
    story_id: str | None = None,
    chapter_number: int | None = None,
) -> str:
    """生成本章节拍卡（硬约束文本，失败返回空串降级直写）。

    短输出（几百字）先把事实锁定，解决长正文流式生成时
    "记不住自己埋的细节"导致的章内自相矛盾。
    节拍卡锁定的是事实（时间/人物/道具/因果），与文风无关（文风约束在正文生成时生效）。

    story_id / chapter_number：仅用于失败日志定位（保持降级直写行为不变，不阻断）。
    """
    from app.services.text_model import stream_with_system

    parts: list[str] = [f"本章章名：《{chapter_title}》"]
    if chapter_summary:
        parts.append(f"本章剧情：{chapter_summary}")
    if anchors:
        # 不再 [:1500] 二次截断：传进来的 anchors 已经由 `_context.py` 的
        # `_fit_budget_weighted` 按动态预算裁过一次（书 69 第 36 章 = 2433 字符）。
        # 这里再砍一刀会**从尾部砍掉排最后的「未收伏笔/活跃冲突」** ——
        # 实测第 2~5 章的伏笔行区间是 1397~1792，被这 1500 直接砍没（第 3 章整行不在）。
        # 同一个坑项目已经踩过并记录过一次（anchors.py 内部的 1800 上限
        # 「把调用方的预算白白卡掉」，结论：预算交给调用方）—— 这里是同一层，补上。
        parts.append(f"世界观锚点：\n{anchors}")
    if prev_source_excerpt:
        parts.append(f"上一章已保存原文（核对时间、信息来源及物证；节拍不得覆盖原文）：\n{prev_source_excerpt}")
    elif prev_ending:
        parts.append(f"上一章结尾：\n{prev_ending[-800:]}")
    if style_note:
        parts.append(f"文风：{style_note}")
    if genre:
        parts.append(f"题材：{genre}")
    if audience:
        parts.append(f"读者：{audience}")
    if guidance:
        parts.append(f"作者额外要求：{guidance}")
    if author_request:
        parts.append(f"作者原始请求（本章内容约束优先；工具操作由调用方执行，不写入正文）：\n{author_request}")

    user_content = "\n\n".join(parts)

    async def _try_once() -> str:
        # 流式生成（模型无关）：慢模型/思考型模型也能吐完，不受单次超时限制；
        # 与写正文同接口，不依赖任何模型专属参数（如「关思考」）。
        chunks: list[str] = []
        from app.services.usage_tracker import usage_purpose

        with usage_purpose("draft"):
            async for delta in stream_with_system(
                [{"role": "user", "content": user_content}],
                cfg,
                system_prompt=_BEATS_SYSTEM,
                timeout=300,
                max_tokens=1500,
                # 节拍卡是几百字的结构化 JSON，推理思考纯属浪费
                disable_reasoning=True,
            ):
                chunks.append(delta)
        return "".join(chunks)

    # 失败重试一次：同调用直接再试一次，仍失败才降级直写（绝不阻断主流程）。
    raw = None
    try:
        raw = await _try_once()
    except Exception as exc:
        logger.warning(
            "节拍卡生成失败，重试一次（story=%s/章=%s）: %s",
            story_id, chapter_number, exc,
        )
        try:
            raw = await _try_once()
        except Exception as exc2:
            logger.warning(
                "节拍卡重试仍失败，降级直写（story=%s/章=%s）: %s",
                story_id, chapter_number, exc2,
            )
            return ""
    data = _parse_beats_json(raw)
    return _render_beats(data)


async def _run_quality_gate(
    cfg,
    body: str,
    *,
    chapter_title: str,
    target: int | None = None,
) -> tuple[str, dict]:
    """写后质量门：机械硬规则 + LLM 五维评分；不达标则定向修订一次。

    整体 try/except 包住：质量评估本身挂了绝不阻断写章主流程，只 warning 并返回原稿。
    返回 (可能已修订的 body, 质量报告 dict)。
    """
    from app.services.chapter_quality import build_quality_rubric, check_chapter_quality

    report = {"mech_failures": [], "rubric": None, "revised": False, "error": None}
    try:
        _metrics, failures = check_chapter_quality(body, target=target)
        report["mech_failures"] = failures

        # LLM 五维评分；失败仅 warning，不阻塞（机械硬规则已兜底）。
        try:
            # 修 bug（2026-09-19 对抗性审查发现）：原调用漏传必填的 cfg（签名 5 参），
            # 于是这里必然抛 TypeError → 被下面的 except 吞成 warning →
            # **LLM 五维质量门从未真正运行过**（哪怕调用方 run_quality_gate=True）。
            rubric = await build_quality_rubric(
                chapter_title, body, "", target, cfg
            )
        except Exception as exc:
            logger.warning("质量门 LLM 评分失败（不影响正文）: %s", exc)
            rubric = None
        report["rubric"] = rubric

        # 判定：机械硬规则失败，或 LLM 总分低于阈值 → 触发一次自动修订。
        total: int | None = None
        if rubric:
            total = sum(int(v) for v in rubric.get("scores", {}).values())
        need_revise = bool(failures) or (
            total is not None and total < QUALITY_GATE_MIN_TOTAL
        )
        if not need_revise:
            return body, report

        # 组装修订反馈：优先机械失败项；纯 LLM 偏低则用总评作为反馈。
        feedback = list(failures) if failures else [
            f"质量分偏低（{total}/50）：{rubric.get('summary', '')}".strip()
        ]
        revised = await revise_chapter_body(
            cfg, body, feedback, chapter_title=chapter_title
        )
        # 修订后回检：失败项未减少则保留原稿（best-of-2，防越修越差）。
        if revised and revised != body:
            _m2, failures2 = check_chapter_quality(revised, target=target)
            if len(failures2) <= len(failures):
                body = revised
                report["mech_failures"] = failures2
                report["revised"] = True
        return body, report
    except Exception as exc:
        # 质量门逻辑自身崩溃也不能影响正文返回。
        logger.warning("质量门评估异常，跳过质检（正文已产出）: %s", exc)
        report["error"] = str(exc)
        return body, report


def _log_quality(chapter_title: str, report: dict) -> None:
    """把质量分结果写入日志（不改动 stream_chapter_body 的返回值结构）。"""
    rubric = report.get("rubric")
    if rubric:
        sc = rubric.get("scores", {})
        total = sum(int(v) for v in sc.values())
        logger.info(
            "质量门[%s] 五维=%s 总分=%d/50 机械失败=%d 已修订=%s 总评=%s",
            chapter_title, sc, total, len(report.get("mech_failures", [])),
            report.get("revised"), rubric.get("summary", ""),
        )
    else:
        err = report.get("error")
        logger.info(
            "质量门[%s] 机械失败=%d 已修订=%s LLM评分=%s",
            chapter_title, len(report.get("mech_failures", [])),
            report.get("revised"), "未获取" if err is None else f"异常:{err}",
        )


async def stream_chapter_body(
    cfg,
    *,
    chapter_title: str,
    chapter_summary: str,
    style_note: str = "",
    prev_ending: str = "",
    prev_source_excerpt: str = "",
    author_request: str = "",
    guidance: str = "",
    genre: str = "",
    audience: str = "",
    anchors: str = "",
    beats: str = "",
    style_profile: str = "",
    style_layer: str = "",
    is_first_chapter: bool = False,
    mode_rules: str = "",
    literary: bool = False,
    target_words: int | None = None,
    contract_block: str = "",
    on_chunk=None,
    run_quality_gate: bool = True,
) -> str:
    """流式生成一章正文，返回完整纯文本。

    anchors：世界观锚点（角色卡/未收伏笔/活跃冲突/近期事件），由调用方从
    记忆图谱聚合后传入——写前锚定，防止长文越写越飘。
    beats：节拍卡（时间/情绪/人物信息权限/道具状态/因果链），先锁事实再写正文。
    style_profile：作者样章提取的文风配方（自然语言），非空时注入为硬约束。
    style_layer：风格层模板（prompt_templates，作者选择/自定义），注入为风格指令；
    叠加在系统硬约束与去AI味规则之上，不与节拍卡/锚点冲突。
    is_first_chapter：首章注入黄金开局硬规则（文学模式下替换为文学开局）。
    mode_rules：模式规则（商业/文学，来自 mode_rules.get_mode_rules），
    决定爽点/黄金三章等规则是否适用。
    target_words：每章目标字数（向导选择），注入为±200字硬目标。
    on_chunk：可选回调，每收到一个增量文本调用一次（供 SSE 实时预览）。
    run_quality_gate：写后是否在本函数内跑质量门（LLM 五维 + 定向修订）。
    对话 agent 的小说链路（writing/modes.py）自带 best-of-2 机械修订闭环，
    调用时应传 False 避免双重修订烧 token；直连路径默认 True 保留验收兜底。
    落库由调用方在生成完整后执行，保证不产生半截章节。
    """
    from app.services.text_model import LONG_FORM_MAX_TOKENS, stream_with_system

    parts: list[str] = [f"本章章名：《{chapter_title}》"]
    if chapter_summary:
        parts.append(f"本章剧情（大纲要求，必须严格按此写）：{chapter_summary}")
    if mode_rules:
        parts.append(mode_rules)
    if target_words and target_words > 0:
        parts.append(
            f"【本章目标字数：{target_words} 字（允许 {max(target_words - 200, 1)}~{target_words + 200} 字）】\n"
            "剧情量不足就借入下一拍的事件写满；不要用重复解释、重复心理、与当前冲突无关的景物注水。环境与感官只写承载信息的部分，不要写不足。"
        )
    if contract_block:
        # 交付清单紧挨着客观要求放（剧情/字数之后、节拍卡之前）：写手一开始就知道
        # 这章会被逐条核对什么，而不是写完才发现钩子/伏笔/出场纪律没落实。
        parts.append(contract_block)
    if is_first_chapter:
        if literary:
            # 文学模式不用黄金三章：改用建置与激励事件的文学开局要求
            parts.append(
                "【首章文学开局】\n"
                "- 用具体生活状态展示主角的旧平衡、欲望与缺口，不堆设定\n"
                "- 本章内发生一件打破旧平衡且无法轻易撤回的事\n"
                "- 首章情绪强度 4-5，落点是人物选择而非强悬念"
            )
        else:
            parts.append(
                "【首章黄金开局】\n"
                "- 开篇 300 字从正在发生的冲突切入，不用天气/回忆/世界观说明开篇\n"
                "- 500 字内落地核心悬念/金手指/异变；开篇 500 字内人名不超过 3 个、地名不超过 1 个\n"
                "- 章末让主角已经做成一件具体的事"
            )
    if beats:
        parts.append(f"【本章节拍卡（硬约束：以下事实已锁定，正文不得违背）】\n{beats}")
    if anchors:
        parts.append(
            "【世界观锚点（作者固定规则必须一致；人物最近状态作为连续性起点，允许有依据的变化；"
            "人设/关系/世界观规则/时间线不得矛盾；"
            "锚点之外可自由发挥：新配角可加入、伏笔可提前/延后回收，但不可遗忘）】\n"
            f"{anchors}"
        )
    if prev_source_excerpt:
        parts.append(f"上一章已保存原文（核对时间、信息来源及物证；节拍不得覆盖原文，承接变化须有经过）：\n{prev_source_excerpt}")
    elif prev_ending:
        parts.append(f"上一章结尾（务必无缝衔接）：\n{prev_ending[-1500:]}")
    if style_note:
        parts.append(f"文风要求：{style_note}")
    if style_profile:
        parts.append(f"【文风要求（作者样章提取，必须遵守）】\n{style_profile}")
    if style_layer:
        parts.append(f"【风格模板（作者选择，必须遵守；与上文规则冲突时以本节拍卡/锚点的事实为准）】\n{style_layer}")
    if genre:
        parts.append(f"题材基调：{genre}")
    if audience:
        parts.append(f"目标读者：{audience}")
    if guidance:
        parts.append(f"作者对本章的额外要求：{guidance}")
    if author_request:
        parts.append(f"作者原始请求（本章内容约束优先；工具操作由调用方执行，不写入正文）：\n{author_request}")

    user_content = "\n\n".join(parts)
    min_words = max(target_words - 200, 1) if target_words and target_words > 0 else WRITER_WORD_TARGET_MIN
    max_words = target_words + 200 if target_words and target_words > 0 else WRITER_WORD_TARGET_MAX
    system = _WRITER_SYSTEM.format(
        min_words=min_words,
        max_words=max_words,
        narrative=NARRATIVE_RULES,
        deai_style=STYLE_RULES,
    )

    collected: list[str] = []
    from app.services.usage_tracker import usage_purpose

    # 成本可视化：这是「写正文」，整章耗时最长的那一次调用（含内部重试与退避）
    with usage_purpose("draft"):
        async for delta in stream_with_system(
            [{"role": "user", "content": user_content}],
            cfg,
            system_prompt=system,
            timeout=300,
            # max_tokens 沿用 LONG_FORM_MAX_TOKENS 占位：章节目标字数可达 20000 字，按中文
            # 1~2 token/字估算需 ~20000-40000 token，收紧到 16384 会截断长章，故不动。
            max_tokens=LONG_FORM_MAX_TOKENS,
            # 正文是散文，不需要推理：实测同模型同提示同字数，开思考 51.6s / 关思考 12.0s（4.3×），
            # 文本质量相当（关掉后动作+对话更干脆）。端点不允许关思考时会自动降级为
            # 「省略参数 + 限定预算」——见 text_model._apply_thinking_policy。
            disable_reasoning=True,
        ):
            collected.append(delta)
            if on_chunk:
                on_chunk(delta)

    raw_body = _strip_code_fence("".join(collected))

    if not run_quality_gate:
        return raw_body

    # ── 写后质量门（落库前，正文已成功产出）：不达标触发一次定向修订 ──
    # 整体由 _run_quality_gate 内部 try/except 包住，质检异常只 warning，绝不阻断落库。
    try:
        gated_body, qreport = await _run_quality_gate(
            cfg, raw_body,
            chapter_title=chapter_title,
            target=target_words,
        )
        _log_quality(chapter_title, qreport)
        return gated_body
    except Exception as exc:
        # 极端兜底：质量门主流程崩溃也不能影响正文返回（返回原稿）。
        logger.warning("质量门主流程异常（已忽略，返回原稿）: %s", exc)
        return raw_body
