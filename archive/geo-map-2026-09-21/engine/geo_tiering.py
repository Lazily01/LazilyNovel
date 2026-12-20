"""地名分层与图标分类（从冻结区抽出的 175 行纯函数 + 其数据表）。

为什么存在
----------
地图渲染路径（`visualization_service/map.py`）只需要
世界结构 Agent 里的**两个纯分类函数**：`_classify_tier` / `_classify_icon`。
2026-09-19 归档「层级重建链」（ADR-0002 冻结区的 5 个模块，约 1 万行）时，
把这两个函数连同它们依赖的数据表（8 张，243 行）抽到这里 ——
这样地图读路径就**完全不再依赖冻结区**，否则移走模块地图会断。

与原实现的唯一差异：原来的实例方法 `_classify_tier`、读 `self.structure`
（只用到 `novel_genre_hint` 与 `type_hierarchy` 两个字段），现在改为显式传 `structure`。
**其余逐行照搬**，并有等价性测试保证行为不变
（`tests/test_geo_tiering_parity.py`：对真实书的全部地点比对新旧两条路径的输出）。

⚠️ 这些数据表是从「红楼梦/西游记」的人工审核里长出来的，对现代网文命中有限
（详见 docs/reviews/10-geo-archive-impact-inventory.md 与
docs/reviews/zcode-changes-2026-09-19.md 的讨论）。要泛化它们，先建网文量尺。
"""
from __future__ import annotations

from src.models.world_structure import (  # noqa: F401
    LocationIcon,
    LocationTier,
)


TIER_ORDER: dict[str, int] = {
    "world": 0, "continent": 1, "kingdom": 2, "region": 3,
    "city": 4, "site": 5, "building": 6,
}

_TIER_NAMES = list(TIER_ORDER.keys())

_ADMIN_TIER_MAP: dict[str, str] = {
    # region level（省/大区——国家下一级）
    "省": "region", "自治区": "region", "州": "region",
    "地区": "region", "道": "region",
    # city level
    "市": "city", "直辖市": "city", "县": "city", "区": "city",
    "郡": "city", "府": "city", "路": "city",
    # site level
    "镇": "site", "乡": "site", "公社": "site",
    "集镇": "site", "街道": "site",
    # site level（居民点）
    "村": "site", "庄": "site", "屯": "site", "寨": "site",
    "大队": "site", "生产队": "site", "自然村": "site",
}

_FANTASY_TIER_MAP: dict[str, str] = {
    "洲": "continent", "大陆": "continent", "界": "continent", "域": "continent",
    "大海": "continent", "洋": "continent",
    "国": "kingdom", "王国": "kingdom", "帝国": "kingdom",
    "城": "city", "城市": "city", "都": "city", "镇": "city",
    "宗": "region", "门": "region", "派": "region",
    "山": "region", "海": "region", "林": "region", "江": "region",
    "岛": "region", "谷": "region",
    "宫": "site",
}

_FACILITY_TIER_MAP: dict[str, str] = {
    "学校": "building", "医院": "building", "工厂": "building",
    "车站": "building", "饭店": "building", "旅馆": "building",
    "公司": "building", "机关": "building", "银行": "building",
    "殿": "building", "堂": "building", "阁": "building",
    "楼": "building", "房": "building", "室": "building", "厅": "building",
    "宿舍": "building",
    "操场": "site", "广场": "site", "院子": "site",
    "饭场": "site", "窑洞": "site",
}

