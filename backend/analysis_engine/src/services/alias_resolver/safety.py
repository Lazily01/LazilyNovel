"""别名安全性过滤（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.services import name_authority


# ── Unsafe alias filter ───────────────────────────
# These terms are contextual — they refer to different people depending on
# who is speaking or which chapter we're in. Using them as Union-Find keys
# creates false bridges that merge unrelated character groups.

_KINSHIP_TERMS = frozenset({
    # Direct family
    "哥哥", "弟弟", "姐姐", "妹妹", "妈妈", "爸爸", "爸", "妈",
    "父亲", "母亲", "儿子", "女儿", "妻子", "丈夫", "老婆", "老公",
    "媳妇", "婆婆", "公公", "岳父", "岳母", "丈人", "老丈人",
    "嫂子", "弟媳", "弟媳妇", "姐夫", "妹夫",
    "爷爷", "奶奶", "外公", "外婆", "外爷", "祖母", "老祖母",
    "孙子", "孙女", "外孙", "外孙女", "小外孙",
    "侄子", "侄女", "侄儿", "外甥", "女婿", "侄女婿",
    "老伴", "新郎", "新娘",
    # Ranked kinship
    "大哥", "二哥", "三哥", "四哥", "五哥", "大姐", "二姐", "三姐",
    "大嫂", "二嫂", "三嫂", "大叔", "二叔", "三叔",
    "大婶", "二婶",
    # Informal kinship
    "哥", "弟", "姐", "妹",
    "他哥", "他弟", "他姐", "他妹", "他妈", "他爸",
    "她哥", "她弟", "她姐", "她妹", "她妈", "她爸",
    "你哥", "你弟", "你姐", "你妹", "你妈", "你爸",
    "我哥", "我弟", "我姐", "我妹", "我妈", "我爸", "我嫂",
    "他奶", "她奶", "少安他奶",
    # Classical Chinese kinship/address — shared across characters, create false bridges
    "兄弟", "兄长", "贤弟", "贤侄", "贤妹", "贤婿",
    "嫂嫂", "娘子", "婆娘", "夫人", "小姐", "姑娘", "娘",
    "叔叔", "伯伯", "伯父", "叔父", "舅舅", "舅父",
    "爹爹", "爹", "老爹", "老娘", "亲娘", "干爹", "干娘",
    "义兄", "义弟", "义父", "义母", "义子", "义女",
    "恩人", "恩公", "恩师",
    # Royal/imperial kinship — different kings/queens across chapters
    "父王", "母后", "王后", "太后", "皇后", "王母", "太子",
    "王爷", "王妃", "驸马", "公主", "殿下", "陛下",
    # Generic address terms used for multiple people — major bridge causes
    "阿哥", "阿弟", "阿妹", "阿姐",
    "大郎", "二郎", "三郎", "四郎", "五郎", "六郎", "七郎",
    "浑家", "老母", "老身", "婆子", "老婆子",
    "太公", "老太公",
})

_GENERIC_PERSON_ALIASES = frozenset({
    # Age/gender generics
    "老人", "老汉", "老人家", "老太太", "老奶奶", "老将", "老首长",
    "老儿", "老者", "老翁", "老丈", "老官", "老先生",
    "青年", "少年", "小子", "大小子", "二小子", "男人", "女人",
    "小家伙", "小伙子", "胖小子", "男娃娃", "女娃娃",
    "妇人", "妇女", "女子", "那女子", "那妇人", "那女人",
    "汉子", "大汉", "壮汉", "那汉", "那大汉", "黑大汉",
    "少女", "丫头", "丫鬟", "侍女", "侍儿", "婢女",
    "小的", "小人", "在下", "晚辈", "小生",
    "那人", "此人", "其人", "何人", "某人",
    "来人", "路人", "行人", "过客", "客人", "客官",
    # Role/title generics — shared across many characters
    "队长", "副书记", "副主任", "主任", "专员", "助手", "老师傅",
    "饲养员", "公派教师", "县领导", "高参",
    "好汉", "壮士", "英雄", "义士", "豪杰", "勇士",
    "军士", "军汉", "军校", "士兵", "兵丁", "喽啰", "小喽啰",
    "差人", "差役", "官差", "公差", "衙役", "捕快",
    "和尚", "僧人", "道士", "道人", "先生", "秀才", "书生",
    "大官人", "官人", "相公", "员外", "财主", "大户",
    "头领", "头目", "首领", "寨主", "山大王",
    "店家", "店主", "小二", "店小二", "酒保",
    "庄主", "庄客", "农夫", "猎户", "渔夫", "樵夫",
    "使者", "信使", "探子", "细作",
    # Classical Chinese deictics — refer to different people per chapter
    "那厮", "这厮", "那泼贼", "那贼", "泼贼", "贼人", "贼子",
    "那泼怪", "那泼物", "泼才",
    "这位", "那位", "此人", "这人", "那人",
    # Collective/vague
    "众人", "其他人", "旁人", "大家", "孩子", "孩子们", "娃娃",
    "老干部", "妇女主任",
    "众好汉", "众兄弟", "众将", "众军", "众头领",
    "众位", "诸位", "各位", "列位",
    # Fantasy/wuxia/xianxia contextual generics — refer to different entities per chapter
    "妖精", "妖怪", "妖魔", "妖王", "妖邪", "妖仙", "妖",
    "那怪", "泼怪", "泼物", "泼猴", "怪物", "老妖",
    "大王", "洞主", "小妖", "众妖", "众怪", "群怪",
    "女婿", "上仙", "大仙", "仙长", "真人",
    "孽畜", "畜生",
    # Xianxia address terms — used for ANY cultivator, major bridge cause
    "前辈", "晚辈", "小友", "道友", "仙子", "仙师",
    "公子", "少爷", "大爷", "老大",
    "老夫", "妾身", "本人", "在下", "小生", "老奴",
    "仁兄", "兄台", "阁下", "对方",
    "此子", "此女", "此人", "那人",
    "逆徒", "小徒", "弟子", "记名弟子",
    "主人", "夫君", "圣子",
    "师叔", "师侄", "师伯",
    # Pronouns / deictics — can refer to anyone
    "我们", "我等", "他们", "她们", "他", "她",
    # Collective kinship — refer to groups, not individuals
    "儿孙", "子侄",
    # Insults/pejoratives — used for many different characters
    "淫妇", "贱人", "贼配军", "奸夫", "奸贼", "逆贼", "反贼",
    # Generic self-references (classical Chinese "I/me")
    "老身", "寡人", "酒家", "洒家", "老子", "小可",
    # Generic role terms shared across many officials/characters
    "公人", "统制官", "太守", "府尹",
    "天子", "圣上", "皇帝", "皇上", "官家", "万岁",
    "使女", "伴当", "店主人", "小二哥",
    "军师", "国师", "院长", "副先锋", "节度使", "小将军",
    "泰山",  # means "father-in-law" in classical Chinese, bridges unrelated chars
    # Honorific address shared across many characters
    "令尊", "令堂", "令兄", "令弟", "令妹", "令郎", "令爱",
    # Buddhist/Daoist titles — shared across many deities/monks
    "菩萨", "天王", "金星", "真君", "元帅", "星君", "星官",
    "罗汉", "尊者", "法师", "禅师", "国师",
    # Shared nicknames that bridge unrelated characters
    "大刀", "混世魔王", "飞天大圣",
    # Standalone ranked address (2-char, not caught by tail2 check which needs ≥3)
    "大爷", "二爷", "三爷", "四爷", "大哥", "二哥", "三哥",
    # More generic terms found in 水浒传 analysis
    "童子", "道童", "仙童", "仙女", "渔人",
    "囚徒", "罪犯", "犯人", "配军",
    "长汉", "黑汉", "黑汉子", "黑厮", "黑杀才",
    # Age-based generics
    "后生", "後生", "少年人", "年轻人", "小后生",
    # More generic role terms
    "节级", "都头", "提辖", "制使", "管营", "知寨",
    # Vague descriptive references — used for different characters per chapter
    "掌柜", "店家", "店主",
    "煞星", "神医",
    "小子", "毛头小子", "黄毛小子", "小兄弟",
    "乡巴佬", "土包子", "土小子",
    "傀儡", "巨猿", "骷髅", "鬼头",
    # v0.70 review 2026-04-08 — 西游记人工审核发现
    "外公", "贤弟", "陛下", "万岁",
    "长老", "贫僧", "老和尚", "老师", "老师父",
    "尊师", "我弟子", "那长老",
    "劣货", "呆子", "泼孽障", "泼猢狲", "小畜生",
    "夯货", "囊糟食的夯货",
    "十王", "十代阎王",
})

_TITLE_PREFIXES = frozenset({
    "堂主", "长老", "弟子", "护法", "掌门", "帮主", "教主",
    "师父", "师兄", "师弟", "师姐", "师妹", "师傅",
    "师叔", "师侄", "师伯", "师叔祖",
    # Official ranks — shared across many characters in classical novels
    "太尉", "知府", "知县", "县令", "提辖", "都监", "团练",
    "总管", "管营", "差拨", "节级", "牢头", "押司",
    "教头", "教师", "都头", "虞候", "制使",
    "将军", "元帅", "统制", "统领", "指挥",
    "丞相", "宰相", "太师", "太保", "枢密",
    "知寨", "巡检", "经略", "经略相公",
    "恩相", "大人", "老爷", "相公",
})


_TITLE_SUFFIXES_2 = frozenset({
    "前辈", "道友", "师兄", "师弟", "师姐", "师妹", "师叔", "师侄",
    "师伯", "仙师", "仙子", "公子", "姑娘", "小姐", "夫人",
    "大人", "老爷", "长老", "掌门", "帮主", "教主", "堂主",
    "将军", "统领", "元帅", "大哥", "老弟", "兄弟", "先生",
    "菩萨", "佛祖", "真君", "星君", "天王", "天尊", "娘娘",
    "天尊", "老祖", "大长老", "世兄", "世侄", "贤弟", "贤侄",
    "施主", "领队",
})


def _alias_safety_level(alias: str) -> int:
    """Return alias safety level: 0=hard-block, 1=soft-block(suspicious), 2=safe.

    Delegates to name_authority.alias_safety_level() — single source of truth.
    This wrapper is kept for backward compatibility with external callers.
    """
    return name_authority.alias_safety_level(alias)


def _is_unsafe_alias(alias: str) -> bool:
    """Check if an alias is unsafe to use as a Union-Find key."""
    return name_authority.is_unsafe_alias(alias)


