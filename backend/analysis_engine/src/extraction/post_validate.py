"""Deterministic post-extraction validation and fixes.

LLM prompt rules are soft constraints — they are violated in practice.
These are hard, code-level checks that catch the most damaging extraction
errors deterministically (based on real extraction data audits):

1. contains direction reversal (location suffix hierarchy)
2. relation type normalization (ad-hoc types → stable vocabulary)
3. descriptive-phrase location filtering (quantifier phrases, generic places)

Applied to every ChapterFact before persistence (single or segmented flow).
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
import re

from src.models.chapter_fact import ChapterFact, RelationshipFact, SpatialRelationship

logger = logging.getLogger(__name__)

# ── 1. contains direction check ─────────────────────────────────────────────
# Smaller number = larger/containing level. Only the strict ordering matters:
# if source's level > target's level, the LLM most likely swapped the two.
_LOC_HIERARCHY = {
    "洲": 0, "洋": 0, "域": 0, "陆": 0, "界": 0,
    "国": 1,
    "海": 2, "山": 2, "江": 2, "河": 2, "湖": 2, "县": 2, "省": 2, "脉": 2,
    "城": 3, "镇": 3, "庄": 3, "堡": 3, "市": 3, "区": 3,
    "村": 4, "洞": 4, "寺": 4, "庙": 4, "宫": 4, "园": 4, "府": 4,
    "家": 4, "门": 4, "谷": 4, "街": 4, "巷": 4, "队": 4, "站": 4,
    "校": 4, "层": 4,
    "殿": 5, "楼": 5, "房": 5, "院": 5, "台": 5, "阁": 5, "亭": 5,
    "堂": 5, "室": 5, "间": 5, "场": 5, "店": 5, "塔": 5,
    "口": 6,  # 门口/路口 — 比所在建筑/街道更小
}

# Facility-like 台 (舞台/井台/看台/擂台) is inside a building, not a building
# itself — treat as level 6 so "礼堂 contains 舞台" stays correct.
_FACILITY_TAI = ("舞台", "井台", "看台", "擂台", "阳台", "站台", "戏台")

# ── 2. relation type normalization ──────────────────────────────────────────
# Stable vocabulary kept as-is (matches extraction_system.txt recommendation).
_STANDARD_RELATION_TYPES = frozenset({
    # 血亲
    "父子", "父女", "母子", "母女", "兄弟", "兄妹", "姐弟", "姐妹",
    "叔侄", "姑侄", "祖孙", "继父子", "继父女",
    # 亲密
    "夫妻", "恋人", "爱慕", "求亲", "逼婚",
    # 师承/从属
    "师徒", "主仆", "君臣", "上下级", "同门", "师兄弟",
    # 社交
    "朋友", "结拜兄弟", "同学", "同事", "同僚", "邻居", "熟人",
    "陌生人", "同行",
    # 修仙/家族
    "表亲", "婚约", "血脉",
    # 其他
    "敌对", "救助", "收养", "监护", "宠物主人", "合作", "医患",
})

# Ad-hoc types observed in real extractions → stable vocabulary.
# A None value means the relation is an artifact and should be dropped
# (e.g. "同一人" — a self-relation the prompt explicitly forbids).
_RELATION_NORMALIZATION: dict[str, str | None] = {
    "求助者与资助者": "救助",
    "资助者与求助者": "救助",
    "救助者与被救助者": "救助",
    "救助者与宠物": "宠物主人",
    "熟人与工作人员": "熟人",
    "陌生与认出": "陌生人",
    "同情与被同情": "熟人",
    "听众与艺术家": "社交",
    "顾客与店主": "社交",
    "同伴": "朋友",
    "前朋友": "朋友",
    "收养者与被收养者": "收养",
    "监护人与被监护人": "监护",
    "主人与宠物": "宠物主人",
    "师生": "师徒",
    "社交": None,
    "邻里": "邻居",
    "同窗": "同学",
    "旧情人": "恋人",
    "旧恋人": "恋人",
    "相识": "熟人",
    "同伙": "同僚",
    "搭伙": "合作",
    "执法": "上下级",
    "陪同": "朋友",
    # 斗破 300 章审查发现的 ad-hoc 词
    "盟友": "合作", "所属": "上下级", "守护": "救助", "求助": "救助",
    "竞争": "敌对", "交易": "合作", "舅甥": "叔侄",
    "目标": None,
    # 修仙/网文关系词（斗破苍穹实测）
    "表姐弟": "表亲", "表兄妹": "表亲", "堂兄妹": "表亲", "堂兄弟": "表亲",
    "婚约对象": "婚约", "未婚夫妻": "婚约", "亲家": "婚约", "亲家（未遂）": "求亲",
    "从属": "上下级", "下属": "上下级", "下属与上级": "上下级", "主从": "主仆",
    "竞争对手": "敌对", "对手": "敌对", "骚扰": "敌对",
    "考生与考生": "同学", "考生与考官": "上下级",
    "血脉感应": "血脉", "名义上的翁媳": "婚约",
    "救助与被救助": "救助", "被救助": "救助",
    "同一人": None,
    "不明": None,
}

# Alias suffixes that mark editorial/annotation artifacts, not names.
# "王二注" is a footnote marker in the source text, not an alias of 王二.
_ALIAS_ANNOTATION_SUFFIXES = ("注", "按")

# Descriptive/insulting/ambiguous appellations the LLM repeatedly stuffs into
# new_aliases (斗破实测: 萧炎 got 39 aliases including 赤背少年/黑影/小王八蛋/
# 神秘人/斗皇强者 — and worse, 药老/云宗主 which belong to OTHER characters).
# These are not stable aliases; strip them.
_DESCRIPTIVE_ALIAS_KEYWORDS = (
    "少年", "少女", "老者", "老头", "黑影", "黑袍", "白袍", "青衫",
    "黑衫", "灰袍", "红袍", "蓝袍", "神秘", "强者", "废物", "混蛋",
    "王八蛋", "老家伙", "老混蛋", "怪胎", "清秀", "赤背", "黑斗篷",
    "废柴", "大汉", "汉子", "妇人", "老人家", "小混蛋", "小怪胎",
    "中年人", "中年男子", "中年女人",
    # 关系称呼（斗破实测：萧叔叔/表哥/小女友被塞进别名）
    "表哥", "表姐", "表妹", "表弟", "堂哥", "堂姐", "堂弟", "堂妹",
    "叔叔", "阿姨", "婶婶", "舅舅", "姑姑", "伯父", "嫂子", "姐夫",
    "弟妹", "侄儿", "侄女", "外甥", "外甥女", "小女友", "女朋友",
    "男朋友", "情人", "未婚妻", "未婚夫", "媳妇", "女婿", "儿媳",
    # 职务称呼（宗主/族长/团长/会长/坊主…是称呼不是稳定别名）
    "宗主", "族长", "团长", "会长", "队长", "楼主", "谷主", "门主",
    "帮主", "堂主", "护法", "供奉", "执事", "管家", "掌柜", "坊主",
    "庄主", "府主", "阁主", "城主", "盟主", "殿主", "塔主",
    # 美化称呼（美人/仙子/女神…）
    "美人", "美女", "佳人", "仙子", "女神", "佳人", "丽人",
    "美丽", "漂亮", "白裙", "红裙", "青裙", "绿裙", "黄裙", "紫裙",
    "小帅哥", "小富婆", "拍卖师",
    # 排序词（大长老除外——数字排行+职务是固定角色）
    "二当家", "三当家", "大当家",
)

# Generic role/group appellations that are NOT stable character names.
# 斗破 300 章审查：血战佣兵团佣兵/云岚宗长老/围观人群/参赛者…被当人物。
_GENERIC_PERSON_KEYWORDS = (
    "佣兵", "团员", "长老", "护卫", "侍女", "丫鬟", "围观", "人群",
    "参赛者", "参赛选手", "考生", "裁判", "观众", "守卫", "侍卫",
    "士兵", "路人", "众人", "诸位", "各位",
    "几名", "几十名", "数名", "一群",
)

# Valid org_relation types.
_VALID_ORG_RELATION_TYPES = ("盟友", "敌对", "从属", "竞争")

# Valid layer_exists layer types.
_VALID_LAYER_TYPES = ("sky", "underground", "sea", "pocket", "spirit")


def _clean_alias_artifacts(fact: ChapterFact) -> None:
    """Remove annotation artifacts from character aliases.

    Also strips descriptive appellations and aliases that collide with
    another character's name in the same chapter (药老 can never be an
    alias of 萧炎 when 药老 is a separate character in the same fact).
    """
    other_names = {c.name for c in fact.characters}
    for ch in fact.characters:
        cleaned = []
        for a in ch.new_aliases:
            if len(a) >= 3 and a.endswith(_ALIAS_ANNOTATION_SUFFIXES):
                continue
            if any(kw in a for kw in _DESCRIPTIVE_ALIAS_KEYWORDS):
                continue
            if a in other_names and a != ch.name:
                # Alias collides with another independent character.
                continue
            cleaned.append(a)
        if len(cleaned) != len(ch.new_aliases):
            logger.info(
                "Chapter %d: cleaned aliases of %s %r → %r",
                fact.chapter_id, ch.name,
                [a for a in ch.new_aliases if a not in cleaned], cleaned,
            )
            ch.new_aliases = cleaned


def _remove_orgs_from_characters(fact: ChapterFact) -> None:
    """Organizations are not people: drop characters whose name matches an
    org_name in the same fact (迦南学院/云岚宗/萧家 appearing as persons)."""
    org_names = {o.org_name for o in fact.org_events if o.org_name}
    if not org_names:
        return
    removed = [c.name for c in fact.characters if c.name in org_names]
    if removed:
        logger.info(
            "Chapter %d: removed organizations from characters %r",
            fact.chapter_id, removed,
        )
    fact.characters = [c for c in fact.characters if c.name not in org_names]

# ── 3. descriptive-phrase location filtering ────────────────────────────────
# Exact generic-place blacklist (方位词+场所词，LLM 常误当地名).
_GENERIC_PLACES = frozenset({
    "县里", "村里", "镇上", "城里", "庄里", "山上", "山下", "河边",
    "小河边", "大河边", "路边", "井边", "田边", "水边", "岸边", "海边",
    "门口", "门外", "屋内", "屋里", "院外", "院内", "家里", "门外",
    "城外", "省内", "市里",
    # 修仙网文常见泛称（斗破 300 章审查）
    "天空", "山顶", "山脚", "森林", "树林", "密林", "树丛",
    "小树丛", "平原", "荒原", "沙漠深处", "城门口",
    # 抽象概念（prompt 明令禁止当地名）
    "天下", "世界", "人间", "凡间", "江湖",
})

# "六层的巨大房子的屋顶下" — starts with a numeral/quantifier AND contains 的.
_NUMERAL_START = re.compile(r"^[0-9一二三四五六七八九十百千万两]+")
_QUANTIFIER_START = ("某", "各", "每", "几", "数")
# "一个破旧山洞" — measure-word prefix (一个/几个/一座…) even without 的.
_MEASURE_PREFIX = re.compile(
    r"^(一个|几个|某个|数个|一名|一座|一条|一间|一片|一处|一些|有位|"
    r"那[爿座间片栋条个处])"
)


def _location_level(name: str) -> int:
    """Hierarchy level of a location name from its suffix. 9 = unknown."""
    if not name:
        return 9
    if name.endswith(_FACILITY_TAI):
        return 6
    return _LOC_HIERARCHY.get(name[-1], 9)


def _looks_like_descriptive_phrase(name: str) -> bool:
    """Detect descriptive phrases the prompt forbids as place names."""
    if not name:
        return True
    if name in _GENERIC_PLACES:
        return True
    if _MEASURE_PREFIX.match(name):
        return True
    if _NUMERAL_START.match(name) and "的" in name:
        return True
    if name.startswith(_QUANTIFIER_START) and "的" in name:
        return True
    return False


_ADJACENT_HINT_RE = re.compile(
    r"(?:位于|在).{0,20}(?:边上|旁边|旁|外侧|两侧|隔壁|对面|相邻)"
)
_CONTAIN_HINT_RE = re.compile(r"(?:里面|内部|之中|内侧|里头|包含)")
_COMPASS_HINT_RE = re.compile(r"[东西南北]")
_BELOW_HINT_RE = re.compile(
    r"(?:在|往|朝)?(?:底下|地下|楼下|下面|下方|底层|负[一二三四五六七八九十\d]+层)"
)
_ABOVE_HINT_RE = re.compile(r"(?:在|往|朝)?(?:楼上|上面|上方|顶层|屋顶)")


def _fix_contains_direction(fact: ChapterFact) -> None:
    """Fix adjacency or vertical positioning mislabeled as contains, then swap reversed contains pairs."""
    for sr in fact.spatial_relationships:
        if sr.relation_type != "contains":
            continue
        val = (sr.value or "").strip()
        ev = (sr.narrative_evidence or "").strip()
        explicit_contain = bool(
            _CONTAIN_HINT_RE.search(val)
            or (
                sr.source and sr.target and val
                and not _ADJACENT_HINT_RE.search(val)
                and re.search(rf"^{re.escape(sr.target)}.{{0,4}}(?:位于|在){re.escape(sr.source)}", val)
            )
        )
        if not explicit_contain and (
            (_ADJACENT_HINT_RE.search(val) and not _CONTAIN_HINT_RE.search(val))
            or (not _CONTAIN_HINT_RE.search(ev) and _ADJACENT_HINT_RE.search(ev))
        ):
            sr.relation_type = "adjacent"
            sr.confidence = "medium"
            continue
        val = (sr.value or "").strip()
        if sr.source and val and not _CONTAIN_HINT_RE.search(val):
            below_pat = rf"^{re.escape(sr.source)}.{{0,8}}在.*?(?:下方|底下|下面|楼下)"
            above_pat = rf"^{re.escape(sr.source)}.{{0,8}}在.*?(?:上方|上面|楼上)"
            if re.search(below_pat, val):
                sr.relation_type = "direction"
                sr.value = "below"
                sr.confidence = "medium"
                continue
            if re.search(above_pat, val):
                sr.relation_type = "direction"
                sr.value = "above"
                sr.confidence = "medium"
                continue
        if sr.source and sr.target and val and not _ADJACENT_HINT_RE.search(val):
            reverse_inside = rf"^{re.escape(sr.source)}.{{0,4}}(?:在|位于){re.escape(sr.target)}(?:[内里中]|里面|内部|之中|当中)?$"
            forward_inside = rf"^{re.escape(sr.target)}.{{0,4}}(?:在|位于){re.escape(sr.source)}"
            if re.search(reverse_inside, val) and not re.search(forward_inside, val):
                logger.info(
                    "Chapter %d: contains direction swapped by value %r → %r (%r)",
                    fact.chapter_id, sr.source, sr.target, val,
                )
                sr.source, sr.target = sr.target, sr.source
                sr.confidence = "low"
                continue
        if _looks_like_descriptive_phrase(sr.source) or _looks_like_descriptive_phrase(sr.target):
            # Descriptive endpoints carry no usable hierarchy info — skip.
            continue
        src_lv = _location_level(sr.source)
        tgt_lv = _location_level(sr.target)
        if src_lv > tgt_lv:
            logger.info(
                "Chapter %d: contains direction swapped %r → %r",
                fact.chapter_id, sr.source, sr.target,
            )
            sr.source, sr.target = sr.target, sr.source
            sr.confidence = "low"


_COMPASS_VALUES = (
    "north_of", "south_of", "east_of", "west_of",
    "northeast_of", "northwest_of", "southeast_of", "southwest_of",
)


def _fix_vertical_spatial_directions(fact: ChapterFact) -> None:
    """将纯垂直线索误标成的水平指南针方位纠正为 below/above，并丢弃无依据的指南针脑补。"""
    kept: list[SpatialRelationship] = []
    for sr in fact.spatial_relationships:
        if sr.relation_type != "direction" or sr.value not in _COMPASS_VALUES:
            kept.append(sr)
            continue
        ev = (sr.narrative_evidence or "").strip()
        if not ev or _COMPASS_HINT_RE.search(ev):
            kept.append(sr)
            continue
        if _BELOW_HINT_RE.search(ev):
            sr.value = "below"
            sr.confidence = "medium"
            kept.append(sr)
        elif _ABOVE_HINT_RE.search(ev):
            sr.value = "above"
            sr.confidence = "medium"
            kept.append(sr)
        else:
            logger.info(
                "Chapter %d: dropped ungrounded compass direction %s (%s -> %s, ev=%r)",
                fact.chapter_id, sr.value, sr.source, sr.target, ev[:60],
            )
    fact.spatial_relationships = kept


def _normalize_relation_types(fact: ChapterFact) -> None:
    """Map ad-hoc relation types to the stable vocabulary; drop artifacts."""
    from src.extraction.chapter_fact_extractor.schema import RELATION_TYPE_VOCABULARY
    kept: list[RelationshipFact] = []
    for rel in fact.relationships:
        rt = rel.relation_type.strip()
        # Composite types like "主仆/医患" — keep the dominant (first) segment.
        if "/" in rt:
            rt = rt.split("/")[0].strip()
            rel.relation_type = rt
        if rt in RELATION_TYPE_VOCABULARY:
            kept.append(rel)
            continue
        if rt in _RELATION_NORMALIZATION:
            mapped = _RELATION_NORMALIZATION[rt]
            if mapped is None:
                logger.info(
                    "Chapter %d: dropped self-relation %r-%r (%s)",
                    fact.chapter_id, rel.person_a, rel.person_b, rt,
                )
                continue
            if rt != mapped:
                logger.info(
                    "Chapter %d: relation type %r → %r (%s-%s)",
                    fact.chapter_id, rt, mapped, rel.person_a, rel.person_b,
                )
            rel.relation_type = mapped
        # Unknown types kept as-is: the LLM may have coined a genuinely new one.
        kept.append(rel)
    fact.relationships = kept


def _filter_descriptive_locations(fact: ChapterFact) -> None:
    """Drop descriptive phrases from locations; demote relations referencing them."""
    dropped = [loc.name for loc in fact.locations if _looks_like_descriptive_phrase(loc.name)]
    if dropped:
        logger.info(
            "Chapter %d: filtered descriptive locations %r",
            fact.chapter_id, dropped,
        )
    fact.locations = [loc for loc in fact.locations if not _looks_like_descriptive_phrase(loc.name)]

    for sr in fact.spatial_relationships:
        if _looks_like_descriptive_phrase(sr.source) or _looks_like_descriptive_phrase(sr.target):
            # Keep the relation (it still carries narrative info) but demote it.
            sr.confidence = "low"


def _indented_line_count(text: str) -> int:
    return sum(1 for ln in text.split("\n") if ln[:1] in " \u3000" and ln.strip())


def _is_indented_at(text: str, idx: int) -> bool:
    line_start = text.rfind("\n", 0, idx) + 1
    return text[line_start:idx].strip() == ""


def _only_in_verse_block(text: str, name: str) -> bool:
    """判断名字是否**只**出现在缩进的引文/诗词块里。

    这套语料（及多数中文长篇）正文段落顶格、诗词/谚语/判词统一缩进。第 4 章护官符
    「⏎⏎    阿房宫，三百里，住不下金陵一个史」里的 `阿房宫`、`东海` 是**韵语里的典故**，
    不是场景地点，但抽取提示词要求「所有具体地名都必须提取」，于是被当成地点收进来。

    两道保险，缺一不可：全部出现都在缩进行，且全文缩进行 ≥2（说明是成块的引文，
    不是某一行的偶然缩进）。5 章实测：命中 2 项、误删 0 项。
    """
    positions: list[int] = []
    start = 0
    while len(positions) < 20:
        i = text.find(name, start)
        if i < 0:
            break
        positions.append(i)
        start = i + len(name)
    if not positions:
        return False
    return all(_is_indented_at(text, i) for i in positions) and _indented_line_count(text) >= 2


def _drop_verse_only_locations(fact: ChapterFact, chapter_text: str) -> None:
    """丢掉只出现在引文/诗词块里的「地点」（如护官符里的阿房宫、东海）。"""
    dropped = [loc.name for loc in fact.locations if _only_in_verse_block(chapter_text, loc.name)]
    if not dropped:
        return
    logger.info("Chapter %d: dropped verse-only locations %r", fact.chapter_id, dropped)
    fact.locations = [loc for loc in fact.locations if loc.name not in set(dropped)]
    for sr in fact.spatial_relationships:
        if sr.source in dropped or sr.target in dropped:
            sr.confidence = "low"


# Administrative-region suffixes for world_declarations region_division.
# Children of a region division must be administrative areas — facilities
# (厂/学校/饭店/医院…) are NOT sub-regions. The LLM routinely mislabels
# them (["城里","农村","丝厂","机械厂","学校"] under 中国).
_ADMIN_REGION_SUFFIXES = (    "城", "镇", "村", "乡", "庄", "县", "州", "省", "市", "国", "洲", "域",
    "区", "郡", "府", "道", "都", "京",
)

# Valid direction values for region_position declarations.
_VALID_REGION_DIRECTIONS = ("east", "west", "south", "north", "center")


def _is_admin_region_name(name: str) -> bool:
    """行政区域类地名判定（后缀规则，含 天下/人间 等抽象根）。"""
    if not name:
        return False
    if name in ("天下", "人间", "凡间", "世界", "全国"):
        return True
    return name.endswith(_ADMIN_REGION_SUFFIXES)


def _validate_world_declarations(fact: ChapterFact) -> None:
    """Deterministic checks for world_declarations.

    1. region_division children must be administrative regions — facility
       names (丝厂/学校/饭店) are dropped; the declaration is discarded
       when nothing valid remains.
    2. region_position direction must be a valid enum value.
    """
    kept = []
    for wd in fact.world_declarations:
        dt = wd.declaration_type
        content = wd.content if isinstance(wd.content, dict) else {}

        if dt == "region_division":
            children = content.get("children")
            if isinstance(children, list):
                valid = [c for c in children if isinstance(c, str) and _is_admin_region_name(c)]
                dropped = [c for c in children if c not in valid]
                if dropped:
                    logger.info(
                        "Chapter %d: region_division dropped non-region children %r",
                        fact.chapter_id, dropped,
                    )
                if not valid:
                    continue  # nothing left — discard the declaration
                content = {**content, "children": valid}
                wd.content = content

        elif dt == "region_position":
            direction = content.get("direction")
            if direction not in _VALID_REGION_DIRECTIONS:
                logger.info(
                    "Chapter %d: region_position dropped invalid direction %r",
                    fact.chapter_id, direction,
                )
                continue

        kept.append(wd)
    fact.world_declarations = kept


def _qualify_kinship_names(fact: ChapterFact, body: str) -> None:
    """A sourced, uniquely anchored kinship label denotes a real person."""
    from src.extraction.fact_validator._functions import _is_generic_person
    from src.extraction.name_references import apply_person_names
    from src.extraction.diagnostics import record

    roles = {"父亲", "母亲", "爸爸", "妈妈", "继父", "继母", "哥哥", "姐姐", "弟弟", "妹妹",
             "爷爷", "奶奶", "祖父", "祖母", "叔叔", "舅舅", "姨妈", "姑姑", "妻子", "丈夫"}
    family_relations = {"父子", "父女", "母子", "母女", "亲子", "亲属", "兄弟", "兄妹",
                        "姐弟", "姐妹", "叔侄", "姑侄", "祖孙", "继父子", "继父女", "夫妻"}
    names = {character.name for character in fact.characters}
    mapping = {}
    for character in fact.characters:
        if character.name not in roles:
            continue
        anchors = set()
        for relationship in fact.relationships:
            if relationship.relation_type not in family_relations or not relationship.evidence.strip():
                continue
            if character.name in {"父亲", "爸爸", "继父", "母亲", "妈妈", "继母"} and relationship.relation_type not in {
                "父子", "父女", "母子", "母女", "亲子", "继父子", "继父女"}:
                continue  # A spouse is not the child anchor of a parent role.
            if relationship.evidence.strip() not in body:
                continue
            if character.name == relationship.person_a:
                anchor = relationship.person_b
            elif character.name == relationship.person_b:
                anchor = relationship.person_a
            else:
                continue
            if anchor in names and not _is_generic_person(anchor, known_names=names):
                anchors.add(anchor)
        if len(anchors) == 1:
            role = {"爸爸": "父亲", "妈妈": "母亲"}.get(character.name, character.name)
            mapping[character.name] = f"{next(iter(anchors))}的{role}"
            record("post.kinship_qualified", name=character.name, canonical=mapping[character.name])
    if mapping:
        apply_person_names(fact, mapping)


def _filter_generic_persons(fact: ChapterFact) -> None:
    """Drop generic group/role appellations from characters.

    斗破审查：围观人群/参赛者/佣兵们类泛称被当独立人物。
    只过滤「纯职务/群体词」（name 完全等于词表词，或词表词+们），
    带姓氏/组织前缀（云岚宗长老）与数字排行+职务（大长老/二长老）
    是具体角色，保留。
    """
    _PURE_GENERIC = {
        "佣兵", "团员", "长老", "护卫", "侍女", "丫鬟", "守卫", "侍卫",
        "士兵", "裁判", "考生", "围观人群", "参赛者", "参赛选手", "观众",
        "路人", "众人", "诸位", "各位",
    }
    # 数字排行+职务 = 固定角色（斗破的大长老/二长老/三长老），不删
    _RANKED_ROLE_RE = __import__("re").compile(r"^[大二三四五六七八九十]+(长老|护卫|供奉|执事)$")

    dropped = []
    kept = []
    for c in fact.characters:
        name = c.name
        bare = name.removesuffix("们")
        is_pure = bare in _PURE_GENERIC
        is_group = any(
            kw in name for kw in ("围观", "参赛", "观众", "众人", "诸位", "各位",
                                  "几名", "几十名", "数名", "一群")
        )
        is_ranked = bool(_RANKED_ROLE_RE.match(name))
        if (is_pure or is_group) and not is_ranked:
            from src.extraction.diagnostics import record
            record("post.character_removed", name=name, reason="generic_role_or_group")
            dropped.append(name)
            continue
        kept.append(c)
    if dropped:
        from src.extraction.local_participants import preserve_local_participants
        fact.local_participants = preserve_local_participants(fact, [c for c in fact.characters if c.name in dropped])
        logger.info("Chapter %d: filtered generic persons %r", fact.chapter_id, dropped)
    fact.characters = kept


def _filter_spatial_endpoints(fact: ChapterFact) -> None:
    """Spatial relations must connect locations, not creatures.

    斗破审查：天空 contains 飞行魔兽 / 飞行魔兽 contains 云岚宗弟子——
    LLM 把生物当空间节点。端点不在同章 locations 表 → 剔除该关系。
    """
    loc_names = {loc.name for loc in fact.locations}
    if not loc_names:
        return
    removed = []
    kept = []
    for sr in fact.spatial_relationships:
        if sr.source in loc_names and sr.target in loc_names:
            kept.append(sr)
        else:
            removed.append((sr.source, sr.target))
    if removed:
        logger.info(
            "Chapter %d: removed non-location spatial endpoints %r",
            fact.chapter_id, removed[:5],
        )
    fact.spatial_relationships = kept


def _validate_org_relations(fact: ChapterFact) -> None:
    """org_relation must be org↔org with a valid type.

    斗破审查：狼头佣兵团--敌对--萧炎（人是另一端）、魂殿--ally--魔炎谷
    （英文类型）。非法类型丢弃或归一，非组织端点丢弃。
    """
    org_names = {o.org_name for o in fact.org_events if o.org_name}
    for oe in fact.org_events:
        rel = oe.org_relation
        if rel is None:
            continue
        t = (rel.type or "").strip()
        # 归一非法类型
        if t == "ally" or t == "alliance":
            rel.type = "盟友"
        elif t == "former ally":
            rel.type = "竞争"
        elif t in ("同僚", "管辖", "掌控", "雇佣"):
            rel.type = "从属"
        elif t not in _VALID_ORG_RELATION_TYPES:
            logger.info(
                "Chapter %d: dropped invalid org_relation type %r (%s-%s)",
                fact.chapter_id, t, oe.org_name, rel.other_org,
            )
            oe.org_relation = None
            continue
        # 另一端必须是组织
        if rel.other_org not in org_names:
            logger.info(
                "Chapter %d: dropped org_relation to non-org %r (%s)",
                fact.chapter_id, rel.other_org, oe.org_name,
            )
            oe.org_relation = None


def _validate_layer_exists(fact: ChapterFact) -> None:
    """layer_exists 校验：layer_type 枚举白名单 + 过滤非空间层。

    斗破审查：异火空间/灵魂空间编造、迦南学院(school)/高空(sky)非法。
    """
    kept = []
    for wd in fact.world_declarations:
        if wd.declaration_type != "layer_exists":
            kept.append(wd)
            continue
        content = wd.content if isinstance(wd.content, dict) else {}
        lt = content.get("layer_type", "")
        # 复合值（underground/desert）取第一段
        if "/" in lt:
            lt = lt.split("/")[0].strip()
            content = {**content, "layer_type": lt}
            wd.content = content
        if lt not in _VALID_LAYER_TYPES:
            logger.info(
                "Chapter %d: dropped invalid layer_exists %r (type=%r)",
                fact.chapter_id, content.get("layer_name"), lt,
            )
            continue
        kept.append(wd)
    fact.world_declarations = kept


def _derive_hook_title(actor_name: str, content: str) -> str:
    """Derive a concise hook title when LLM used a bare character name."""
    text = (content or "").strip()
    if not text:
        return actor_name
    for sep in ("，", "。", "；", "：", ",", ";", ":"):
        if sep in text:
            head, tail = text.split(sep, 1)
            head_clean = head.strip("“”\"' ")
            if len(head_clean) >= 4:
                text = head_clean
                break
            text = (head_clean + tail).strip()
            break
    text = text.strip("“”\"' ，。；：！？")
    return text[:16] if len(text) > 16 else (text or actor_name)


def _filter_character_concepts(fact: ChapterFact) -> None:
    """Drop new_concepts entries that actually name a character or alias."""
    person_names = {
        c.name.strip() for c in [*fact.characters, *fact.local_participants] if c.name and c.name.strip()
    }
    person_names.update(
        a.strip() for c in fact.characters for a in (c.new_aliases or []) if a and a.strip()
    )
    if not person_names or not fact.new_concepts:
        return
    kept = []
    for nc in fact.new_concepts:
        name = (nc.name or "").strip()
        if name in person_names:
            logger.info("Chapter %d: dropped character/alias leaked as concept %r", fact.chapter_id, name)
            continue
        kept.append(nc)
    fact.new_concepts = kept


def _validate_foreshadowing_semantics(fact: ChapterFact) -> None:
    """Status is a sourced identity transition, not a keyword/length guess.

    Also repairs bare-character-name pending hooks into concise event titles so
    distinct plot threads about the same protagonist never collide by name.
    """
    person_names = {
        c.name.strip() for c in [*fact.characters, *fact.local_participants] if c.name and c.name.strip()
    }
    person_names.update(
        a.strip() for c in fact.characters for a in (c.new_aliases or []) if a and a.strip()
    )
    kept = []
    for fs in fact.foreshadowing:
        if not fs.name.strip():
            continue
        if (
            fs.status == "pending"
            and not fs.canonical_id
            and not fs.payoff_of
            and fs.name.strip() in person_names
            and fs.content.strip()
        ):
            derived = _derive_hook_title(fs.name.strip(), fs.content)
            if derived and derived not in person_names:
                fs.name = derived
        kept.append(fs)
    fact.foreshadowing = kept


def _normalize_concept_categories(fact: ChapterFact) -> None:
    """百科 category 归一化（斗破审查：丹药/药剂、修炼等级/修炼境界碎片化）。"""
    _CATEGORY_NORMALIZATION = {
        "修炼等级": "修炼境界",
        "斗气等级": "修炼境界",
        "丹药/药剂": "丹药",
        "丹药/丹方": "丹药",
        "功法/斗技": "斗技",
    }
    for nc in fact.new_concepts:
        cat = nc.category or ""
        if "/" in cat:
            cat = cat.split("/")[0].strip()
        nc.category = _CATEGORY_NORMALIZATION.get(cat, cat)


def _validate_source_evidence(fact: ChapterFact, body: str) -> None:
    """A generated explanation is not an original quote or a verified setting."""
    fact.relationships = [rel for rel in fact.relationships
                          if rel.evidence.strip() and rel.evidence.strip() in body]
    fact.events = [event for event in fact.events if event.evidence is None
                   or bool(event.evidence.strip() and event.evidence.strip() in body)]
    for character in [*fact.characters, *fact.local_participants]:
        # 缺席不是「持续处境」。模型常把「未出场，仅被回忆提及」塞进
        # appearance，这会生成一条永远无法通过状态复核的 claim（实测第 8 章
        # 因此卡在 semantic_review）。缺席由 present_characters 表达。
        if character.appearance and re.search(
            r"(未出场|未出现|未登场|不在场|仅.{0,12}(?:回忆|提及)|只.{0,12}(?:回忆|提及))",
            character.appearance,
        ):
            character.appearance = None
            character.appearance_evidence = ""
            character.appearance_frame = "unknown"
        if character.appearance_frame is not None:
            evidence = character.appearance_evidence.strip()
            if not evidence or evidence not in body:
                character.appearance = None
                character.appearance_evidence = ""
                character.appearance_frame = "unknown"
        if character.location_observations is not None:
            valid_locations = []
            for observation in character.location_observations:
                quote = observation.evidence.strip()
                if not quote or quote not in body:
                    continue
                location = re.escape(observation.location)
                if observation.narrative_frame == "current" and (
                    re.search(rf"(?:往|朝|向){location}.{{0,5}}方向|(?:还|尚).{{0,8}}(?:才能|才会|就能)到{location}", quote)
                    or re.search(rf"(?:从来没|从未|没有|未曾).{{0,5}}(?:到|去|进入|下去).{{0,5}}{location}", quote)
                ):
                    from src.extraction.diagnostics import record
                    record("post.character_location_removed", name=character.name,
                           location=observation.location, reason="destination_or_unvisited_place")
                    continue
                valid_locations.append(observation.model_copy(update={"evidence": quote}))
            character.location_observations = valid_locations
            from src.extraction.character_locations import current_locations
            character.locations_in_chapter = current_locations(character)
        for field in ("emotions", "attitudes"):
            observations = getattr(character, field)
            if observations is None:
                continue
            kept = []
            seen = set()
            for observation in observations:
                quote = observation.evidence.strip()
                label = observation.label.strip()
                from src.extraction.affect import EMOTION_LABELS, ATTITUDE_LABELS
                vocabulary = EMOTION_LABELS if field == "emotions" else ATTITUDE_LABELS
                if not quote or quote not in body or label not in vocabulary:
                    from src.extraction.diagnostics import record
                    record("post.observation_removed", name=character.name, field=field,
                           label=label, reason="missing_source_or_not_affect")
                    character.affect_review_needed = True
                    continue
                target = getattr(observation, "target", "")
                if field == "attitudes" and target not in {c.name for c in [*fact.characters, *fact.local_participants]}:
                    continue
                from src.extraction.affect import observation_start
                start = observation_start(body, observation)
                key = (label, target, observation.narrative_frame, quote, start)
                if start is None or key not in seen:
                    seen.add(key)
                    kept.append(observation.model_copy(update={"label": label, "evidence": quote, "source_start": start,
                        "basis": "behavior" if observation.basis == "explicit" and label not in quote else observation.basis}))
            from src.extraction.affect import order_observations
            if not order_observations(body, kept):
                character.affect_review_needed = True
            setattr(character, field, kept)
    for location in fact.locations:
        if location.parent and location.parent_evidence is not None:
            quote = location.parent_evidence.strip()
            if not quote or quote not in body:
                from src.extraction.diagnostics import record
                record("post.location_parent_removed", name=location.name, parent=location.parent,
                       reason="parent_not_supported_by_source")
                location.parent = None
                location.parent_evidence = ""
    # The accumulated ledger keeps earlier active questions. A chapter delta
    # must not reseed them merely because they appeared in the prompt context.
    fact.foreshadowing = [fs for fs in fact.foreshadowing if (
        fs.status != "pending" or fs.seed_evidence is None
        or bool(fs.seed_evidence.strip() and fs.seed_evidence.strip() in body)
    )]
    for scene in fact.scene_contexts or []:
        for field in ("time", "location", "environment"):
            evidence = getattr(scene, f"{field}_evidence").strip()
            if not evidence or evidence not in body:
                setattr(scene, field, "")
                setattr(scene, f"{field}_evidence", "")
        if scene.environment and scene.environment not in scene.environment_evidence:
            from src.extraction.diagnostics import record
            record("post.scene_environment_removed", value=scene.environment, reason="summary_not_in_supporting_quote")
            scene.environment = ""
            scene.environment_evidence = ""
        # Keep the source's time precision rather than inventing a clock or
        # treating habitual frequency as a particular scene's timestamp.
        if scene.time and (
            scene.time not in scene.time_evidence
            or scene.time.strip() in {"每天", "天天", "每日", "经常", "总是", "每晚", "通常"}
        ):
            scene.time = ""
            scene.time_evidence = ""
        if scene.narrative_frame == "current" and scene.time:
            report = re.search(r"说|告诉|听说|据说|传言|转述", scene.time_evidence)
            time_at = scene.time_evidence.find(scene.time)
            if report and time_at >= report.end():
                before_time = scene.time_evidence[report.end():time_at]
                if not re.search(r"现在|此刻|当前|此时|已经是|正是|到了", before_time):
                    from src.extraction.diagnostics import record
                    record("post.scene_time_removed", time=scene.time, evidence=scene.time_evidence,
                           reason="reported_time_does_not_prove_present_clock")
                    scene.time = ""
                    scene.time_evidence = ""
        if scene.narrative_frame == "current" and scene.location:
            quoted = re.escape(scene.location)
            if re.search(rf"(?:从|离开|告别){quoted}.{{0,12}}(?:回来|返回|回到|离开|赶往)", scene.location_evidence):
                from src.extraction.diagnostics import record
                record("post.scene_location_removed", location=scene.location,
                       reason="origin_is_not_current_destination")
                scene.location = ""
                scene.location_evidence = ""
    if fact.scene_contexts is not None:
        fact.scene_contexts = [scene for scene in fact.scene_contexts
                               if scene.time or scene.location or scene.environment]


# ── EVENT-PLACE（96-22）与 ITEM（99-1）的确定性守卫 ──
# 引文里的「看到X的灯光」是远看不是到达；「拉开抽屉看见里头的东西」是出现
# 不是获得。两条都来自真实人工验收反例，只做结构核验，宁空勿错。

def apply_deterministic_fixes(fact: ChapterFact, chapter_text: str = "") -> ChapterFact:
    """Run all deterministic post-extraction checks. Mutates and returns fact.

    `chapter_text` 是可选的原文：只有传了它才能做「出处校验」类的过滤
    （目前一项：引文块里的地名）。不传时行为与从前完全一致。
    """
    # Filter first: descriptive endpoints must not participate in direction checks.
    _filter_descriptive_locations(fact)
    if chapter_text:
        _drop_verse_only_locations(fact, chapter_text)
        _validate_source_evidence(fact, chapter_text)
        _qualify_kinship_names(fact, chapter_text)
    _filter_generic_persons(fact)
    _filter_spatial_endpoints(fact)
    _fix_contains_direction(fact)
    _fix_vertical_spatial_directions(fact)
    _normalize_relation_types(fact)
    _clean_alias_artifacts(fact)
    _remove_orgs_from_characters(fact)
    _filter_character_concepts(fact)
    _validate_org_relations(fact)
    _validate_world_declarations(fact)
    _validate_layer_exists(fact)
    _validate_foreshadowing_semantics(fact)
    _normalize_concept_categories(fact)
    return fact