_NAME_SUFFIX_TIER: list[tuple[str, str]] = [
    # ── 3+ char suffixes ──
    ("自治区", "region"),
    ("直辖市", "city"),
    ("黑龙江", "region"),  # 黑龙江省 — protect from 1-char 江→region
    # Water-body suffixes — small water features are site-level, not continents
    ("河汊", "site"), ("水汊", "site"),
    ("海湾", "site"), ("湖湾", "site"), ("河湾", "site"), ("江湾", "site"),
    ("河滩", "site"), ("海滩", "site"), ("滩涂", "site"),
    ("溪流", "site"), ("瀑布", "site"), ("山溪", "site"),
    # Sci-fi / astronomy suffixes
    ("太阳系", "continent"),  # solar system — continent-level for hierarchy
    ("银河系", "world"),      # galaxy — world-level
    ("恒星系", "continent"),  # star system
    ("星系", "continent"),    # generic star system
    ("天文台", "site"),       # observatory
    ("观测站", "site"),       # observation station
    ("基地", "site"),         # base/facility — 红岸基地, 第二红岸基地
    ("控制中心", "site"),     # control center
    ("加速器", "site"),       # particle accelerator
    ("发电站", "site"),       # power station
    # ── 2-char suffixes ──
    ("大陆", "continent"),
    ("王国", "kingdom"),
    ("帝国", "kingdom"),
    ("山脉", "region"),
    ("坊市", "site"),   # 坊市 = marketplace in fantasy, not municipality
    ("县城", "city"),   # "县城" = county seat, functions as a city/town
    ("地区", "kingdom"),
    ("城市", "city"),
    ("城池", "city"),
    ("公社", "city"),
    # Common building compound suffixes
    ("客栈", "building"),
    ("酒楼", "building"),
    ("酒馆", "building"),
    ("茶馆", "building"),
    ("茶楼", "building"),
    ("当铺", "building"),
    ("药铺", "building"),
    ("牌坊", "site"),
    ("书院", "building"),
    ("祠堂", "building"),
    ("宅院", "building"),
    ("府邸", "building"),
    ("洞府", "building"),  # cultivation cave dwelling
    # Residential 府 — noble/official residences (NOT administrative prefectures)
    # 荣国府/宁国府 are mansions, not kingdoms; without this, 府→kingdom(2) causes
    # direction validation to flip 金陵城(city=4)→荣国府(kingdom=2) incorrectly.
    ("王府", "site"),    # 恭王府 — prince residence
    ("侯府", "site"),    # 侯爵 residence
    ("国府", "site"),    # 荣国府, 宁国府 — noble family estates
    ("公府", "site"),    # 国公 residence
    ("相府", "site"),    # 丞相 residence
    ("帅府", "site"),    # 元帅 residence
    ("码头", "site"),
    ("渡口", "site"),
    ("胡同", "site"),
    # ── 2-char: real-world cities ending in 海 (protect from 1-char "海"→region) ──
    ("上海", "city"),
    ("珠海", "city"),
    ("威海", "city"),
    ("北海", "city"),    # 广西北海市 (not 四海之北海)
    ("青海", "continent"),  # 青海省
    ("大海", "region"),  # 东洋大海 etc. — large but not continent-scale for layout
    # ── 2-char: province/city exceptions for 1-char 江→region ──
    ("浙江", "continent"),  # 浙江省
    ("镇江", "city"),
    ("九江", "city"),
    ("湛江", "city"),
    ("丽江", "city"),
    ("阳江", "city"),
    ("内江", "city"),
    ("吴江", "city"),
    # ── 2-char: city exception for 1-char 原→region ──
    ("太原", "city"),
    # ── 2-3 char: protect X界 compounds that are NOT continents ──
    ("国东界", "region"),  # 天竺国东界 — eastern border of a kingdom
    ("藏界", "region"),    # 乌斯藏界 — Tibetan region border
    ("国界", "region"),    # 天竺国界, 西番哈咇国界 — border of a kingdom
    ("世界", "region"),    # 极乐世界, 西方极乐世界 — realm concept, not continent
    ("法界", "region"),    # 龙宫法界 — dharma realm
    ("苦界", "region"),    # 血盆苦界 — hell layer
    ("仙景界", "region"),  # 落伽仙景界 — scenic realm
    # ── 2-char: protect 洲 compounds ──
    ("部洲", "continent"),  # 四大部洲 = collective → protect, but also 南赡部洲 etc.
    ("瀛洲", "region"),     # 瀛洲 — mythical island, not continent
    # ── 1-char: macro geography (continent) ──
    ("省", "region"),
    ("界", "continent"),   # 幽冥界, 仙界 — true realm-level (after 2-char filters above)
    ("洲", "continent"),
    ("域", "continent"),
    ("洋", "continent"),  # 太平洋, 大西洋 — oceans are continent-scale
    ("海", "region"),    # seas are region-scale, not continent (avoids cardinal position competition)
    # ── 1-char: kingdom ──
    ("国", "kingdom"),
    ("道", "kingdom"),   # Song dynasty administrative route
    ("府", "kingdom"),   # 开封府, 大名府, etc.
    ("州", "kingdom"),
    ("市", "kingdom"),
    # ── 1-char: region ──
    ("郡", "region"),
    ("县", "region"),
    ("山", "region"),
    ("岭", "region"),
    ("岛", "region"),
    ("谷", "region"),
    ("湖", "region"),
    ("河", "region"),
    ("江", "region"),     # 长江, 金沙江 — major rivers
    ("林", "region"),
    ("原", "region"),     # 中原, 黄土高原 — plains/plateaus
    ("峡", "region"),     # 三峡, 龙门峡 — gorges
    ("泊", "region"),     # 梁山泊 — marshes/lakes
    ("湾", "region"),     # 海湾
    ("境", "region"),    # 太虚幻境, 仙境, 幻境 — realm/domain
    # ── 1-char: city ──
    ("城", "city"),
    ("都", "city"),
    ("镇", "city"),
    ("乡", "city"),
    ("京", "city"),     # 神京, 南京, 东京 — capital city
    # ── 1-char: site ──
    ("村", "site"),
    ("庄", "site"),
    ("寨", "site"),
    ("屯", "site"),
    ("营", "site"),
    ("峰", "site"),
    ("坡", "site"),
    ("崖", "site"),
    ("岗", "site"),
    ("冈", "site"),
    ("洞", "site"),
    ("窟", "site"),
    ("穴", "site"),
    ("泉", "site"),
    ("潭", "site"),
    ("溪", "site"),
    ("关", "site"),
    ("坊", "site"),     # marketplace area
    ("沟", "site"),     # 穷山沟
    ("街", "site"),     # 长安街
    ("巷", "site"),     # 柳巷
    ("墓", "site"),     # 英雄墓
    ("陵", "site"),     # 皇陵
    ("桥", "site"),     # 断桥
    ("坝", "site"),     # 大坝
    ("堡", "site"),     # 铁堡
    ("哨", "site"),     # 前哨
    ("弄", "site"),     # 石库弄
    ("寺", "site"),
    ("庙", "site"),
    ("观", "site"),
    ("庵", "site"),
    ("祠", "site"),
    ("园", "site"),      # 大观园, 会芳园 — 户外区域
    ("宫", "site"),      # 龙宫, 月宫, 天宫 — palace complexes containing 殿/阁
    ("池", "site"),      # 瑶池, 莲花池
    ("苑", "site"),      # 御苑, 上苑 — garden compounds
    ("渊", "site"),      # 万丈渊, 龙渊 — abyss
    # ── 1-char: building ──
    ("殿", "building"),
    ("堂", "building"),
    ("阁", "building"),
    ("楼", "building"),
    ("塔", "building"),
    ("亭", "building"),
    ("房", "building"),
    ("室", "building"),
    ("厅", "building"),
    ("院", "building"),
    ("馆", "building"),
    ("铺", "building"),
    ("店", "building"),
    ("家", "building"),
    ("宅", "building"),
    ("舍", "building"),
    ("居", "building"),  # 静心居
    ("轩", "building"),  # 怡红轩
    ("斋", "building"),  # 蘅芜斋
    ("棚", "building"),  # 木香棚, 瓜棚
    ("架", "building"),  # 荼蘼架, 葡萄架
    ("窗", "building"),  # 临窗
    ("台", "building"),  # 擂台, 点将台, 高台
    ("门", "building"),  # 月洞门, 角门 — gates within compounds
    ("坞", "site"),      # 芭蕉坞 — garden area
    ("径", "site"),      # 羊肠小径 — path/trail
]

