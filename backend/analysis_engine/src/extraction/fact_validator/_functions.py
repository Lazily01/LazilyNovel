from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._data import _BUDDHIST_CONCEPTS, _CHAR_VARIANTS, _CLASSICAL_ONLY_SUFFIX_TYPES, _CONCEPTUAL_GEO_WORDS, _CONTAINS_SUFFIX_RANK, _DESCRIPTIVE_SUFFIXES, _DIRECTIONAL_RELATIVE_PHRASES, _EXACT_LOCATION_TYPE_OVERRIDES, _EXACT_NAME_CORRECTIONS, _FALLBACK_GEO_BLOCKLIST, _FANTASY_LOCATION_WHITELIST, _FANTASY_PERSON_WHITELIST, _FURNITURE_OBJECT_NAMES, _GENERIC_FACILITY_NAMES, _GENERIC_MODIFIERS, _GENERIC_PERSON_WORDS, _GEO_GENERIC_SUFFIXES, _HISTORICAL_GENERIC_FACILITIES, _MODERN_BUILDING_REMAP, _MODERN_FIRST_SUFFIX_TO_TYPE, _NAME_MAX_LEN, _PERSON_TITLE_SUFFIXES, _POSITIONAL_SUFFIXES, _PURE_TITLE_WORDS, _REALISTIC_GENERIC_FACILITIES, _REALISTIC_TITLE_ADDITIONS, _SUFFIX_TO_TYPE, _VEHICLE_WORDS
def _get_contains_rank(name: str) -> int | None:
    """Get geographic scale rank from Chinese location name suffix.

    Returns rank (0=world, 6=building) or None if no suffix matches.
    Used to fix inverted contains relationships.
    """
    if len(name) < 2:
        return None
    for suffix, rank in _CONTAINS_SUFFIX_RANK:
        if name.endswith(suffix):
            if len(suffix) >= 2 or len(name) > len(suffix):
                return rank
    return None


