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
import math
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.core.logging import get_logger
from app.services.deai_rules import STYLE_RULES, STYLE_RULES_BASE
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
- 只写本次请求的正文（{min_words}-{max_words}字）；连续写作时只交本次新增片段，不复述已写内容
- 严格按「本章剧情」的核心事件写，不偏离、不提前上演后续章节的核心事件
- 蓝图是最新权威：锚点里「下一章方向/章节节拍/近期目标」指明的场景、地点、
  人物与事件，本章正文必须出现；与蓝图冲突时以蓝图为准，不得另起炉灶
- 「节拍卡」与「世界观锚点」是事实依据：时间、物品归属、设施可用性、人物关系、信息权限必须一致
- 物品去向纪律：凡已交出、送出或遗留原地的随身物件，在写明取回经过前，同一章后段及后续章节主角身上绝无此物；需看时间、照明或开锁时，不得误写成“顺手看一眼已交出的表”或摸出已离手物品。已在上章或前段交还、发出的物件与信号直接写后果，禁止倒带重演一遍
- 设施与路径禁忌：世界观锚点中标为“已毁坏/封禁/停运”的设备或通道，未经明确修复或开启经过不得直接运转通行
- 人物信息权限：每个角色只能知道自己亲历、亲耳听到、或节拍卡 characters.knows 中写明的事；未写明的计划、真相、隐藏线索一律不知道。反派或配角不得替主角说出其私下拿取、藏匿或尚未说出口的细节；若剧情需要某人知道，必须在本章先写出他获知的动作或对白
- 若节拍卡的新情节与已发生正文或世界规则冲突，以已发生正文和世界规则为准；不得把永久不变的设定当作章末反转擅自改写
- 人物最近状态是写作起点；衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，无需全章维持或复述。死亡、羁押、重伤等持续处境不能无依据消失，转变须有合理原因、经过及时间支撑；作者明确的永久规则仍优先
- 与上一章同场景接续时保持当下时间；跨日或跳时必须写出过渡，不能把“明天”的约定写成当晚即将发生
- 按交付清单指定的叙述视角写；未指定时贴近主角。角色只说其知道的事
- 角色出场纪律：只写节拍卡与大纲中本章出场的角色
- 角色命名：已命名角色只能用规范名（见世界观锚点的「角色规范名」清单），禁止用「女孩/男人/老人/年轻人」等泛称替代；要引入新角色必须给出明确的新名字
- 正文按自然段组织，段落之间用空行分隔；句长、段长、对话和描写比例遵循作者选中的文风，不统一套用长篇写法
- 纯文本，不用 markdown；不写章名标题行

结构与节奏（开篇方式、段落长度、对话/描写配比以作者选中的文风要求为准；以下画面按题材与文风取用，不要求每章逐项凑齐）：
- 定场与五感：需要定场或换场时，用光线、温度、声响、气味或关键物件立住现场，篇幅服从文风节奏；
- 人物立象：重要角色初次登场或状态变化时，顺手带出一两笔可见特征、衣着旧痕或神态（一句即可，不必成段，旧角色不复述，禁止简历式百科介绍）；
- 动作与反应：交锋、打斗、搜查或破局写清关键动作链、器物交互与旁观者反应，不用一句概括跳过过程；
- 心理与取舍：写实主角的算计、怀疑、比较、退路权衡——按所选文风决定篇幅，不写空洞情绪说明；
- 节奏按本章节拍卡推进，每个剧情节点至少改变行动、信息、关系、情绪或认知前提中的一项；
- 心理推演与人物口述按文风控制篇幅；长口述避免一口气报完，中间插入打断、反应或动作；
- 超字数时依次删无意义车轱辘对白、复述段落与空泛说教；优先保留承担本章冲突、转折、伏笔与人物塑造的关键描写；
- 对话与叙述服从真实感：禁止全员“问一句答两字”的工具化问答，开口可带神态动作或潜台词，允许抢话、偏见、职业习惯、甩锅、隐瞒和完整陈述；不要把所有对白埋进大段叙述
- 严禁打破第四面墙：正文、对白与心理中绝不允许出现「上一章」「下一章」「前几章」「本书」「读者」「剧情线」等元叙事字眼
- 跨章不复用：不得复用前文已出现过的句子、收尾句、比喻、标志性动作或同一套能力触发描写；同一能力/动作每次换一种细节与写法，章末收束不要重复上一章的句式

对话与群像：
- 职业、阶层、年龄、利益决定用词与句长；严格按「初始人物卡」的说话腔调与代词（他/她）拉开角色声线（有急躁口语、沉稳短答、也有圆滑反诘），禁止全员共用一套冷硬腔
- 每个主要角色给一个口头禅或语气习惯（如「呗」「你懂吧」「丢」「行吧」），在对话里自然出现（次数服从所选文风的对话节奏）；允许说错再补、半截话、答非所问，别让人人字正腔圆
- 配角带刺原则：次要角色须带着各自的职业惯性、私心、虚荣、恐惧或误判主动行动或搅局，不要只当主角提问时的捧哏与背景板
- 允许角色化口语、语气词、半句话；脏话只在合适角色的情绪峰值出现，每千字 ≤2 处，叙述层不写
- 禁止复读机动作：「顿了两秒」「退半步」「上前半步」「摘眼镜擦镜片」等习惯微动作全章各至多出现 1 次，且近三章用过的标志动作本章不得复用，改用推进情节的具体行动；叙述层别把破折号当逗号用（机械检查会限额；对白里的抢话、截断除外）

悬念、博弈与情绪回报：
- 靠「明面规则/表面假设 → 细节漏洞或配角失控 → 主角贴身算账与反制 → 认知级翻转」制造拉扯；允许直白写出主角脑中的试探盘算与自我推翻（只禁空洞情绪说明）
- 危险先写动作、选择和后果；身体反应只留情绪最高点，密度服从所选文风，重点用贴脸感官与核心细节反差（如纸上洇血、裂镜异样、两处不可能同时发生的事件）冲击判断

逻辑核算：
- 距离、时间、重量、价格、能力边界必须前后一致；角色来不及核实信息时，写足时间、地形、监视或风险条件
- 关键物件的形态、材质、数量不得改变：锚点写“蓝绿色玻璃珠”就只能是玻璃珠，不得改写成义眼、宝石或其他东西
- 锚点/节拍卡没有写出的能力、秘密、身份反转不得新增；超自然现象可以留作谜团，但必须在本章留下可核对的触发条件或前置痕迹

{style_hard}

{narrative}

{deai_style}
"""

_BEATS_SYSTEM = """你是网文策划。在动笔前，为本章立一份「节拍卡」——把本章的事实、推进与情绪弧提前锁定，供正文写作严格遵循。
节拍卡只锁事实与推进（谁要什么、遇到什么阻碍、信息如何变化、章末钩子）；开篇方式、对话配比与描写重心由作者选中的文风决定，不要用本卡另立一套文风。