_PRC_PROVINCES = frozenset({
    "北京", "北京市", "上海", "上海市", "天津", "天津市", "重庆", "重庆市",
    "河北", "河北省", "河南", "河南省", "山东", "山东省", "山西", "山西省",
    "陕西", "陕西省", "甘肃", "甘肃省", "青海", "青海省", "辽宁", "辽宁省",
    "吉林", "吉林省", "黑龙江", "黑龙江省", "江苏", "江苏省", "浙江", "浙江省",
    "安徽", "安徽省", "江西", "江西省", "福建", "福建省", "湖南", "湖南省",
    "湖北", "湖北省", "广东", "广东省", "海南", "海南省", "四川", "四川省",
    "贵州", "贵州省", "云南", "云南省", "台湾", "台湾省",
    "内蒙古", "内蒙古自治区", "广西", "广西壮族自治区", "西藏", "西藏自治区",
    "宁夏", "宁夏回族自治区", "新疆", "新疆维吾尔自治区",
    "香港", "香港特别行政区", "澳门", "澳门特别行政区",
})

_PRC_MUNICIPALITIES = frozenset({
    "北京", "北京市", "上海", "上海市", "天津", "天津市", "重庆", "重庆市",
})


def classify_tier(
    structure, name: str, loc_type: str, parent: str | None, level: int = 0,
    llm_tier: str = "",
) -> str:
    """Classify a location into a spatial tier using multi-signal fusion.

    Layer 0: World-level special cases.
    Layer 1: Name suffix matching (highest priority — name is reliable).
    Layer 2: Explicit type keyword matching (genre-ordered maps, skip vague types).
    Layer 3: Learned type hierarchy (from WorldStructure.type_hierarchy).
    Layer 4: Legacy heuristics (level-based fallback).
    Layer 5: Parent tier constraint (child cannot be >= parent).

    llm_tier: the tier previously stored by the LLM world-structure pass.
    Used only as a fallback when the deterministic layers (1-4) miss —
    deterministic suffix/type rules outrank LLM guesses (the LLM routinely
    mislabels 北京 as continent or 省 as kingdom).
    """
    assert structure is not None

    # Vague types that LLM uses as catch-all — treat as uninformative
    _VAGUE_TYPES = {"区域", "地点", "地方", "位置", "场景"}
    effective_type = "" if loc_type in _VAGUE_TYPES else loc_type

    # ── Layer 0: world-level & well-known special cases ──
    if any(kw in name for kw in ("三界", "天下")) or "世界" in loc_type:
        return LocationTier.world.value
    # v0.67.1: Celestial/mythological realm classification.
    # 天庭 is a continent-level celestial realm (containing 南天门/灵霄宝殿 etc.)
    # 天宫 is ambiguous (could be 天庭 synonym or a specific palace) → region
    # 四大部洲 is a collective noun ("the four continents"), not a single continent → region
    if name == "天庭":
        return LocationTier.continent.value
    if name in ("天宫", "四大部洲"):
        return LocationTier.region.value
    if name in ("大唐", "大宋", "大明", "大清", "大汉", "大秦", "大元"):
        return LocationTier.kingdom.value

    # ── Layer 0.5: PRC province/municipality knowledge ──
    # Hard lookup outranks suffix heuristics and LLM fallbacks.
    if name in _PRC_PROVINCES:
        if name in _PRC_MUNICIPALITIES:
            return LocationTier.city.value
        return LocationTier.region.value

    # ── Layer 1: name suffix matching (name is more reliable than LLM type) ──
    raw_tier: str | None = None
    for suffix, tier in _NAME_SUFFIX_TIER:
        if name.endswith(suffix):
            raw_tier = tier
            break

    # ── Layer 2: explicit type keyword matching ──
    if raw_tier is None and effective_type:
        # Choose map priority order based on genre
        genre = structure.novel_genre_hint
        if genre in ("realistic", "urban", "historical", "wuxia"):
            tier_maps = [_ADMIN_TIER_MAP, _FACILITY_TIER_MAP, _FANTASY_TIER_MAP]
        else:
            tier_maps = [_FANTASY_TIER_MAP, _FACILITY_TIER_MAP, _ADMIN_TIER_MAP]

        for tier_map in tier_maps:
            # Try longest-match first to avoid "市" matching inside "城市"
            for kw in sorted(tier_map.keys(), key=len, reverse=True):
                if kw in effective_type:
                    raw_tier = tier_map[kw]
                    break
            if raw_tier:
                break

    # ── Layer 3: learned type hierarchy ──
    if raw_tier is None and effective_type and hasattr(structure, "type_hierarchy"):
        th = structure.type_hierarchy
        if effective_type in th:
            parent_type = th[effective_type]
            parent_type_tier = _type_to_tier(parent_type)
            if parent_type_tier:
                raw_tier = _tier_one_below(parent_type_tier)

    # ── Layer 4: legacy heuristics ──
    if raw_tier is None:
        # "国" in name (kingdom)
        if "国" in name:
            raw_tier = LocationTier.kingdom.value
        # site-level features
        elif any(kw in effective_type for kw in ("洞", "穴", "桥", "渡", "关", "隘", "泉", "潭", "崖")):
            raw_tier = LocationTier.site.value
        elif level >= 2:
            raw_tier = LocationTier.site.value
        elif llm_tier:
            pass  # stay None → Layer 4.5 picks up the LLM tier
        # region fallback for top-level locations with informative type
        elif level == 0 and parent is None and effective_type and not any(
            kw in effective_type for kw in ("城", "镇", "都", "村")
        ):
            # Orphan nodes with unrecognized type: default to site instead of
            # region to prevent inflating high-tier counts under 天下.
            raw_tier = LocationTier.site.value
        else:
            raw_tier = LocationTier.site.value

    # ── Layer 4.5: LLM tier fallback ──
    # Only when deterministic layers missed entirely. The LLM world-structure
    # pass routinely mislabels tiers (北京→continent, 省→kingdom), so its
    # value never overrides a deterministic hit.
    if raw_tier is None and llm_tier:
        raw_tier = llm_tier

    # ── Layer 5: parent tier constraint ──
    if parent and raw_tier:
        parent_tier = structure.location_tiers.get(parent)
        if parent_tier:
            parent_rank = TIER_ORDER.get(parent_tier, 3)
            child_rank = TIER_ORDER.get(raw_tier, 4)
            if child_rank < parent_rank:
                # Child should not be bigger than or equal to parent — push down
                raw_tier = _TIER_NAMES[min(parent_rank + 1, len(_TIER_NAMES) - 1)]

    return raw_tier