# ── Location name normalization (variant → canonical) ────────────────
# LLMs sometimes output different character variants for the same place.
# Map all known variants to a single canonical form.
def _is_generic_location(name: str, genre: str | None = None) -> str | None:
    """Check if a location name is generic/invalid using morphological rules.

    Genre-aware: fantasy allows 仙界/魔界/洞府/秘境 etc.
    Returns a reason string if the name should be filtered, or None if it should be kept.
    """
    n = len(name)

    # Rule 1: Single-char generic suffix alone (山, 河, 城, ...)
    if n == 1 and name in _GEO_GENERIC_SUFFIXES:
        return "single-char generic suffix"

    # Rule 2: Abstract/conceptual spatial terms (genre-aware)
    if name in _CONCEPTUAL_GEO_WORDS:
        # Fantasy whitelist: 仙界/魔界 are valid world layers in xianxia
        if genre in ("fantasy", "wuxia") and name in _FANTASY_LOCATION_WHITELIST:
            return None
        return "conceptual geo word"

    # Rule 3: Vehicle/object words
    if name in _VEHICLE_WORDS:
        return "vehicle/object"

    # Rule 17: Furniture / object names — never locations
    if name in _FURNITURE_OBJECT_NAMES:
        return "furniture/object"

    # Rule 4: Generic facility/building names (酒店, 客店, 后堂, 书房, ...)
    if name in _GENERIC_FACILITY_NAMES:
        return "generic facility name"

    # Rule 4b: Hardcoded fallback blocklist
    if name in _FALLBACK_GEO_BLOCKLIST:
        return "fallback blocklist"

    # Rule 4b-bis: Directional/relative phrases (A-方位泛称 from errata KB)
    if name in _DIRECTIONAL_RELATIVE_PHRASES:
        return "directional/relative phrase"

    # Rule 4b-ter: Buddhist/Daoist concepts (A-概念非地名)
    if name in _BUDDHIST_CONCEPTS:
        return "buddhist concept"

    # Rule 4b-quater: Descriptive phrases ending with "处/之处/所在/之地"
    # "三藏被擒处", "王夫人处" 类描述短语
    if n >= 2 and name.endswith("处") and not name.endswith(("出处", "住处", "去处", "归处")):
        # 过滤人名+处 / 动词+处 模式
        # 保留有意义的地方名: 如"张家处"不算, 但"贾母处"算 (描述+人名开头)
        return "descriptive phrase (X+处)"
    if name.endswith(_DESCRIPTIVE_SUFFIXES):
        return "descriptive phrase"

    # Rule 4b-quinque: Person title suffixes (A-非地名 - people not places)
    # "XX大王"/"XX大圣" 等人物称号
    if n >= 3 and name.endswith(_PERSON_TITLE_SUFFIXES):
        # 豁免: 历史君主 (如"秦始皇"类不会进地点提取), 以及明确地点后缀组合
        return "person title, not location"

    # Rule 4c: Genre-specific facility filtering (v0.63.0 Story 4.1)
    # Fantasy/wuxia: allow expanded whitelist (洞天, 福地, 仙府 etc.)
    if genre in ("fantasy", "wuxia") and name in _FANTASY_LOCATION_WHITELIST:
        return None  # Explicitly pass — overrides any later rule
    # Realistic/urban: filter standalone generic facilities (区政府, 网吧 etc.)
    if genre in ("realistic", "urban") and name in _REALISTIC_GENERIC_FACILITIES:
        return "genre:realistic generic facility"
    # Historical: filter standalone admin facilities (府衙, 县衙 etc.)
    if genre == "historical" and name in _HISTORICAL_GENERIC_FACILITIES:
        return "genre:historical generic facility"

    # Rule 5: Contains 的 → descriptive phrase ("自己的地界", "最高的屋子")
    if "的" in name:
        return "descriptive phrase (contains 的)"

    # Rule 6: Too long → likely a descriptive phrase, not a name
    if n > 7:
        return "too long for a place name"

    # Rule 7: Relative position pattern — [generic word(s)] + [positional suffix]
    # E.g., 山上, 村外, 城中, 门口, 场外, 洞口
    if n >= 2 and name[-1] in _POSITIONAL_SUFFIXES:
        prefix = name[:-1]
        # Check if prefix is purely generic (all chars are generic suffixes or common words)
        if all(c in _GEO_GENERIC_SUFFIXES or c in "场水地天石岩土沙草木树竹" for c in prefix):
            return f"relative position ({prefix}+{name[-1]})"

    # Rule 8: Generic modifier + generic suffix — no specific name part
    # E.g., 小城, 大山, 一个村子, 小路, 石屋
    if n >= 2:
        for mod in _GENERIC_MODIFIERS:
            if name.startswith(mod):
                rest = name[len(mod):]
                # Rest is purely generic chars (or generic + 子/儿 diminutive)
                rest_clean = rest.rstrip("子儿")
                if rest_clean and all(c in _GEO_GENERIC_SUFFIXES for c in rest_clean):
                    return f"generic modifier + suffix ({mod}+{rest})"
                break  # Only check first matching modifier

    # Rule 9: 2-char with both chars being generic — e.g., 村落, 山林, 水面
    # These lack a specific name part. BUT exclude X+州/城/镇/县/国 combos
    # because they are often real place names (江州, 海州, 青州, 沧州, etc.)
    if n == 2:
        # Don't filter X+administrative_suffix — these are typically real place names
        if name[1] not in "州城镇县国省郡府":
            if name[0] in _GEO_GENERIC_SUFFIXES | frozenset("水天地场石土半荒深远近") and name[1] in _GEO_GENERIC_SUFFIXES | frozenset("面子落处口边旁"):
                return "two-char generic compound"

    # Rule 10: Starts with demonstrative/direction + 边/里/面/处
    # E.g., "七玄门这边" would be caught if LLM extracts it
    if n >= 3 and name[-1] in "边里面处" and name[-2] in "这那":
        return "demonstrative + directional"

    # Rule 11: Ends with 家里/家中/那里/这里 — person + location suffix
    # E.g., "王婆家里", "武大家中", "林冲那里"
    for suf in ("家里", "家中", "那里", "这里", "府上", "住处", "门前", "屋里"):
        if n > len(suf) and name.endswith(suf):
            return f"person + location suffix ({suf})"

    # Rule 12: Single char that is a building part (not geo feature)
    # 厅/堂/楼/阁/殿 alone are not specific place names
    if n == 1 and name in "厅堂楼阁殿亭阶廊柜":
        return "single-char building part"

    # Rule 13: 2-char ending with 里/中/内/外/上/下 where first char is a facility word
    # E.g., 店里, 牢中, 庙内, 帐中
    if n == 2 and name[1] in "里中内外上下" and name[0] in "店牢庙帐棚洞窑库坑井":
        return "facility + positional"

    # Rule 14: Compound positional phrase — generic area/structure + 里/中/内/外/上/下
    # E.g., 后花园中, 冈子下, 前门外, 书案边, 草堂上
    # Pattern: 3-4 char name ending with positional suffix where the base is a generic term
    if n >= 3 and name[-1] in "里中内外上下前后边旁处":
        base = name[:-1]
        _GENERIC_BASES = frozenset({
            "后花园", "前花园", "后院子", "前院子", "大门", "后门", "前门", "侧门",
            "冈子", "山坡", "岭上", "坡下", "崖下", "岸边", "河畔",
            "书案", "桌案", "床头", "窗前", "屏风", "帐帘", "阶梯",
            "墙角", "墙根", "门槛", "门洞", "门扇", "院墙",
        })
        if base in _GENERIC_BASES:
            return f"compound positional ({base}+{name[-1]})"

    # Rule 15: Quantifier prefix + descriptive filler + generic suffix
    # E.g., "某条偏僻小路", "一个破旧山洞", "一片荒凉之地"
    _QUANT_PREFIXES = (
        "某条", "某个", "某座", "某片", "某处",
        "一条", "一个", "一座", "一片", "一处",
    )
    _GENERIC_TRAIL = (
        "洞穴", "通道", "山洞", "小路", "大路", "小道", "大道",
        "山路", "水路", "地方", "之地", "之处", "峡谷", "山谷",
        "路", "道", "洞", "房", "殿", "厅", "屋", "廊",
    )
    if n >= 3:
        for prefix in _QUANT_PREFIXES:
            if name.startswith(prefix):
                for trail in _GENERIC_TRAIL:
                    if name.endswith(trail) and len(name) <= len(prefix) + 4 + len(trail):
                        return f"quantifier + filler + generic ({prefix}...{trail})"
                break  # Only check first matching prefix

    # Rule 16: Descriptive adjective + generic location tail
    # E.g., "偏僻地方", "荒凉之地", "隐秘角落", "广阔地带"
    _DESCRIPTIVE_ADJECTIVES = frozenset({
        "偏僻", "荒凉", "偏远", "僻静", "幽静", "隐秘", "神秘",
        "安静", "清幽", "阴暗", "黑暗", "宽敞", "狭窄",
        "破旧", "简陋", "豪华", "广阔",
    })
    _GENERIC_TAILS = frozenset({
        "地方", "之地", "之处", "角落", "所在", "地带", "地界",
    })
    for adj in _DESCRIPTIVE_ADJECTIVES:
        if name.startswith(adj):
            tail = name[len(adj):]
            if tail in _GENERIC_TAILS:
                return f"descriptive adj + generic tail ({adj}+{tail})"
            break

    # Rule 18: "角色名 + 房间后缀" patterns (宝玉屋内, 贾母房中, 紫鹃房里)
    # These are character rooms, too specific / ephemeral to be useful locations.
    _ROOM_ENDINGS = ("屋内", "屋里", "屋中", "房内", "房里", "房中", "室中", "室内", "室里")
    if n >= 4 and any(name.endswith(e) for e in _ROOM_ENDINGS):
        return "character room suffix"

    # Rule 19: LLM noise — names ending with non-geographic suffixes (花果山届, 某地的时候)
    _NOISE_SUFFIXES = ("届", "届时", "的时候", "的地方", "那里的", "这里的")
    if any(name.endswith(s) for s in _NOISE_SUFFIXES):
        return f"noise suffix ({name[-2:]})"

    # v0.71.1 — Phase B S6: cross-novel structural patterns
    # Rule 20: "X国界/X城池/X城门/X城头/X城外" — descriptive admin suffix variants.
    # These are references like "border/walled city/gate" — never canonical locations.
    # Blocked for n > suffix_len + 1 (must have a real prefix name).
    _VARIANT_SUFFIXES = ("国界", "城池", "城门", "城头", "城外", "城内", "城中")
    for vs in _VARIANT_SUFFIXES:
        if n > len(vs) + 1 and name.endswith(vs):
            return f"administrative variant suffix ({vs})"

    # Rule 21: "X山路/X山顶/X山下/X山脚/X山道/X山口" — mountain-descriptor phrases.
    # Always descriptive ("path up the mountain", "mountain peak" etc.), never
    # a standalone location name.
    _MOUNTAIN_DESC_SUFFIXES = ("山路", "山顶", "山脚", "山下", "山道", "山口", "山腰")
    for ms in _MOUNTAIN_DESC_SUFFIXES:
        if n > len(ms) + 1 and name.endswith(ms):
            return f"mountain descriptor suffix ({ms})"

    # Rule 22: "X + 边/旁/岸/口/头" describing locations near a feature
    # 东南角井边 / 苇坑边 / 大观园山石边 / 沁芳桥头 / 山脚边
    # These are positional references relative to a landmark.
    if n >= 4 and name[-1] in "边旁岸口头":
        # Count how many chars are geographic feature words
        feature_chars = sum(1 for c in name[:-1] if c in _GEO_GENERIC_SUFFIXES)
        # If half or more of the prefix chars are generic geo features, it's descriptive
        if feature_chars >= (n - 1) // 2:
            return f"positional landmark reference ({name[-1]})"

    # Rule 23: "方位 + 名词 + 位置" — 东南角井边 / 西边穿堂儿 / 大观园山石边
    # Pattern: starts with a direction word followed by compound nouns
    _DIRECTION_PREFIXES = ("东南", "西南", "东北", "西北", "正东", "正西", "正南", "正北")
    if n >= 5:
        for dp in _DIRECTION_PREFIXES:
            if name.startswith(dp):
                return f"direction prefix compound ({dp})"

    # Rule 24: "X处/X中屋子里" — nested positional, clearly descriptive
    if n >= 5 and (name.endswith("屋子里") or name.endswith("屋中")
                    or name.endswith("房子里") or name.endswith("院子里")):
        return "nested room phrase"

    return None


