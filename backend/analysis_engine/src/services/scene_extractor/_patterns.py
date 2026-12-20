from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import re
_scene_cache: dict[str, dict[int, list[dict]]] = {}  # novel_id -> {chapter_num -> scenes}
_NARRATOR_TRANSITION = re.compile(
    r"^(?:却说|话说|且说|再说|单说|单表|再表|且表|却表|话表|"
    r"且不说|再不说|暂不说|只说|先说|后说|"
    r"却道是|正是|有诗为证|有词为证|"
    r"欲知后事|未知|毕竟)"
)
_SCENE_CLOSURE = re.compile(
    r"(?:不在话下|按下不表|暂且不提|此处不提|不必细说|不必多言|"
    r"言归正传|闲话少叙|闲言少叙|此是后话|容后再叙|"
    r"后事如何|且听下回|这且不说|不[在题])[。，。,]?"
)
_CHAPTER_ENDING = re.compile(
    r"^(?:毕竟|欲知后事|且听下回|正是|有诗为证|未知)"
)
_TIME_JUMP = re.compile(
    r"^(?:次日|翌日|明日|隔日|过了[一二三四五六七八九十百千数几]?[日天年月]|"
    r"[一二三四五六七八九十]日后|数日后|[一二三四五六七八九十百千]年后|"
    r"是[日夜晚]|当[夜晚日]|那[日夜晚天]|到了[第那]|"
    r"翌[日晨]|清[晨早]|黄昏|傍晚|入夜|深夜|半夜|三更|"
    r"天[明亮]|天色[微渐]|日[出落]|月[上升]|"
    r"过了[一数几]会[儿]?|过了半[天晌日]|"
    r"又过了|时光荏苒|光阴似箭|"
    r"不[多觉][久时]|转眼[间之]?|不一[会时日]|须臾|片刻之?后|少顷|"
    r"一日|这一日|忽一日|有一日|"
    r"却早过了|不觉[过已]了|不觉倏)"
)
_TIME_WEAK = re.compile(
    r"^(?:当[时下]|此时|这时|彼时|那时|"
    r"少[时顷]间|一[时连]间)"
)
_INTERNAL_TIME_JUMP = re.compile(
    r"(?:。|，|；)(?:一日[，,。]|这一日|忽一日|有一日|"
    r"却早过了|不觉[已过]了[一二三四五六七八九十百千数几]+[年月日]|"
    r"何期有[一二三四五六七八九十百千数几]+[年月日载百])"
)
_SCENE_OPENING = re.compile(
    r"^(?:但见|只见|来到|行至|进入|走进|来至|赶到|回到|去到|"
    r"走到|飞到|奔到|到了|到得|径[直奔往]|一路|"
    r"忽[然见听闻]|猛然|突然|蓦然|陡然|倏然|"
    r"原来|不想|不料|谁[知想料]|哪[知想料]|"
    r"好[猴行大圣]|这[猴行大圣]|那[猴行大圣]|"
    r"这一去|也是他|正[是行走说])"
)
_TIME_MORNING = re.compile(
    r"清[晨早]|早[上晨间]|天[明亮]|晨[光曦]|旭日|日出|卯时|辰时|拂晓|黎明|破晓"
)
_TIME_NOON = re.compile(
    r"午[时后间]|正午|中午|日[正中]|巳时|午时|晌午|日头正"
)
_TIME_EVENING = re.compile(
    r"黄昏|傍晚|日落|日[暮薄]|夕[阳照]|申时|酉时|薄暮|暮色"
)
_TIME_NIGHT = re.compile(
    r"[深半]夜|入夜|夜[间里晚色深幕]|月[色光上]|星[光辰]|三更|"
    r"戌时|亥时|子时|丑时|寅时|漆黑|灯火"
)
_TONE_BATTLE = re.compile(
    r"杀[了来去死过将]|打[了来去将杀斗]|[大激鏖]战|恶斗|"
    r"一[刀剑枪棒拳掌]|交[手战锋]|厮[杀打]|"
    r"攻[击打]|抵[挡御]|格[挡斗]|流血|负伤|怒[吼喝骂]|"
    r"砍[了去来]|刺[了去来]|挡[了住开]"
)
_TONE_SAD = re.compile(
    r"[哭泣悲伤]|落[泪下]泪|流泪|痛[哭苦]|悲[痛伤戚]|哀[伤痛号]|"
    r"凄[惨凉]|惨|伤心|难过|感[伤怀]"
)
_TONE_HAPPY = re.compile(
    r"[笑喜乐]|欢[喜乐笑]|高兴|快[乐活]|大喜|开心|"
    r"庆[祝贺]|贺|喜悦|欣喜|兴奋"
)
_TONE_TENSE = re.compile(
    r"紧张|危[急险]|急[忙切]|惊[恐慌险惧吓]|恐[惧怖]|"
    r"[逃跑躲闪藏]|追[赶杀来]|险[些要]|命悬|千钧一发|"
    r"心[惊慌跳]|冷汗|倒吸|不[妙好敢]"
)
_DIALOGUE_STARTERS = ("\u201c", "\u300c", "\"", "\u2018", "\u300e")


def _is_dialogue(para: str) -> bool:
    """Check if a paragraph starts as dialogue."""
    return para.startswith(_DIALOGUE_STARTERS)


def _count_dialogue(paragraphs: list[str]) -> int:
    """Count paragraphs that look like dialogue."""
    return sum(1 for p in paragraphs if _is_dialogue(p))