输出严格 JSON（无 markdown 标记），格式：
{
  "timeline": "本章发生的时间点，及与上一章/已知事件的先后关系（20-40字）",
  "emotion": {"start": "起始情绪与强度1-10，如：窘迫/紧张（5）", "end": "结束情绪与强度1-10，如：扬眉吐气（7）"},
  "value_shift": "价值转折：主角处境从什么变成什么（20-40字）",
  "must_choice": "主角必须做出的选择及代价（20-40字）",
  "info_change": "本章信息变化：谁知道了什么（20-40字）",
  "atmosphere_and_appearance": "可选：仅当所选文风/题材需要定场时，写氛围与初见人物可感特征（0-55字；快节奏/冲突型文风可留空）",
  "action_choreography": "可选：本章必须写清的关键动作链、器物/招式交锋与旁观反应（0-55字；文戏章可留空）",
  "mental_deduction": "可选：主角本章必须想清的判断/推演（0-50字；快节奏文风可只留关键一句）",
  "supporting_disruption": "可选：配角带着私心/职业习惯/误判制造的摩擦或错判（0-45字）",
  "characters": [
    {"name": "出场人物名", "relation": "与其他人物/主角的关系（必须明确）", "knows": "该人物在本章开始前已知道的信息；不知道的不要写进 knows"}
  ],
  "items": [
    {"name": "关键道具/物件名", "state": "本章中该物件的真实状态（如：两张未使用的戏票；一封已收到的信）"}
  ],
  "dialogue_plan": [
    {"scene": "本章哪个场景", "who": "谁和谁对话", "conflict": "双方争什么、谁想要什么", "turn": "对话结束后谁改变/暴露了什么"}
  ],
  "key_senses": "可选：2-3 个具体动作、空间或环境细节（按文风取用，不堆身体反应）",
  "scene": "本章主场景落地：地点/时间/空间关系与关键物件在谁手里（0-60字；感官细节按文风需要再附）",
  "causality": "本章事件的因果链：因什么发生→导致了什么（30-60字）",
  "writing_steps": ["本章前段展开的行动与阻碍", "中段的新信息、选择与代价", "最后完成的本章落点；不提前写下一章"],
  "foreshadow": "本章要埋或要回收的伏笔（没有写空字符串）",
  "ending_hook": "章末钩子的具体事件（20-40字），优先写「规则级认知颠覆 / 刚现生机却踩入更深死局 / 两难代价抉择」，少用门外黑影/表针没走/空狠话，禁'他不知道的是'"
}

规则：
- characters 必须覆盖本章所有戏份人物；首次见面的角色 knows 只能写"与主角初次见面，对主角一无所知"；knows 是硬边界，没写的信息就是不知道
- dialogue_plan 按文风安排：对话驱动型文风写 1-3 场关键交锋，非对话驱动型可只写 1 场或省略；每场写清谁和谁、争什么、对话后谁改变或暴露什么，且任何角色不得说出超出 knows 的信息；正文必须按这些对话场景写，不要用旁白替代
- info_change 必须写清“谁知道了什么、通过什么动作/对白知道”；不允许无来源的突然知情
- items 必须列出会影响剧情的关键物件及其准确形态、材质与状态，避免"未使用的票写成票根"这类自相矛盾；形态/材质一旦写定，正文不得改变
- scene 写出本章主场景的空间关系与关键物件位置（不能只写"在仓库/在车里"）；感官细节按文风需要再补
- 若前文给出“文风要求/文风模板”，开场方式、对话占比、描写重心必须按它安排：冲突/强钩子型文风优先把开场事件、转折与钩子写进 writing_steps，不得硬塞定场介绍；禁止另立一套与文风相反的结构
- 本章必须给出至少一项上一章没有的新信息、新阻碍或新关系变化；不得把上一章已完成的揭示（如某人身份/某张照片/同一套能力展示）原样再演一遍当本章主转折
- 情绪曲线与本章任务、作者文风一致；不为凑转折新增事件，终章按大纲完成收束
- 所有内容必须与给定的章名/剧情概要/前文/锚点一致
- 前文已发生事实和锚点中的固定规则优先于你新构思的转折、伏笔和章末钩子；没有明确变更要求时，不得让“永远停住”的钟走针等
- 人物最近状态是本章起点；衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，不要锁成全章恒定属性。死亡、羁押、重伤等持续处境的变化须安排合理原因、经过及时间支撑；作者明确的永久规则仍优先
- 与上一章同场景接续时，先锁定当下时间；若事件安排在次日，必须交代从当晚到次日的过渡，不得把“明天”的约定改成当晚倒计时
- 名称相近但来源、位置或状态不同的道具须分开列，不能合并成同一件；锚点注明已交出/离手/已毁封的道具和设施必须在 items 与 scene 中如实锁定其不可用或不在主角身上
- 上一章结尾若已完成交还道具、发送信号或破门等动作，writing_steps 第 1 步必须直接承接后果或下一冲突，严禁倒带重演一遍
- dialogue_plan 中须体现不同角色的说话腔调与节奏差异（参考锚点中的性格/说话腔调），每个主要角色带一个口头禅或语气词，并写进该场对话的 conflict/turn 里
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


def _style_layer_prompt(style_layer: str) -> str:
    """把作者最后选中的文风模板包装成修订稿的唯一文风依据。"""
    text = (style_layer or "").strip()
    if not text:
        return ""
    return (
        "【文风模板（作者最后一次选择，唯一文风依据；修订时也必须遵守，"
        "与事实/人物锚点冲突时以事实为准）】\n"
        f"{text}"
    )


_PATCH_SYSTEM = """你是网文编辑。你不重写整章，只输出一个结构化补丁。

输出严格 JSON（无 markdown）：
{
  "replace": [{"id": 3, "text": "替换后的完整段落；可用空行分成多个自然段"}],
  "delete": [7, 8],
  "insert_after": [{"id": 5, "text": "新增段落"}]
}

规则：
- 段落 id 使用用户给出的 [P1]、[P2] 编号，从 1 开始；
- 只能引用用户消息里实际出现的编号；不得发明范围外 id；
- 只改与检查意见相关的段落，其他段落不要重写；
- 对检查意见逐项处理：命中的模板词、段首「那…」、「连…都/也」「不是A是B」「没有A没有B」、重复时间量词、明喻都必须实际改掉并复核命中的每一句；不能只修其中一类就停手，也不要留下被点名原句；
- 只做局部的词句/单段改写，不合并相邻段、不新增解释句、模板词、身体反应或相邻段同事件复述；
- 删除/替换必须保住本章核心事件、因果链、人物关系、关键道具和章末落点；
- 字数超长时，优先合并重复场景、删除解释性旁白和重复心理，不要拦腰截断；
- 字数偏短时，只扩写缺拍的动作、对话和必要感官，不新增无关剧情；
- 没有操作的字段可以省略；不要输出完整正文，不要解释。
"""


@dataclass(frozen=True)
class ChapterPatchResult:
    text: str
    operations: int = 0
    error: str = ""
    replace_ops: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class ChapterExpansionResult:
    text: str
    added_words: int = 0
    error: str = ""


def _split_patch_paragraphs(text: str) -> list[str]:
    # chapter_text.html_to_text 把 <p> 转成单换行；正文粘贴稿也可能用空行。
    # 两种都按自然段切，避免整章被误当成一个 P1。
    return [part.strip() for part in re.split(r"\n+", text or "") if part.strip()]