def _infer_type_from_name(name: str, genre: str | None = None) -> str:
    """Infer location type from Chinese name suffix with genre-aware gating.

    Prevents fantasy/classical suffixes (e.g. '海', '门'->'门派', '洞'->'洞府')
    from misclassifying modern/realistic places like '上海', '安昌门', '三环洞'.
    """
    from src.extraction.genre import NON_CLASSICAL_GENRES, normalize_genre_hint

    exact = _EXACT_LOCATION_TYPE_OVERRIDES.get(name)
    if exact:
        return exact
    for suffix, type_label in _MODERN_FIRST_SUFFIX_TO_TYPE:
        if name.endswith(suffix) and len(name) > len(suffix):
            return type_label
    normalized_genre = normalize_genre_hint(genre)
    skip_classical = normalized_genre in NON_CLASSICAL_GENRES
    for suffix, type_label in _SUFFIX_TO_TYPE:
        if name.endswith(suffix) and len(name) > len(suffix):
            if skip_classical:
                if suffix in _CLASSICAL_ONLY_SUFFIX_TYPES:
                    return "区域"
                if suffix in _MODERN_BUILDING_REMAP:
                    return _MODERN_BUILDING_REMAP[suffix]
            return type_label
    return "区域"


# ── Generic person candidates for disambiguation ─────────────────────
# These are valid unnamed characters that should be disambiguated with
# their chapter's primary setting location, not filtered out.
# E.g., "樵夫" → "灵台方寸山·樵夫" to distinguish from other chapters' 樵夫.
def _is_generic_person(
    name: str, genre: str | None = None, *, known_names: set[str] | None = None,
) -> str | None:
    """Check if a person name is generic/invalid.

    Genre-aware: fantasy allows 仙人/妖兽 etc.; realistic adds title filtering.
    Returns a reason string if filtered, or None if kept.
    """
    from src.extraction.local_participants import is_local_reference
    if is_local_reference(name):
        return "chapter-local participant, not a permanent person identity"
    # Fantasy whitelist: skip generic check for xianxia character types
    if genre in ("fantasy", "wuxia") and name in _FANTASY_PERSON_WHITELIST:
        return None

    if name in _GENERIC_PERSON_WORDS:
        return "generic person reference"

    # Pure title without surname: "堂主", "长老" alone (not "岳堂主", "张长老")
    if name in _PURE_TITLE_WORDS:
        return "pure title without surname"

    # Realistic/urban/mystery/scifi: additional title filtering (无姓氏时)
    from src.extraction.genre import NON_CLASSICAL_GENRES, normalize_genre_hint
    if normalize_genre_hint(genre) in NON_CLASSICAL_GENRES and name in _REALISTIC_TITLE_ADDITIONS:
        return "realistic title without surname"

    _COMMON_SURNAMES = frozenset(
        "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
        "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐"
        "费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
        "和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁"
        "杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
        "虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚"
    )

    import re as _re

    if _re.fullmatch(r"(?:老|年轻|年老|中年)(?:妇人|男人|女人|男子|女子|先生)", name):
        return "generic age/gender reference"

    if _re.fullmatch(
        r"(?:那个|这个|那位|这位|那名|这名|某个|一个)(?:男孩|女孩|小孩|孩子|少年|少女|青年|男子|女子|男人|女人|老人|老头|老太|老太婆|大汉|小伙|姑娘|家伙|路人|妇女|妇人|居民|病人|医生|护士)",
        name,
    ):
        return "deictic generic person reference"

    if name in {"邻居", "街坊", "村里人", "城里人", "围观者", "旁观者", "乡亲们", "老乡"}:
        return "generic bystander reference"

    if (
        len(name) >= 3
        and (
            name.endswith("们")
            or name.endswith((
                "居民", "民众", "群众", "百姓", "村民", "镇民", "市民", "年轻人",
                "行人", "旁人", "游客", "宾客", "员工", "职员", "工人", "观众",
            ))
            or _re.fullmatch(
                r"[一二三四五六七八九十两几数\d]+[个名位]?(?:女孩|男孩|女人|男人|老人|小孩|孩子|姑娘|小伙|青年|年轻人|壮汉|大汉|居民)",
                name,
            )
        )
    ):
        return "collective resident/bystander group"

    # 明确人物的亲属引用可作为固定身份，任意外貌/关系描述仍不是姓名。
    kinship = _re.fullmatch(
        r"(.+)的(?:[一二三四五六七八九十\d]+)?"
        r"(?:娘|母亲|父亲|妻子|丈夫|老婆|媳妇|儿子|女儿|爷爷|奶奶|祖父|祖母|"
        r"外公|外婆|伯父|伯母|叔叔|叔父|婶婶|婶娘|姑姑|姑母|姨妈|姨母|舅舅|舅父|"
        r"哥哥|姐姐|弟弟|妹妹|哥|姐|弟|妹|叔|伯|舅|姑|姨)", name,
    )
    if kinship and known_names and kinship[1] in known_names:
        if _is_generic_person(kinship[1], genre) is None:
            return None

    # 张夫人、莱奥塔尔夫人等尊称带有身份；一位夫人、年轻先生等只有描述。
    for title in ("夫人", "先生"):
        if not name.endswith(title) or name == title:
            continue
        identifier = name[:-len(title)]
        descriptive = identifier.startswith((
            "一位", "一个", "某", "那", "这", "年轻", "年老", "中年", "老年",
            "漂亮", "美丽", "陌生", "瘦弱", "高个", "白发", "黑发", "身穿", "衣着",
        )) or "的" in identifier
        if not descriptive and _re.fullmatch(r"[\w·・‧'.’ -]+", identifier):
            if known_names and identifier in known_names:
                return None
            if _is_generic_person(identifier, genre) is None and (
                identifier[0] in _COMMON_SURNAMES or 3 <= len(identifier) <= 8
            ):
                return None

    # Descriptive person references: "墨大夫女儿", "韩家二弟", "村长的妻子"
    # These describe a relationship to another character, not a standalone name.
    _DESCRIPTIVE_SUFFIXES = ("女儿", "儿子", "妻子", "丈夫", "夫人",
                             "老婆", "媳妇", "母亲", "父亲", "弟子")
    if len(name) >= 4 and any(name.endswith(s) for s in _DESCRIPTIVE_SUFFIXES):
        return f"descriptive person reference (ends with {name[-2:]})"

    # ── Pattern-based rules (cover open-ended variations) ──

    # P1: "众X" / "群X" prefix — group references (众灵官, 群妖, 群魔, 群怪, etc.)
    if name.startswith(("众", "群")) and len(name) >= 2:
        return "group reference (众/群+)"

    # P1b: vague large-quantity collective prefix — "百十群妖", "数十小妖",
    # "无数妖兵", "一群小妖", "成群结队的..." (no measure word, just a crowd)
    if name.startswith((
        "百十", "数十", "数百", "数千", "无数", "许多", "成群",
        "一群", "一伙", "一干", "一众", "几十", "几百", "众多",
    )) and len(name) >= 3:
        return "vague collective reference"

    # P2: Numeric quantifier + group — "三十六员雷将", "十万天兵", "五百灵官"
    if _re.match(r"^[一二三四五六七八九十百千万几数]+.{0,3}[员个名位只匹头条]", name):
        return "quantified group reference"
    # Also: pure numeric prefix + group suffix
    _GROUP_SUFFIXES = ("天兵", "灵官", "雷将", "雷神", "金刚", "菩萨",
                       "天王", "天将", "小妖", "妖精", "鬼卒", "阴兵")
    if any(name.endswith(s) for s in _GROUP_SUFFIXES) and len(name) > len(name.rstrip("天灵雷金菩王将小妖精鬼卒阴兵")):
        pass  # Already handled by exact match or prefix rule above

    # P3: "X部众神" / "X部众X" — department/division group
    if "部众" in name:
        return "department group reference"

    # P4: Single Chinese surname alone — "张", "刘", "庞" (1 char, common surname)

    if len(name) == 1 and name in _COMMON_SURNAMES:
        return "bare surname (not a character name)"

    # P5: "X的Y" pattern — descriptive, not a proper name
    if "的" in name and len(name) >= 4:
        return "descriptive reference (contains 的)"

    # P6: Pure official title ending in 官/使/监/尉 without personal name prefix
    # Catches: 黄门官, 当驾官, 阁门大使, 监丞, 监副, 典簿
    _OFFICIAL_SUFFIXES = ("官", "使", "监", "尉", "丞", "副", "簿")
    if len(name) >= 2 and name[-1] in _OFFICIAL_SUFFIXES:
        # Allow if has a known surname prefix (e.g., 魏征, 张天师)
        if not (name[0] in _COMMON_SURNAMES and len(name) <= 4):
            # Check if it's a pure title (no personal identifier)
            if all(c not in name for c in _COMMON_SURNAMES) or len(name) >= 4:
                pass  # Don't over-filter — many are valid (太白金星, etc.)

    # P7: Group number pattern — "四大X", "五X", "八X", "十X" where X is role
    _GROUP_ROLES = ("天王", "金刚", "天师", "菩萨", "元帅", "功曹",
                    "揭谛", "健将", "天丁", "星君", "罗汉")
    import re as _re2
    if _re2.match(r"^[二三四五六七八九十]+[大]?", name):
        for role in _GROUP_ROLES:
            if name.endswith(role):
                return f"numbered group reference ({role})"

    # P8 (v0.71.1): 姓+氏 pattern — 红楼梦多人共用的称谓 (李氏/王氏/甄氏)
    # Delegates to name_authority single source of truth.
    from src.services.name_authority import COMPOUND_SURNAMES, is_surname_plus_shi
    if is_surname_plus_shi(name):
        return "surname+氏 (generic title for married women)"

    # P8b: [地名/机构/泛修饰]+职业/人群 复合泛称（如 林浦血头 / 林浦年轻人 / 丝厂工人 / 男医生）；
    # 单字常见姓+职业（如 李血头 / 沈血头 / 陈医生 / 张队长）及复姓+职业仍视为具体人物。
    _ROLE_SUFFIXES_LONG = (
        "血头", "医生", "大夫", "护士", "工人", "职员", "农民", "队长", "书记",
        "主任", "经理", "老板", "老板娘", "伙计", "掌柜", "跑堂", "服务员",
        "门卫", "保安", "司机", "年轻人", "中年人", "老年人", "老头子", "老婆子",
        "学生", "老师", "校长", "记者", "警察", "警官",
        "安检员", "调度员", "售票员", "列车员", "营业员", "工作人员",
    )
    _GENERIC_PREFIX_CHARS = frozenset("老小大小男女新旧穷富坏好")
    for role_sfx in _ROLE_SUFFIXES_LONG:
        if len(name) > len(role_sfx) and name.endswith(role_sfx):
            prefix = name[:-len(role_sfx)]
            is_surname_prefix = (
                (len(prefix) == 1 and prefix in _COMMON_SURNAMES and prefix not in _GENERIC_PREFIX_CHARS)
                or prefix in COMPOUND_SURNAMES
            )
            if not is_surname_prefix:
                return f"location/modifier+role generic reference ({name})"

    # 译名/外文姓名的长度不同于中文短名，不能按十字阈值删除真实人物。
    translated = _re.fullmatch(r"[\w-]+(?:[·・‧][\w-]+)+", name)
    foreign = _re.fullmatch(r"[A-Za-zÀ-ÖØ-öø-ÿĀ-žА-Яа-яЁё]+(?:[ .'’-][A-Za-zÀ-ÖØ-öø-ÿĀ-žА-Яа-яЁё]+)*\.?", name)
    if translated or foreign:
        return None

    # P9: 无姓名结构的长描述仍拦截；不把句子/装束拼成长角色名。
    # 例:"飞东洋游普世感恩行孝黄毛红嘴白鹦哥" (15字)
    if len(name) >= 10:
        return f"descriptive long name ({len(name)} chars)"

    return None


