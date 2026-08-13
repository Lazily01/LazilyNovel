from app.services.graph_merge import (
    _evidence_alias_pairs,
    _is_non_character_entity,
    _manual_alias_pairs,
    _safe_alias_pairs,
    _title_protagonist_name,
)


def test_safe_alias_pairs_only_merges_high_confidence_names():
    pairs = set(_safe_alias_pairs([
        "叶菲莫夫",
        "叶戈尔·叶菲莫夫",
        "小提琴家Б.",
        "Б.",
        "妈妈",
        "母亲",
        "主角的母亲",
        "父亲",
        "爸爸",
        "涅朵奇卡的父亲",
        "叶菲莫夫的妻子",
        "意大利人",
        "意大利乐队长",
        "伯爵",
        "富有的伯爵",
        "地主",
        "富裕地主",
    ]))

    assert ("叶菲莫夫", "叶戈尔·叶菲莫夫") in pairs
    assert ("Б.", "小提琴家Б.") in pairs
    assert any(pair[0] == "妈妈" and pair[1] in {"母亲", "主角的母亲"} for pair in pairs)
    assert ("父亲", "爸爸") in pairs
    assert ("父亲", "涅朵奇卡的父亲") in pairs
    assert ("意大利人", "意大利乐队长") not in pairs
    assert ("伯爵", "富有的伯爵") in pairs
    assert ("地主", "富裕地主") in pairs
    assert all("叶菲莫夫的妻子" not in pair for pair in pairs)


def test_non_character_detection_requires_subject_evidence():
    assert _is_non_character_entity(
        "法斯塔夫",
        "法斯塔夫是公爵家的斗牛犬，曾想咬卡佳。",
    )
    assert _is_non_character_entity(
        "纽伦堡的咬核桃小人",
        "Б.用这个称呼戏称卡尔。",
    )
    assert not _is_non_character_entity(
        "公爵",
        "公爵救了一只肮脏病弱的纯种斗牛犬，为它取名法斯塔夫。",
    )
    assert not _is_non_character_entity(
        "卡佳",
        "法斯塔夫是公爵家的斗牛犬，曾想咬卡佳。",
    )


def test_evidence_alias_pairs_only_uses_explicit_role_facts():
    pairs = _evidence_alias_pairs(
        [
            "叶菲莫夫", "叶戈尔·彼得罗维奇", "继父", "老公务员",
            "父亲", "卡佳", "涅朵奇卡", "安娜", "安涅塔",
        ],
        [
            "叶菲莫夫是涅朵奇卡的继父。",
            "老公务员是主角的亲生父亲。",
            "卡佳与父亲争吵。",
            "叶戈尔·彼得罗维奇是叶菲莫夫的名字，指的是同一个人。",
            "安娜是涅朵奇卡的本名，妈妈给她改了小名。",
            "安涅塔是妈妈对涅朵奇卡的爱称之一。",
        ],
    )
    assert ("叶菲莫夫", "继父") in pairs
    assert ("老公务员", "父亲") in pairs
    assert ("卡佳", "父亲") not in pairs
    assert ("叶菲莫夫", "叶戈尔·彼得罗维奇") in pairs
    assert ("涅朵奇卡", "安娜") in pairs
    assert ("涅朵奇卡", "安涅塔") in pairs


def test_title_protagonist_requires_exact_title_prefix():
    names = ["涅朵奇卡", "主角", "女人"]
    assert _title_protagonist_name("涅朵奇卡：一个女人的一生", names) == "涅朵奇卡"
    assert _title_protagonist_name("一个女人的一生", names) is None


def test_manual_story_aliases_are_scoped_and_high_confidence():
    names = [
        "涅朵奇卡", "安娜", "安涅塔", "主角",
        "叶菲莫夫", "叶戈尔·彼得罗维奇", "公爵", "Х公爵", "萨沙", "小萨沙",
        "Б.", "音乐家Б.", "阿列克桑德拉", "阿列克桑德拉·米哈伊洛夫娜",
        "莱奥塔尔夫人", "歌唱老师",
    ]
    pairs = set(_manual_alias_pairs(19, names))
    assert ("涅朵奇卡", "安娜") in pairs
    assert ("涅朵奇卡", "安涅塔") in pairs
    assert ("涅朵奇卡", "主角") in pairs
    assert ("叶菲莫夫", "叶戈尔·彼得罗维奇") in pairs
    assert ("Х公爵", "公爵") in pairs
    assert ("萨沙", "小萨沙") in pairs
    assert ("Б.", "音乐家Б.") in pairs
    assert ("阿列克桑德拉·米哈伊洛夫娜", "阿列克桑德拉") in pairs
    assert ("莱奥塔尔夫人", "歌唱老师") in pairs
    assert _manual_alias_pairs(20, names) == []