def _patch_id(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def paragraph_similarity(left: str, right: str) -> float:
    return SequenceMatcher(
        None,
        re.sub(r"\s+", "", left or ""),
        re.sub(r"\s+", "", right or ""),
        autojunk=False,
    ).ratio()


def apply_chapter_patch(body: str, raw_patch: str) -> ChapterPatchResult:
    """把模型返回的段落补丁应用到正文；任何非法操作整单拒绝。"""
    paragraphs = _split_patch_paragraphs(body)
    if not paragraphs:
        return ChapterPatchResult(body, error="empty-body")
    try:
        data = parse_llm_json(raw_patch, expect=dict)
    except LLMJSONParseError as exc:
        return ChapterPatchResult(body, error=f"invalid-json:{exc}")

    replace: dict[int, str] = {}
    delete: set[int] = set()
    insert_after: dict[int, list[str]] = {}
    operations = 0
    for item in data.get("replace") or []:
        if not isinstance(item, dict):
            return ChapterPatchResult(body, error="invalid-replace")
        number = _patch_id(item.get("id"))
        text = str(item.get("text") or "").strip()
        if not (1 <= number <= len(paragraphs)) or not text or number in replace:
            return ChapterPatchResult(body, error=f"invalid-replace-id:{number}")
        replace[number] = text
        operations += 1
    for value in data.get("delete") or []:
        number = _patch_id(value)
        if not (1 <= number <= len(paragraphs)) or number in delete or number in replace:
            return ChapterPatchResult(body, error=f"invalid-delete-id:{number}")
        delete.add(number)
        operations += 1
    for item in data.get("insert_after") or []:
        if not isinstance(item, dict):
            return ChapterPatchResult(body, error="invalid-insert")
        number = _patch_id(item.get("id"))
        text = str(item.get("text") or "").strip()
        if not (1 <= number <= len(paragraphs)) or not text:
            return ChapterPatchResult(body, error=f"invalid-insert-id:{number}")
        insert_after.setdefault(number, []).append(text)
        operations += 1
    if operations == 0 or operations > max(40, len(paragraphs) // 2):
        return ChapterPatchResult(body, error="patch-too-large-or-empty")

    output: list[str] = []
    for index, paragraph in enumerate(paragraphs, 1):
        if index not in delete:
            output.extend(_split_patch_paragraphs(replace.get(index, paragraph)))
        for insertion in insert_after.get(index, []):
            output.extend(_split_patch_paragraphs(insertion))
    revised = "\n\n".join(output).strip()
    if not revised:
        return ChapterPatchResult(body, error="patch-produced-empty-body")
    pure_replace = tuple(sorted(replace.items())) if (not delete and not insert_after) else ()
    return ChapterPatchResult(revised, operations=operations, replace_ops=pure_replace)


async def patch_chapter_body(
    cfg,
    body: str,
    failures: list[str],
    *,
    chapter_title: str,
    style_baseline: str = "",
    target_words: int | None = None,
    extra_instruction: str = "",
    style_layer: str = "",
    continuity_context: str = "",
    author_request: str = "",
    max_failures: int = 8,
) -> ChapterPatchResult:
    """让模型只返回段落补丁，成功时保留绝大多数原句。"""
    from app.services.text_model import LONG_FORM_MAX_TOKENS, complete_chat
    from app.services.usage_tracker import usage_purpose

    paragraphs = _split_patch_paragraphs(body)
    numbered = "\n\n".join(
        f"[P{index}]（原段 {_plain_len(paragraph)} 字）{paragraph}"
        for index, paragraph in enumerate(paragraphs, 1)
    )
    from app.services.chapter_text import count_draft_words

    current_words = count_draft_words(body)
    instructions = "\n".join(f"- {item}" for item in failures[:max_failures])
    if extra_instruction:
        instructions += f"\n\n【定向修改要求】\n{extra_instruction}"
    length_note = (
        f"\n当前 {current_words} 字，目标 {target_words - 200}~{target_words + 200} 字。"
        if target_words else ""
    )
    if target_words and current_words > target_words + 200:
        length_note += (
            f"请净删约 {current_words - target_words} 字，务必落入 {target_words - 200}~{target_words + 200} 字内（靠近 {target_words} 字中值，勿卡在 {target_words + 200} 边缘）；"
            "优先合并/压缩重复打斗、重复对话与解释性旁白，绝不能删掉大纲要求的核心事件结果、抓捕/平反交代、选择代价、物证和结尾。"
            f"编号给出了各段原字数，至少净删 {current_words - target_words - 150} 字才能稳过达标线。"
            "选几段合计足够长的非关键叙述做实质压缩；只换几个同义词或删几个副词无法达标。"
        )
    elif target_words and (target_words - 200) <= current_words <= (target_words + 200):
        length_note += (
            f"当前字数已在目标区间 {target_words - 200}~{target_words + 200} 字内；"
            "局部改写须保持全章总字数仍落在该区间（改动段尽量与原段等长，勿大幅删减或扩写导致越界）。"
        )
    style_block = _style_layer_prompt(style_layer)
    user = (
        f"章名：《{chapter_title}》{length_note}\n\n"
        f"合法段落编号只有 1~{len(paragraphs)}。\n\n"
        f"检查意见：\n{instructions or '- 按作者要求做最小必要修改'}\n\n"
        + (f"作者原始请求：\n{author_request}\n\n" if author_request else "")
        + (f"只读连续性证据：\n{continuity_context}\n\n" if continuity_context else "")
        + (f"{style_block}\n\n" if style_block else "")
        + (f"{style_baseline}\n\n" if style_baseline else "")
        + f"编号正文：\n{numbered}"
    )
    try:
        with usage_purpose("revise"):
            raw = await complete_chat(
                [
                    {"role": "system", "content": _PATCH_SYSTEM},
                    {"role": "user", "content": user},
                ],
                cfg,
                timeout=300,
                max_tokens=LONG_FORM_MAX_TOKENS,
                disable_reasoning=True,
            )
        result = apply_chapter_patch(body, raw)
        max_ops = max(8, len(paragraphs) // 2) if (target_words and current_words > target_words + 200) else max(4, len(paragraphs) // 4)
        if result.operations > max_ops:
            return ChapterPatchResult(body, error=f"patch-scope-too-large:{result.operations}>{max_ops}")
        return result
    except Exception as exc:  # noqa: BLE001 补丁失败保留原稿
        logger.warning("章节补丁修订失败，保留原稿: %s", exc)
        return ChapterPatchResult(body, error=str(exc))


_EXPAND_SYSTEM = """你是网文补写编辑。当前章节偏短，你只负责补写缺失内容，不重写原稿。

硬规则：
- 只输出需要插入的补充正文，不要复述或输出完整章节；
- 不改变原有段落、剧情顺序、人物关系、已发生事实和章末落点；
- 补充内容要填在现有推进中的缺口，不能另起一条无关支线；
- 用动作、对话、冲突推进和必要感官补足，不用解释、总结、重复心理或景物注水；
- 不重复已有情节，不提前揭晓后续章节；
- 补写段落同样遵守文风底线：不新增模板高频词、明喻（像/好像/仿佛/如同/宛如）、身体反应、破折号、顿号三连、重复时间量词，不用「那…」作段首句、不用「连…都/也」「不是A是B」「没有A没有B」句式；
- 对话驱动声线：补写必须包含至少 2 轮带引号的直接对话推进，不要把补写写成纯叙述、心理或总结；
- 补写字数要接近要求，宁少不爆；补完后全章总字数必须落进目标区间；
- 只输出正文，不输出标题、说明、字数统计或 markdown。
"""


def _clean_expansion_text(raw: str) -> str:
    text = _strip_code_fence(raw)
    text = re.sub(
        r"^(?:补充正文|补写正文|新增正文|以下是补充内容|以下是补写内容)[：:]\s*",
        "", text.strip(),
    )
    return text.strip()


async def expand_chapter_body(
    cfg,
    body: str,
    *,
    chapter_title: str,
    chapter_summary: str = "",
    beats: str = "",
    target_words: int,
    needed_words: int,
    style_note: str = "",
    style_profile: str = "",
    style_layer: str = "",
    style_baseline: str = "",
    continuity_context: str = "",
    author_request: str = "",
) -> ChapterExpansionResult:
    """在章末钩子之前只插入补充正文，原段落逐字保留。"""
    from app.services.text_model import LONG_FORM_MAX_TOKENS, complete_chat
    from app.services.usage_tracker import usage_purpose
    from app.services.chapter_contract import word_range_bounds
    from app.services.chapter_text import count_draft_words

    paragraphs = _split_patch_paragraphs(body)
    if not paragraphs:
        return ChapterExpansionResult(body, error="empty-body")
    if needed_words <= 0:
        return ChapterExpansionResult(body, error="nothing-needed")

    target_lo, target_hi = word_range_bounds(target_words)
    ask_lo = max(80, needed_words - 80)
    ask_hi = needed_words + 80
    prefix = "\n\n".join(paragraphs[:-1]) if len(paragraphs) > 1 else ""
    ending = paragraphs[-1]
    style_parts = [
        f"文风要求：{style_note}" if style_note else "",
        style_baseline,
        style_profile,
        _style_layer_prompt(style_layer),
    ]
    ranges = _style_vector_ranges(style_profile)
    expansion_bits: list[str] = []
    dialogue = ranges.get("dialogue_ratio")
    if dialogue and dialogue[0] >= 0.24:
        target_ratio = min(dialogue[1], max((dialogue[0] + dialogue[1]) / 2, 0.28))
        from app.services.quality_metrics import analyze_text as _analyze_text

        current_dialogue = float(_analyze_text(body).get("dialogue_ratio") or 0.0)
        if current_dialogue < dialogue[0]:
            expansion_bits.append(
                f"全章对话占比当前 {current_dialogue:.0%}，低于声线要求 {dialogue[0]:.0%}-{dialogue[1]:.0%}；"
                f"补写内容必须以带引号直接对话为主（约占补写 65% 以上、至少 3 轮一来一回），"
                f"把全章对话占比拉回 {target_ratio:.0%} 左右，不得写成整段叙述或心理独白"
            )
        else:
            expansion_bits.append(
                f"补写对白不少于补写字数的约 {target_ratio:.0%}（至少 2 轮直接引号对话，一来一回），"
                "用对话推进冲突与信息，不得用旁白/转述代替"
            )
    simile = ranges.get("simile_per_1000")
    if simile and simile[1] <= 1.0:
        expansion_bits.append("比喻 0 处（不用像/好像/仿佛/如同/宛如）")
    expansion_hard = (
        f"【补写硬指标】{'；'.join(expansion_bits)}。"
        "禁止新增模板词、段首那字、连…都/也、不是A是B、没有A没有B、重复时间量词、身体反应、顿号三连。\n"
        if expansion_bits else ""
    )
    user = (
        f"章名：《{chapter_title}》\n"
        f"本章目标总字数：{target_words} 字（全章允许 {target_lo}~{target_hi} 字）；"
        f"当前原稿 {count_draft_words(body)} 字，请补约 {needed_words} 字"
        f"（至少 {ask_lo} 字、最多 {ask_hi} 字，补完后全章必须落在 {target_lo}~{target_hi} 字内）。\n\n"
        + expansion_hard
        + (f"本章剧情与章纲：{chapter_summary}\n\n" if chapter_summary else "")
        + (f"本章节拍卡：\n{beats}\n\n" if beats else "")
        + ("\n\n".join(part for part in style_parts if part) + "\n\n" if any(style_parts) else "")
        + (f"连续性证据：\n{continuity_context}\n\n" if continuity_context else "")
        + (f"作者原始要求：\n{author_request}\n\n" if author_request else "")
        + "【原稿固定结尾（必须保留为最终结尾，补写会插在它之前）】\n"
        + f"{ending}\n\n"
        + "【原稿全文（仅供承接，不要复述）】\n"
        + body
    )
    try:
        with usage_purpose("revise"):
            raw = await complete_chat(
                [
                    {"role": "system", "content": _EXPAND_SYSTEM},
                    {"role": "user", "content": user},
                ],
                cfg,
                timeout=300,
                max_tokens=min(LONG_FORM_MAX_TOKENS, max(1200, needed_words * 3 + 400)),
                disable_reasoning=True,
            )
    except Exception as exc:  # noqa: BLE001 补写失败保留原稿
        logger.warning("章节补写失败，保留原稿: %s", exc)
        return ChapterExpansionResult(body, error=str(exc))

    expansion = _clean_expansion_text(raw)
    if len(expansion) < 80:
        return ChapterExpansionResult(body, error="expansion-too-short")
    if expansion.startswith(body[:80]) or paragraph_similarity(body, expansion) > 0.75:
        return ChapterExpansionResult(body, error="expansion-repeated-original")

    expanded = "\n\n".join(
        part for part in (prefix, expansion, ending) if part.strip()
    ).strip()
    added = count_draft_words(expanded) - count_draft_words(body)
    if added <= 0:
        return ChapterExpansionResult(body, error="expansion-added-nothing")
    return ChapterExpansionResult(expanded, added_words=added)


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
    style_layer: str = "",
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
                            + (f"{_style_layer_prompt(style_layer)}\n\n" if style_layer else "")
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


def _trim_chunk_overlap(prev_text: str, new_part: str) -> str:
    """裁掉分段续写开头对前段末尾 1~6 段的重复复读，避免分块衔接处台词/动作原地重演。"""
    from app.services.chapter_text import _canon_replay_key, _looks_synthetic_loop

    if not prev_text.strip() or not new_part.strip():
        return new_part
    prev_paras = [p.strip() for p in re.split(r"\n{2,}", prev_text) if p.strip()][-6:]
    prev_keys = [_canon_replay_key(p) for p in prev_paras if _canon_replay_key(p)]
    if not prev_keys:
        return new_part
    new_paras = [p.strip() for p in re.split(r"\n{2,}", new_part) if p.strip()]
    idx = 0
    while idx < len(new_paras):
        canon = _canon_replay_key(new_paras[idx])
        nums = re.findall(r"\d+|[一二两三四五六七八九十]+", canon)
        if 10 <= len(canon) <= 220 and not _looks_synthetic_loop(canon) and any(
            canon == pk
            or (
                len(canon) >= 22
                and nums == re.findall(r"\d+|[一二两三四五六七八九十]+", pk)
                and abs(len(canon) - len(pk)) <= max(4, len(pk) // 10)
                and SequenceMatcher(None, pk, canon).ratio() >= 0.93
            )
            for pk in prev_keys
        ):
            idx += 1
            continue
        break
    if idx == 0:
        return new_part
    return "\n\n".join(new_paras[idx:])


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


_TERMINAL_END_RE = re.compile(r"[。！？…—」”’）\.!?]$")


def _cleanup_truncated_tail(text: str) -> str:
    """兜底清除末尾因 max_tokens 触发的半句截断或未闭合引语。

    只有当正文包含正常中文句读、且末尾既不是完整终止标点也不是合法省略/破折号尾音时，
    才尝试在最后 90 字内回退到上一处完整句读或闭合并修补半残句，
    避免落库类似「“沈砚。”他说，声音不大」的断头句，同时不改动无标点纯测试桩文本。
    """
    body = (text or "").strip()
    if not body or _TERMINAL_END_RE.search(body):
        return body
    if not re.search(r"[。！？，、；：]", body):
        return body
    tail_window = body[-90:]
    last_break = max(
        tail_window.rfind("。"),
        tail_window.rfind("！"),
        tail_window.rfind("？"),
        tail_window.rfind("」"),
        tail_window.rfind("”"),
    )
    if last_break >= 0:
        candidate = body[: len(body) - len(tail_window) + last_break + 1].rstrip()
        if len(candidate) >= len(body) * 0.85 and len(body) - len(candidate) <= 85:
            # 检查回退后是否仍留未闭合左引号，若刚好落在引语结束符内外则安全返回
            if candidate.count("“") <= candidate.count("”") and candidate.count("「") <= candidate.count("」"):
                return candidate
    cleaned = re.sub(r"[，、：；,;:\s]+$", "", body)
    if not cleaned:
        return body
    if cleaned.count("“") > cleaned.count("”"):
        cleaned += "。"
        cleaned += "”"
    elif cleaned.count("「") > cleaned.count("」"):
        cleaned += "。"
        cleaned += "」"
    elif not _TERMINAL_END_RE.search(cleaned):
        cleaned += "。"
    return cleaned


_REVISE_SYSTEM = """你是网文编辑。按检查意见修订一章正文。只改与问题相关的句子，不改动剧情、人物、事件顺序和章末落点。

按以下五层顺序修订（逐层过一遍，每层只做它该做的事）：

第一层·代入感：把场外报道改成视角人物的所见所闻所感；优先用动作、对话和具体场景细节补即时情绪，身体反应只在情绪高峰处保留一处；补少量符合人物经历的人味句。不改变剧情、人物关系和章末事件。

第二层·去AI味：删模具句与AI模板词（嘴角勾起、眼中闪过一丝、眼神深邃、心中一凛、不可置信、瞳孔剧烈收缩、深吸一口气、缓缓地说、不动声色、沉吟片刻、身躯一震、倒吸一口凉气、全场死寂、空气凝滞如铁、惊涛骇浪、时间仿佛被按下暂停、杀意弥漫、行云流水、不卑不亢、话锋一转、取而代之的是、修长的手指、轮廓分明、指节泛白、喉结滚动等）、零比喻（删所有「像/仿佛/如同/好像」比喻句）、工整对照（不是A是B、连…都/也、没有A没有B）、机械排比、重复数字、档案式人物介绍、复述刚发生之事的心理活动、「那」字开头句和「他不禁/他意识到/他明白」式直白心理句；把书面腔改写为口语化大白话。保留上一层补入的动作、对话和具体细节，不要额外堆身体反应。

第三层·节奏：合并重复车轱辘对白与水段，删纯空泛解释旁白，但保留立住空间气氛、人物外貌神态、连贯动作链与心理算计的有效描写。每个场景保留进入理由、冲突变化和离开后的新局面。

第四层·对话：让每个角色的用词句长符合其职业、阶层与利益；重要对话要有攻防与潜台词，不用整齐的一问一答。

第五层·环境与心理：让环境参与线索、阻碍、身份或情绪；让心理承担判断、欲望或即时反应；删纯装饰环境和已被动作表达过的重复解释。

硬规则：只输出修订后的正文本身，不要输出任何说明、注释、修正清单或括号备注。"""

_REVISE_OVERLENGTH_SYSTEM = """你是网文编辑。当前稿严重超出硬性字数上限，必须做一次**整章压缩重写**，不是在原稿上零散删句。

硬规则：
- 保留核心事件、因果链、人物关系、必要伏笔、关键动作与章末落点；
- 合并重复场景和来回对话，删掉解释性旁白、重复心理、无功能环境、同义反复和铺垫赘肉；
- 不为缩短篇幅牺牲本章核心事件；不新增原稿没有的情节；
- 目标篇幅以用户消息里的字数硬要求为准，压到区间内并靠近中值；不得低于下限，也不要把正文截断在半章；
- 只输出压缩后的完整正文，不要输出说明、修改清单或括号备注。"""


def _plain_len(text: str) -> int:
    """提示词与正文写入共用字数口径。"""
    from app.services.chapter_text import count_draft_words

    return count_draft_words(text)


def build_revise_user_prompt(
    *,
    chapter_title: str,
    failures: list[str],
    body: str,
    style_baseline: str = "",
    target_words: int | None = None,
    extra_instruction: str = "",
    style_layer: str = "",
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
            if current_words > hi + 500:
                parts += [
                    "这是严重超长稿：请按目标字数整章压缩重写，保留完整因果链和章末钩子，"
                    "不要逐句小修，也不要为了压字数把正文截断在半章。",
                ]
    style_block = _style_layer_prompt(style_layer)
    if style_block:
        parts += ["", style_block]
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
    style_layer: str = "",
) -> str:
    """按机械检查意见修订正文（去模具句/补感知/调字数），失败返回原稿。"""
    from app.services.text_model import LONG_FORM_MAX_TOKENS, complete_chat

    try:
        from app.services.usage_tracker import usage_purpose

        current_words = _plain_len(body)
        hi = target_words + 200 if target_words else 0
        if target_words and current_words > hi + 500:
            system_prompt = _REVISE_OVERLENGTH_SYSTEM
        else:
            system_prompt = _REVISE_SYSTEM
            if target_words and current_words > hi:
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
                            style_layer=style_layer,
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


def _word_budget_block(target_words: int | None) -> str:
    """把总字数拆成写作过程中可执行的阶段预算。"""
    if not target_words or target_words <= 0:
        return ""
    opening = round(target_words * 0.15)
    development = round(target_words * 0.40)
    turn = round(target_words * 0.25)
    ending = target_words - opening - development - turn
    return (
        f"【分段字数预算（总计约 {target_words} 字）】"
        f"开场与承接约 {opening} 字；推进与冲突约 {development} 字；"
        f"转折与代价约 {turn} 字；收束与钩子约 {ending} 字。"
        "这是本章内的篇幅分配，不是四个新场景；按已有章纲分配笔墨。"
        "预算包含对白、叙述、标点和空白，不是只数汉字；不要输出阶段标题或字数说明。"
    )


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
    if data.get("atmosphere_and_appearance"):
        lines.append(f"环境氛围与人物立象：{data['atmosphere_and_appearance']}")
    if data.get("action_choreography"):
        lines.append(f"连贯动作链与场面反馈：{data['action_choreography']}")
    if data.get("mental_deduction"):
        lines.append(f"心理推演：{data['mental_deduction']}")
    if data.get("supporting_disruption"):
        lines.append(f"配角搅局与张力：{data['supporting_disruption']}")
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
    for plan in (data.get("dialogue_plan") or [])[:4]:
        if not isinstance(plan, dict):
            continue
        bits = [str(plan.get(k) or "").strip() for k in ("scene", "who", "conflict", "turn")]
        bits = [b for b in bits if b]
        if bits:
            lines.append("对话场景·" + "，".join(bits))
    if data.get("key_senses"):
        lines.append(f"关键感官：{data['key_senses']}")
    if data.get("causality"):
        lines.append(f"因果链：{data['causality']}")
    steps = data.get("writing_steps")
    for index, step in enumerate(steps[:3] if isinstance(steps, list) else [], 1):
        if isinstance(step, str) and step.strip():
            lines.append(f"写作推进{index}：{step.strip()}")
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
    target_words: int | None = None,
    style_requirements: str = "",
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
    budget_block = _word_budget_block(target_words)
    if budget_block:
        parts.append(budget_block)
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
    if style_requirements:
        parts.append(
            "【作者选中的完整文风（节拍安排也须遵守）】\n"
            f"{style_requirements}\n"
            "写作推进的开场方式、对话和信息节奏应符合这份规则；"
            "要求冲突开场时，不另安排整理档案、进门等待或环境介绍的铺垫。"
        )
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
    chapter_summary: str = "",
    style_layer: str = "",
    continuity_context: str = "",
    contract: object | None = None,
    previous_texts: list[str] | None = None,
) -> tuple[str, dict]:
    """写后质量门：机械硬规则 + LLM 五维评分；不达标则定向修订一次。

    整体 try/except 包住：质量评估本身挂了绝不阻断写章主流程，只 warning 并返回原稿。
    返回 (可能已修订的 body, 质量报告 dict)。
    """
    from app.services.chapter_quality import build_quality_rubric
    from app.services.chapter_contract import build_chapter_contract
    from app.services.chapter_quality_controller import QualityPolicy, should_repair
    from app.services.chapter_quality_pipeline import (
        evaluate_with_continuity,
        normalize_body_for_quality,
        repairable_failures,
        repair_chapter_once,
    )

    report = {"mech_failures": [], "rubric": None, "revised": False, "error": None}
    try:
        # 有真实契约就用真实契约；只有直连路径没有上下文时才退化为最小契约。
        if contract is None:
            contract = build_chapter_contract(story_id=0, chapter_number=1, bp={}, bible={}, target_words=target)
        # 与对话主链共用同一套确定性后处理 + 跨章评估（见 chapter_quality_pipeline）。
        if body:
            normalized = normalize_body_for_quality(
                body,
                contract=contract,
                include_canon_fix=False,
                previous_texts=previous_texts,
            )
            body, snapshot = normalized.body, normalized.snapshot
        else:
            snapshot, _ = evaluate_with_continuity(
                body, contract=contract, previous_texts=previous_texts,
            )
        failures = repairable_failures(snapshot, limit=6)
        report["mech_failures"] = failures

        # LLM 五维评分；失败仅 warning，不阻塞（机械硬规则已兜底）。
        try:
            # 修 bug（2026-09-19 对抗性审查发现）：原调用漏传必填的 cfg（签名 5 参），
            # 于是这里必然抛 TypeError → 被下面的 except 吞成 warning →
            # **LLM 五维质量门从未真正运行过**（哪怕调用方 run_quality_gate=True）。
            rubric = await build_quality_rubric(
                chapter_title, body, chapter_summary, target, cfg
            )
        except Exception as exc:
            logger.warning("质量门 LLM 评分失败（不影响正文）: %s", exc)
            rubric = None
        report["rubric"] = rubric

        # 模型总分只作编辑参考，修复准入与回归走和主写作链路相同的控制器与共享流水线。
        if not should_repair(snapshot)[0]:
            return body, report
        outcome = await repair_chapter_once(
            cfg,
            body,
            snapshot,
            contract=contract,
            target=target,
            chapter_title=chapter_title,
            chapter_summary=chapter_summary,
            failures=failures,
            style_layer=style_layer,
            continuity_context=continuity_context,
            previous_texts=previous_texts,
            policy=QualityPolicy.auto_chapter(),
            judge="auto",
            max_failures=8,
        )
        report["decision"] = outcome.reason
        if outcome.accepted:
            body = outcome.body
            report["mech_failures"] = [item.message for item in outcome.snapshot.items]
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


_STYLE_VECTOR_LINE_RE = re.compile(r"【声音家族[^】]*】([^\n]+)")


def _style_vector_ranges(style_profile: str) -> dict[str, tuple[float, float]]:
    """解析 style_profile 的「声音家族（唯一数值口径）」区间，供提示强化/段落塑形复用。"""
    match = _STYLE_VECTOR_LINE_RE.search(style_profile or "")
    if not match:
        return {}
    ranges: dict[str, tuple[float, float]] = {}
    for chunk in match.group(1).split(","):
        if "=" not in chunk:
            continue
        key, _, raw = chunk.strip().partition("=")
        m = re.fullmatch(r"([\d.]+)-([\d.]+)", raw.strip())
        if m:
            ranges[key.strip()] = (float(m.group(1)), float(m.group(2)))
    return ranges


def _opening_hard_rule(style_profile: str) -> str:
    """从文风快照里识别「开篇必须冲突/人物入画」的强钩子要求，转成首段硬提示。"""
    text = style_profile or ""
    if any(
        marker in text
        for marker in (
            "第一段（前三句内）",
            "开篇 50 字内",
            "opening_type=conflict_dialogue",
            "hook_in_first_sentences",
        )
    ):
        return (
            "正文第一句必须直接出现人物（姓名或称呼）并带出对白、行动冲突或异常；"
            "禁止用门/窗/天气/光线/环境声/推门动作开篇（环境光影最多半句）。"
        )
    return ""


def _ending_hard_rule(style_profile: str) -> str:
    """从文风快照里识别章末钩子要求，转成最后一段的硬提示。"""
    text = style_profile or ""
    if any(
        marker in text
        for marker in ("结尾必须是留悬念的钩子对话", "hook_dialogue", "ending_type=hook_dialogue")
    ):
        return (
            "最后 240 字内必须有直接引号对白收尾，最后一句停在未决问题、反转或刚揭示的证据上；"
            "禁止总结、抒情、展望收束。"
        )
    if any(marker in text for marker in ("结尾停在未完成", "ending_type=unfinished", "hook_in_first_sentences")):
        return "最后一句停在未完成动作、选择、刚出现的证据或一句没说完的话上，禁止总结收束。"
    return ""


def _style_system_rules(style_profile: str) -> str:
    """声线硬规则（系统级，比埋在长 user prompt 里更容易被模型遵守）。"""
    ranges = _style_vector_ranges(style_profile)
    bits: list[str] = [
        "机械句式红线：不要用「那…」作段首句（全章最多 1 处）；不用「连…都/也」"
        "「不是A是B」「没有A没有B」句式；不写「指节泛白/瞳孔微缩/深吸一口气」等模板词；"
        "同一时间量词（一遍/一步/两秒/十分钟）不要重复堆叠；少用「猛地/轻轻/微微/瞬间」等高频副词，"
        "情绪改用具体动作、停顿或对白带出。"
    ]
    simile = ranges.get("simile_per_1000")
    if simile and simile[1] <= 1.0:
        bits.append(
            "本声线低比喻：全文尽量不用「像/好像/仿佛/如同/宛如」等明喻，"
            "直接写动作、物件、声音；不要用「像是……」补充解释动作或神态。"
        )
    dialogue = ranges.get("dialogue_ratio")
    if dialogue and dialogue[0] >= 0.24:
        mid = (dialogue[0] + dialogue[1]) / 2
        bits.append(
            f"本声线对话驱动：冲突与信息用带引号对白演出来，对白占比目标 "
            f"{dialogue[0]:.0%}-{dialogue[1]:.0%}（瞄准 {mid:.0%}）；连续叙述不超过两段。"
        )
    para = ranges.get("paragraph_len_median")
    if para and para[1] <= 28:
        bits.append("本声线短段落：多数段落 1-2 句、20 字上下，动作或对白后即换段。")
    if not bits:
        return ""
    return "【声线硬规则（本段必须遵守）】\n" + "\n".join(f"- {bit}" for bit in bits)


def _style_targets_hint(style_profile: str) -> str:
    """从文风 profile 的「声音家族（唯一数值口径）」行提取一段短硬指标，放到每块指令末尾。

    模型对埋在长 prompt 中间的百分比不敏感；把同一份单源数值挪到最近的 task 末尾，
    让「这次写的段落/对话差多少」成为可感知的即时要求（不再另起一套数字）。
    """
    match = _STYLE_VECTOR_LINE_RE.search(style_profile or "")
    if not match:
        return ""
    keep = {
        "dialogue_ratio": True,
        "paragraph_len_median": False,
        "short_para_ratio": True,
        "avg_sentence_len": False,
        "simile_per_1000": False,
    }
    parts: list[str] = []
    for chunk in match.group(1).split(","):
        if "=" not in chunk:
            continue
        key, _, raw = chunk.strip().partition("=")
        key = key.strip()
        if key not in keep:
            continue
        raw = raw.strip()
        if keep[key] and re.fullmatch(r"[\d.]+-[\d.]+", raw):
            low, high = (float(v) for v in raw.split("-"))
            raw = f"{low:.0%}-{high:.0%}"
        if key == "paragraph_len_median":
            raw = f"{raw} 字"
        elif key == "avg_sentence_len":
            raw = f"{raw} 字"
        elif key == "simile_per_1000":
            raw = f"≤{raw.split('-')[-1]}/千字"
        label = {
            "dialogue_ratio": "对话占比",
            "paragraph_len_median": "段落中位",
            "short_para_ratio": "短段占比",
            "avg_sentence_len": "平均句长",
            "simile_per_1000": "比喻",
        }[key]
        parts.append(f"{label} {raw}")
    return "；".join(parts)


def _chunk_style_guidance(
    *,
    literary: bool,
    style_note: str = "",
    style_profile: str = "",
    style_layer: str = "",
    genre: str = "",
) -> str:
    """分段写作提示：提醒遵守已选文风的节奏与配比。

    2026-12-14：旧实现按题材关键词硬编码「先立光线冷暖 / 天地气机 / 定场氛围 62%-78%
    / 对话 28%-36%」等，会直接覆盖用户选中的文风包；现在所有具体参数只来自
    style_profile/style_layer（建书快照 + 文风包 + 声音家族 + 范例），这里只做
    一条中性的连贯性提醒 + 把单源数值放到最近任务末尾。
    """
    if (style_layer or "").strip() or (style_profile or "").strip():
        text = (
            "严格贴合前文指定的文风参数与句段呼吸（开篇方式、对话配比、段落与句长以该文风为准）；"
            "承接上一段继续推进，不重开篇，不另起一套节奏；不用空洞旁白总结。"
        )
        targets = _style_targets_hint(style_profile)
        if targets:
            text += f" 本次写法硬指标：{targets}；偏离指标视为不合格，开篇/结尾按文风模板执行。"
        ranges = _style_vector_ranges(style_profile)
        paragraph = ranges.get("paragraph_len_median")
        if paragraph and paragraph[1] <= 28:
            text += " 段落短促：多数段落 1-2 句，停在动作或对白后即换段，不要连续长段散文。"
        simile = ranges.get("simile_per_1000")
        if simile and simile[1] <= 1.0:
            text += " 比喻硬约束：能直写就直写，禁止用「像/好像/仿佛/如同/宛如」打比方，尤其不要用「像是……」解释动作或神态。"
        dialogue = ranges.get("dialogue_ratio")
        if dialogue and dialogue[0] >= 0.24:
            text += " 对话驱动：每个场景至少两轮直接对话，连续叙述不超过两段，用对白推进冲突与信息。"
        return text
    if literary:
        return (
            "严格贴合前文指定的文风参数、句段节奏与视角；"
            "入场先立器物光影与人物仪态，再用具体动作链、神态细节与符合身份的对话（或留白）推进本段，"
            "不用空洞旁白总结，不堆砌重复身体反应。"
        )
    return (
        "按前文指定文风继续推进本段：对话、动作、心理与环境按文风参数取舍，"
        "承接上一段，不重开篇；不用空洞旁白总结，不堆砌重复身体反应。"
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
    style_baseline: str = "",
    style_reference: str = "",
    is_first_chapter: bool = False,
    mode_rules: str = "",
    literary: bool = False,
    target_words: int | None = None,
    contract_block: str = "",
    contract: object | None = None,
    on_chunk=None,
    run_quality_gate: bool = True,
    protagonist_name: str = "",
) -> str:
    """流式生成一章正文，返回完整纯文本。

    anchors：世界观锚点（角色卡/未收伏笔/活跃冲突/近期事件），由调用方从
    记忆图谱聚合后传入——写前锚定，防止长文越写越飘。
    beats：节拍卡（时间/情绪/人物信息权限/道具状态/因果链），先锁事实再写正文。
    style_profile：作者样章提取的文风配方（自然语言），非空时注入为硬约束。
    style_layer：风格层模板（prompt_templates，作者选择/自定义），注入为风格指令；
    叠加在系统硬约束与去AI味规则之上，不与节拍卡/锚点冲突。
    style_baseline：该书已有章节统计出的文风基准（句长/对话密度/标点/段落），
    写作时必须贴近；它不替代文风模板，只防止模型把书写成通用 AI 腔。
    style_reference：作者过去章节的一小段原文，作为 few-shot 模仿样本，不抄内容。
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
            "只展开本章已规划的阻碍、选择、行动和后果，不借用后续章节事件。"
            "目标包含叙述、对白、标点和空白；不要把目标当成仅汉字数再额外增加对白。"
            "不要用重复解释、重复心理或无关景物凑字数。"
        )
        parts.append(_word_budget_block(target_words))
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
        elif (style_layer or "").strip() or (style_profile or "").strip():
            # 有文风包/样章时不再套通用「黄金三章」模板：开篇方式归文风（强钩子/冷峻悬疑
            # 的开场完全不同），只保留跨声线的首章底线（人物/冲突落地、不堆设定）。
            parts.append(
                "【首章开局】\n"
                "- 开篇方式（冲突对话 / 现场动作 / 氛围悬念等）以所选文风与文风范例为准，不另套通用模板\n"
                "- 前 500 字内让人物、冲突或异常与核心悬念落地；不让人物站着轮流解释设定，人名不超过 3 个、地名不超过 1 个\n"
                "- 章末让主角做成一件具体的事，或停在未完成的选择/刚出现的证据上（按文风结尾要求）"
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
    if style_baseline:
        parts.append(f"【本书文风基准（优先贴近，不要改成通用书面语）】\n{style_baseline}")
    if style_reference:
        parts.append(
            "【文风样本（只学句长、对话密度、段落节奏、口语和叙述方式，"
            "不照抄情节或句子）】\n"
            f"{style_reference}"
        )
    if style_profile:
        parts.append(
            "【文风要求（建书选中的文风包 + 声音家族；开篇方式、对话配比与句段节奏以本份为底，若另有叠加模板则模板优先）】\n"
            f"{style_profile}"
        )
    if style_layer:
        parts.append(
            "【文风模板（作者最后一次选择，唯一文风依据，必须逐条遵守；"
            "与事实/人物锚点冲突时以事实为准）】\n"
            f"{style_layer}"
        )
    if genre:
        parts.append(f"题材基调：{genre}")
    if audience:
        parts.append(f"目标读者：{audience}")
    if guidance:
        parts.append(f"作者对本章的额外要求：{guidance}")
    if author_request:
        parts.append(f"作者原始请求（本章内容约束优先；工具操作由调用方执行，不写入正文）：\n{author_request}")

    if target_words and target_words > 0:
        parts.append(
            f"【交稿前核对】整章约 {target_words} 字，上限 {target_words + 200} 字，"
            "进入收尾预算时只完成本章落点，不再追加第二个反转或新场景。只交正文。"
        )
    user_content = "\n\n".join(parts)
    min_words = max(target_words - 200, 1) if target_words and target_words > 0 else WRITER_WORD_TARGET_MIN
    max_words = target_words + 200 if target_words and target_words > 0 else WRITER_WORD_TARGET_MAX
    collected: list[str] = []
    from app.services.usage_tracker import usage_purpose
    from app.services.chapter_text import count_draft_words

    # 字数反馈发生在初稿生成中，不重写已生成段落。长章分块以避免单次输出截断。
    part_count = (
        min(16, max(3, math.ceil(target_words / 1400)))
        if target_words and target_words >= 1000 else 2 if target_words else 1
    )
    messages = [{"role": "user", "content": user_content}]
    requested_words = 0

    # 成本可视化：这是「写正文」，整章耗时最长的那一次调用（含内部重试与退避）
    with usage_purpose("draft"):
        part_index = 0
        while part_index < part_count:
            current = "\n\n".join(collected)
            written = count_draft_words(current)
            # 自适应段数坍缩：若前面段落严重超写导致剩余预算不足以撑起多个中段（如 Ch7 段1=1478/2000），
            # 直接把余下所有分段并成 1 个收尾段，避免强跑 2 个微段再多写近千字触发整章丢弃。
            if target_words and part_index > 0:
                remaining_after = target_words - written
                if remaining_after <= -220:
                    logger.info(
                        "连续初稿[%s] 前段已足额/微超（written=%d target=%d），提前收束避免继续超写",
                        chapter_title, written, target_words,
                    )
                    break
                if (part_count - part_index) >= 2 and remaining_after <= max(520, round(target_words * 0.45)):
                    part_count = part_index + 1

            remaining_parts = part_count - part_index
            remaining = max(80, (target_words or 0) - written)
            # 用本章已经观察到的偏长/偏短比例校准下一段请求，避免各段误差相加。
            scale = max(0.8, min(1.6, written / requested_words)) if requested_words else 1.0
            part_target = max(80, round(remaining / remaining_parts / scale))
            if target_words and remaining_parts == 1 and part_index > 0 and remaining >= 200:
                # 终段留 ~12% 冗余给模型的自然扩写倾向，防前段略超+终段微超一起顶穿 +200/+240 字数硬门。
                part_target = max(120, min(part_target, round(remaining * 0.88)))
            if target_words:
                final = remaining_parts == 1
                max_final_words = max(120, (target_words + 200) - written)
                if final and target_words - written <= 120:
                    task = (
                        "【关键收尾控字】前文已接近或略超目标字数，请仅用约 100~180 字直接收束本章结尾与钩子，"
                        "绝不再铺陈新桥段或重写前文已发生的场景/告别/来访/追问，不再拖长对话。"
                    )
                else:
                    task = (
                        f"完成节拍卡中尚未完成的本章落点与结尾：只补写本章尚未完成的关键结果与章末钩子（须对照「本章剧情」大纲写实落地的核心事件/抓捕/真相/最终去向，绝不遗漏）；"
                        f"对话历史里已经发生的场景、对白、追问、告别一律不得重写（不要重写第二次来访、第二次追问或第二次离开）；"
                        f"若主要事件已经完成，只用约 150~300 字收束落点并留下未完钩子。"
                        f"全章总字数硬上限 {target_words + 200} 字，"
                        f"目前已有 {written} 字，本结尾段写到 {part_target} 字左右即可落下钩子或收束停笔，"
                        f"绝不能超过 {max_final_words} 字；不写下一章内容。"
                        if final else
                        "按本章因果链继续展开尚未写到的行动、阻碍与选择；"
                        "严禁重写对话历史里已经发生的场景、对白、追问或发现（不要用换一种说法把前文场景再演一遍）；"
                        "这次不要完成章末钩子，不提前耗尽后面的情节。"
                    )
                step = re.search(rf"写作推进{part_index + 1}[：:]([^\n]+)", beats) if part_count == 3 else None
                if step and not (final and target_words - written <= 120):
                    task += f"本次推进任务：{step.group(1).strip()}。"
                hard_bits: list[str] = []
                if part_index == 0:
                    opening_rule = _opening_hard_rule(style_profile)
                    if opening_rule:
                        hard_bits.append(f"开篇：{opening_rule}")
                if final:
                    ending_rule = _ending_hard_rule(style_profile)
                    if ending_rule:
                        hard_bits.append(f"结尾：{ending_rule}")
                voice_ranges = _style_vector_ranges(style_profile)
                dialogue_range = voice_ranges.get("dialogue_ratio")
                if dialogue_range and dialogue_range[0] >= 0.24:
                    # 模型实测常低于目标约 8~12 个百分点：把本段目标抬到区间中值，
                    # 而不是贴着下界（urban 35-55% 过去只要求 39%，落稿常在 30%）。
                    target_ratio = min(
                        dialogue_range[1],
                        max((dialogue_range[0] + dialogue_range[1]) / 2, 0.28),
                    )
                    quota = max(40, round(part_target * target_ratio))
                    rounds = max(2, round(part_target / 130))
                    hard_bits.append(
                        f"对白：至少 {rounds} 轮直接对话，引号内对白不少于约 {quota} 字"
                        f"（占本段约 {target_ratio:.0%} 以上），用对白推进冲突与信息，不要改成转述"
                    )
                simile_range = voice_ranges.get("simile_per_1000")
                if simile_range and target_words:
                    max_similes = max(1, round(target_words * simile_range[1] / 1000))
                    hard_bits.append(
                        f"比喻：全章明喻（像/好像/仿佛/如同/宛如）总数最多约 {max_similes} 处，"
                        "能直写就直写，不要用「像是……」补充解释动作或神态"
                    )
                body_range = voice_ranges.get("body_reaction_per_1000")
                if body_range and target_words:
                    max_body = max(1, round(target_words * body_range[1] / 1000))
                    hard_bits.append(
                        f"身体反应：全章最多约 {max_body} 处，情绪改用动作、停顿或对白带出"
                    )
                hard_line = (
                    f"【本段硬指标（优先满足）】{'；'.join(hard_bits)}。\n"
                    if hard_bits else ""
                )
                task += _chunk_style_guidance(
                    literary=literary,
                    style_note=style_note,
                    style_profile=style_profile,
                    style_layer=style_layer,
                    genre=genre,
                )
                lo_hint = max(40, part_target - 70)
                hi_hint = part_target + 70
                _last_line_raw = re.split(r"(?<=[。！？!?…”」])\s*", current.strip())
                _last_line = (_last_line_raw[-1] if _last_line_raw else "")[-55:].strip()
                _no_replay_tail = (
                    f"上一段末尾刚写到「{_last_line}」，紧接下一秒继续发展，严禁用换句话的方式重演这一动作或复述前段担忧；"
                    if _last_line else
                    "承接刚才最后一句，严禁复述上一轮末尾的动作或对白、"
                )
                messages.append({"role": "user", "content": (
                    f"【连续初稿 {part_index + 1}/{part_count}】程序已计数 {written} 字，"
                    f"整章目标 {target_words} 字；本次只新增约 {part_target} 字"
                    f"（{lo_hint}~{hi_hint} 字，含标点和空白）。\n"
                    f"{hard_line}{task}{_no_replay_tail}不重新开篇、不输出小标题或阶段说明。"
                    "每次停在完整自然段末。此前正文保持原样，只输出新增正文。"
                )})
            chunks: list[str] = []
            part_system = _WRITER_SYSTEM.format(
                min_words=max(40, part_target - 70) if target_words else min_words,
                max_words=part_target + 70 if target_words else max_words,
                style_hard=_style_system_rules(style_profile),
                narrative=NARRATIVE_RULES,
                deai_style=(
                    STYLE_RULES_BASE
                    if (style_layer or style_profile or style_note)
                    else STYLE_RULES
                ),
            )
            if collected and on_chunk:
                on_chunk("\n\n")
            if target_words:
                # 留足收尾 token 余量，避免最后半句或收尾引语被 max_tokens 截断
                if remaining_parts == 1 and part_index > 0:
                    chunk_max_tokens = min(LONG_FORM_MAX_TOKENS, max(780, round(part_target * 1.9) + 240))
                else:
                    chunk_max_tokens = min(LONG_FORM_MAX_TOKENS, max(900, round(part_target * 1.9) + 260))
            else:
                chunk_max_tokens = LONG_FORM_MAX_TOKENS
            async for delta in stream_with_system(
                messages,
                cfg,
                system_prompt=part_system,
                timeout=300,
                first_token_timeout=180,
                max_tokens=chunk_max_tokens,
                disable_reasoning=True,
            ):
                chunks.append(delta)
                if on_chunk:
                    on_chunk(delta)
            part = _strip_code_fence("".join(chunks))
            if not part.strip():
                from app.exceptions import UpstreamError

                raise UpstreamError("章节分段生成返回空内容，未提交不完整初稿")
            if collected:
                part = _trim_chunk_overlap("\n\n".join(collected), part)
            if part.strip():
                collected.append(part)
            requested_words += part_target
            logger.info(
                "连续初稿[%s] 段=%d/%d 请求=%d 实际=%d 累计=%d 校准=%.2f",
                chapter_title, part_index + 1, part_count, part_target,
                count_draft_words(part), count_draft_words("\n\n".join(collected)), scale,
            )
            messages.append({"role": "assistant", "content": part})
            part_index += 1

    from app.services.chapter_text import (
        cap_narrative_dashes,
        dedup_repeated_paragraphs,
    )

    raw_body = _strip_code_fence("\n\n".join(collected))
    raw_body, _ = dedup_repeated_paragraphs(raw_body)
    # 段落长度交给作者选中的文风：只对短段型声线在句末边界塑形（不改字词），
    # 冷峻/文学/古典的中长段声线保持原状。
    ranges = _style_vector_ranges(style_profile)
    if ranges:
        from app.services.chapter_text import shape_paragraphs_for_style

        para_range = ranges.get("paragraph_len_median")
        short_range = ranges.get("short_para_ratio")
        if para_range and short_range:
            raw_body, _ = shape_paragraphs_for_style(
                raw_body,
                paragraph_median_max=para_range[1],
                short_para_min=short_range[0],
            )
    if _opening_hard_rule(style_profile):
        from app.services.chapter_text import merge_environment_opening

        raw_body, _ = merge_environment_opening(raw_body, hero=protagonist_name)
    raw_body, _ = cap_narrative_dashes(raw_body)
    raw_body = _cleanup_truncated_tail(raw_body)

    if not run_quality_gate:
        return raw_body

    # ── 写后质量门（落库前，正文已成功产出）：不达标触发一次定向修订 ──
    # 整体由 _run_quality_gate 内部 try/except 包住，质检异常只 warning，绝不阻断落库。
    try:
        previous_for_gate = prev_source_excerpt or prev_ending or ""
        gated_body, qreport = await _run_quality_gate(
            cfg, raw_body,
            chapter_title=chapter_title,
            target=target_words,
            chapter_summary=chapter_summary,
            contract=contract,
            style_layer=style_layer or style_profile or style_note,
            continuity_context=anchors,
            previous_texts=[previous_for_gate] if previous_for_gate else None,
        )
        _log_quality(chapter_title, qreport)
        return gated_body
    except Exception as exc:
        # 极端兜底：质量门主流程崩溃也不能影响正文返回（返回原稿）。
        logger.warning("质量门主流程异常（已忽略，返回原稿）: %s", exc)
        return raw_body