# CJK character variant normalization — map uncommon/archaic forms to standard forms.
# Prevents duplicates like "南瞻部洲" vs "南赡部洲" (same place, different writing).
def _normalize_char_variants(name: str) -> str:
    """Replace archaic/variant CJK characters with their standard equivalents."""
    # 第一轮: 专名精确修正 (安全, 不会误伤)
    if name in _EXACT_NAME_CORRECTIONS:
        return _EXACT_NAME_CORRECTIONS[name]
    # 第二轮: 字符级替换 (仅真正的archaic chars, 不含多义字如"膳")
    for old, new in _CHAR_VARIANTS.items():
        if old in name:
            name = name.replace(old, new)
    # 第三轮: 替换后再次检查专名表 (处理"南膳部洲"→字符替换→"南赡部洲"重复匹配)
    if name in _EXACT_NAME_CORRECTIONS:
        return _EXACT_NAME_CORRECTIONS[name]
    return name


def get_name_variant_hint(name: str) -> dict | None:
    """Check if a name is a known typo/variant and return hint info.

    Returns dict with keys: canonical, variant_type, note.
    Returns None if name is already canonical.
    """
    # Check exact corrections (typos, LLM variants)
    canonical = _EXACT_NAME_CORRECTIONS.get(name)
    if canonical:
        return {
            "canonical": canonical,
            "variant_type": "typo",
            "note": f"疑似笔误：{name} → {canonical}",
        }
    # Check character-level variants
    normalized = name
    for old, new in _CHAR_VARIANTS.items():
        if old in normalized:
            normalized = normalized.replace(old, new)
    if normalized != name:
        return {
            "canonical": normalized,
            "variant_type": "char_variant",
            "note": f"字形变体：{name} → {normalized}",
        }
    return None


def _clamp_name(name: str) -> str:
    """Clean and truncate location name."""
    name = name.strip()
    # Normalize character variants (瞻→赡, 倶→俱, etc.)
    name = _normalize_char_variants(name)
    # Split on Chinese/English list separators, take first element
    for sep in ("、", "，", "；", ",", ";"):
        if sep in name:
            name = name.split(sep)[0].strip()
            break
    if len(name) > _NAME_MAX_LEN:
        return name[:_NAME_MAX_LEN]
    return name