def _type_to_tier(loc_type: str) -> str | None:
    """Look up a location type in all tier maps and return its tier."""
    for tier_map in [_ADMIN_TIER_MAP, _FANTASY_TIER_MAP, _FACILITY_TIER_MAP]:
        for kw in sorted(tier_map.keys(), key=len, reverse=True):
            if kw in loc_type:
                return tier_map[kw]
    return None


def _tier_one_below(tier: str) -> str:
    """Return the tier one level below the given tier."""
    rank = TIER_ORDER.get(tier, 3)
    return _TIER_NAMES[min(rank + 1, len(_TIER_NAMES) - 1)]


def classify_icon(name: str, loc_type: str) -> str:
    """Classify a location's icon type based on name/type heuristics."""
    # Use name + loc_type for matching, but also check name suffixes
    # when loc_type is vague (区域, 地点, etc.)
    _VAGUE_TYPES = {"区域", "地点", "地方", "位置", "场景"}
    effective_type = "" if loc_type in _VAGUE_TYPES else loc_type
    combined = name + effective_type

    # Name suffix hints (check first — name is reliable)
    if name.endswith(("省", "自治区")) or any(kw in effective_type for kw in ("省", "自治区", "直辖市")):
        return LocationIcon.city.value
    if name.endswith(("市", "州")) or any(kw in effective_type for kw in ("市", "州", "地区", "府", "道")):
        return LocationIcon.city.value
    if name.endswith(("县", "县城")) or any(kw in effective_type for kw in ("县", "区", "郡")):
        return LocationIcon.city.value
    # cities / settlements
    if any(kw in effective_type for kw in ("城", "镇", "都", "公社", "集镇", "街道", "乡")):
        return LocationIcon.city.value
    if name.endswith(("公社", "城")):
        return LocationIcon.city.value
    if any(kw in effective_type for kw in ("村", "寨", "庄", "屯", "大队", "生产队", "自然村")):
        return LocationIcon.village.value
    if name.endswith(("村", "庄")):
        return LocationIcon.village.value
    if any(kw in combined for kw in ("营", "帐")):
        return LocationIcon.camp.value
    # institutions / facilities
    if any(kw in effective_type for kw in ("学校", "医院", "工厂", "公司", "机关")):
        return LocationIcon.temple.value  # temple icon for institutional buildings
    if any(kw in effective_type for kw in ("车站", "码头", "渡口")):
        return LocationIcon.gate.value
    # nature
    if any(kw in combined for kw in ("山", "峰", "岭", "崖")):
        return LocationIcon.mountain.value
    if any(kw in combined for kw in ("林", "森")):
        return LocationIcon.forest.value
    if any(kw in combined for kw in ("海", "河", "湖", "泉", "潭")):
        return LocationIcon.water.value
    if any(kw in combined for kw in ("沙", "漠", "荒")):
        return LocationIcon.desert.value
    # structures
    if any(kw in combined for kw in ("寺", "庙", "观", "庵")):
        return LocationIcon.temple.value
    if any(kw in combined for kw in ("宫", "殿", "府")):
        return LocationIcon.palace.value
    if any(kw in combined for kw in ("洞", "穴", "窑洞")):
        return LocationIcon.cave.value
    if any(kw in combined for kw in ("塔", "阁", "楼")):
        return LocationIcon.tower.value
    if any(kw in combined for kw in ("关", "隘")):
        return LocationIcon.gate.value
    if any(kw in combined for kw in ("传送", "入口")):
        return LocationIcon.portal.value
    if any(kw in combined for kw in ("废", "墟", "遗迹")):
        return LocationIcon.ruins.value
    return LocationIcon.generic.value
