"""WorldStructureAgent: signal scanning, heuristic updates, and LLM incremental updates.

Scans each chapter's raw text and extracted ChapterFact for world-building
signals (region divisions, layer transitions, instance entries, macro geography),
then applies lightweight keyword-based heuristics to assign locations to the
correct layer and region.

When trigger conditions are met, calls the LLM for deeper world-structure
analysis and applies incremental operations (ADD_REGION, ADD_LAYER, ADD_PORTAL,
ASSIGN_LOCATION, UPDATE_REGION, NO_CHANGE).
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
import re
from pathlib import Path
from typing import Any

from collections import Counter

# ── 公共依赖池 ──
# 本包从单文件拆成 mixin 时漏搬了大部分 import，导致各 mixin 里的名字在运行时
# 未定义（
#   world_structure_store / world_structure_override_store / consolidate_hierarchy /
#   _is_generic_location / extract_direction_hint / get_budget / json / Any …
# ）而抛 NameError。而这些 mixin 全都写 `from ._context import *`，所以正确的位置
# 就是这里。清单照拆分前的原文件 `services/world_structure_agent.py`（见 abcf121^）
# 逐行恢复。
#
# 注意：ruff 的 F821 抓不到这类缺陷 —— `import *` 会让它假设名字可能来自 star
# import，于是放弃判定（已实测）。检测脚本见 scripts/check_star_import_globals.py。
from src.db import world_structure_override_store, world_structure_store
from src.extraction.fact_validator import _is_generic_location
from src.infra.context_budget import get_budget
from src.infra.llm_client import get_llm_client  # noqa: F401  (mixin 公共依赖池)
from src.models.chapter_fact import ChapterFact
from src.models.world_structure import (
    LayerType,
    LocationIcon,
    LocationTier,
    MapLayer,
    Portal,
    WorldBuildingSignal,
    WorldRegion,
    WorldStructure,
)
from src.services.hierarchy_consolidator import consolidate_hierarchy
from src.services.location_hint_service import extract_direction_hint

logger = logging.getLogger("src.services.world_structure_agent")

# ── Signal detection keywords / patterns ─────────────────────────

# region_division
_REGION_DIV_KEYWORDS = ("分为", "划为")
_REGION_DIV_PATTERN = re.compile(
    r"(分|划)为[\d一二三四五六七八九十]+[大]?(部洲|大陆|界|域|国)"
)

# layer_transition
_LAYER_TRANS_KEYWORDS = ("上了天", "到天宫", "进了地府", "入冥界", "潜入海底")
_LAYER_TRANS_LOC_KEYWORDS = ("天宫", "天庭", "天界", "地府", "冥界", "海底", "龙宫")

# instance_entry
_INSTANCE_ENTRY_KEYWORDS = ("走进洞", "入洞", "进了洞", "进入阵")
_INSTANCE_TYPE_PATTERN = re.compile(r"(洞|府|宫|阵|秘境|幻境|禁地)")

# macro_geography — location types that indicate macro-level places
_MACRO_GEO_SUFFIXES = ("洲", "域", "界", "国")

# ── Heuristic layer-assignment keywords ──────────────────────────

_CELESTIAL_KEYWORDS = (
    "天庭", "天界", "三十三天", "大罗天",
    "离恨天", "兜率宫", "凌霄殿", "蟠桃园", "瑶池",
    "灵霄宝殿", "九天应元府",
    # Note: "天宫" removed — causes false positive on "后天宫" (古建筑).
    # Note: "天门" removed — causes false positive on "天门峰" etc.
    # Specific full names:
    "南天门", "北天门", "东天门", "西天门",
)
# Celestial keywords that require exact name match (not substring)
_CELESTIAL_EXACT = ("天宫",)
_UNDERWORLD_KEYWORDS = (
    "地府", "冥界", "幽冥", "阴司", "阴曹", "黄泉",
    "奈何桥", "阎罗殿", "森罗殿", "枉死城",
)
_UNDERWATER_KEYWORDS = (
    "龙宫", "水晶宫", "海底", "水府", "水下",
    "龙王殿",
)

# ── Xianxia realm keywords → separate world layers ──
# These are major world planes (界/域), not buildings. Each gets its own layer.
# Matched against location NAME (not type).
# IMPORTANT: longer keywords MUST come first in iteration (or use longest-match
# in _detect_layer) to prevent "修仙界" matching "仙界".
_REALM_LAYER_KEYWORDS: dict[str, tuple[str, str]] = {
    # keyword → (layer_id, display_name)
    # Cultivation / Xianxia realms
    "灵界": ("lingworld", "灵界"),
    "真仙界": ("xianworld", "真仙界"),
    "仙界": ("xianworld", "仙界"),
    "真魔界": ("moworld", "真魔界"),
    "古魔界": ("moworld", "魔界"),
    "魔界": ("moworld", "魔界"),
    "妖界": ("yaoworld", "妖界"),
    "圣界": ("shengworld", "圣界"),
    "人界": ("overworld", "人界"),          # 人界 = mortal world, stays on overworld
    "冥河之地": ("underworld", "冥界/地府"),
    "蛮荒世界": ("manhuang", "蛮荒世界"),
    # Sci-fi: solar system / star system layers
    "太阳系": ("solarsystem", "太阳系"),
    "银河系": ("galaxy", "银河系"),
    "银河": ("galaxy", "银河系"),
    "三体世界": ("trisolaris", "三体世界"),
    "三体星系": ("trisolaris", "三体星系"),
    "三体行星": ("trisolaris", "三体世界"),
    "三体游戏世界": ("trisolaris-game", "三体游戏"),
    "三体游戏": ("trisolaris-game", "三体游戏"),
}

# Sci-fi: locations containing these keywords are assigned to cosmic layers
# unless they are already matched by _REALM_LAYER_KEYWORDS above.
# Used in _detect_layer as a fallback after realm keyword matching.
_SCIFI_LAYER_RULES: list[tuple[list[str], str]] = [
    # keywords → layer_id
    # Locations with these in their name go to the solar system layer
    (["太阳", "地球轨道", "月球", "火星", "木星"], "solarsystem"),
    # Locations with these go to the galaxy layer
    (["星系", "星区", "星省", "星团", "恒星", "光年", "半人马"], "galaxy"),
]
# Names that contain realm keywords but should NOT be assigned to a realm layer.
# E.g., "修仙界" means "cultivation world" (= mortal overworld), not "仙界".
_REALM_LAYER_EXCLUDE = (
    "修仙界",  # "the cultivation world" — refers to mortal realm, not 仙界
)

# ── Instance / pocket dimension detection ──
# Only genuinely separate spatial dimensions — NOT ordinary buildings.
# "洞府" (cave dwelling) is just a building; "洞天" (grotto-heaven) is a
# pocket dimension. "秘境" (secret realm) is a pocket dimension; "府邸" is not.
_INSTANCE_NAME_KEYWORDS = (
    "秘境", "洞天", "福地", "芥子空间", "须弥空间",
    "幻境", "结界", "禁地", "试炼", "遗迹",
)
# Type-based instance detection — location types that indicate separate spaces
_INSTANCE_TYPE_KEYWORDS = (
    "洞天", "秘境", "结界", "幻境",
    "异空间", "封印空间", "法术空间", "特殊空间", "小世界",
)

# Direction inference from location names
_DIRECTION_MAP: dict[str, str] = {
    "东": "east",
    "西": "west",
    "南": "south",
    "北": "north",
}

# Context window half-size for raw text excerpt
_EXCERPT_HALF = 100

# ── Genre detection keywords ─────────────────────────────────────

_GENRE_KEYWORDS: dict[str, list[str]] = {
    "fantasy": [
        # Cultivation-specific terms (avoid single-char keywords that cause false positives)
        "修炼", "修仙", "灵气", "法宝", "丹药", "阵法", "飞升", "渡劫",
        "结丹", "元婴", "灵根", "功法", "法术", "御剑", "遁光", "神通",
        "灵石", "仙门", "仙宗", "仙界", "魔界", "妖界", "魔族", "妖族",
        "妖兽", "妖核", "魔力", "灵力", "仙人", "洞府",
        "天宫", "天庭", "龙宫", "地府",
    ],
    "wuxia": [
        "江湖", "门派", "武功", "内力", "武林", "侠", "剑法", "掌法",
        "轻功", "暗器", "镖局", "帮", "盟", "掌门", "弟子", "比武",
        "好汉", "头领", "落草", "绿林", "拳脚", "英雄好汉",
        "强盗", "响马", "草寇", "山贼",
    ],
    "historical": [
        "朝廷", "皇帝", "太监", "丞相", "将军", "知府", "知县",
        "年号", "国号", "殿下", "陛下", "圣旨", "科举",
        "太尉", "节度使", "制使", "提辖", "都头", "教头",
        "官府", "衙门", "差人", "公人", "押司", "殿帅",
        "府尹", "县令", "刺史", "巡抚", "总兵",
    ],
    "urban": [
        "公司", "学校", "大学", "手机", "电脑", "网络", "办公室",
        "警察", "医院", "地铁", "出租车", "餐厅",
    ],
    "realistic": [
        "省", "市", "县", "公社", "大队", "生产队",
        "工人", "农民", "知青", "干部", "书记",
        "粮食", "工资", "收入", "劳动", "生产",
        "高考", "中学", "小学", "文化大革命",
        "火车", "汽车", "拖拉机", "煤矿", "窑洞",
    ],
}

# ── Tier classification keyword maps ──────────────────────────

# Tier order for comparison (smaller number = bigger / higher level)
TIER_ORDER: dict[str, int] = {
    "world": 0, "continent": 1, "kingdom": 2, "region": 3,
    "city": 4, "site": 5, "building": 6,
}
_TIER_NAMES = list(TIER_ORDER.keys())

# Minimum total votes required to keep a micro-location in hierarchy.
# Sub-locations (门外/墙下/粪窖边 etc.) with fewer total votes are pruned
# from parent resolution to reduce noise in the global hierarchy.
_MIN_MICRO_VOTES = 3

# Administrative system (realistic + historical)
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

# Fantasy system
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

# Facility system (universal)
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

# Name suffix → tier (used by _classify_tier Layer 1 and _get_suffix_rank)
# Ordered by suffix length descending to avoid partial matches.
# Comprehensive coverage: administrative, fantasy, natural features, buildings.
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

# Deterministic geographic knowledge: PRC provincial-level divisions.
# Valid for any novel set in modern China. LLM extractions routinely label
# these with vague types ("区域") and mis-tier them (河北→continent), so a
# hard lookup outranks both suffix heuristics and LLM fallbacks.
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

# Municipalities (直辖市): a province can never contain them.
_PRC_MUNICIPALITIES = frozenset({
    "北京", "北京市", "上海", "上海市", "天津", "天津市", "重庆", "重庆市",
})


def _find_continent(
    name: str,
    parents: dict[str, str],
    tiers: dict[str, str],
) -> str | None:
    """Walk parent chain to find the continent ancestor, if any."""
    visited: set[str] = set()
    node = name
    while node and node not in visited:
        if tiers.get(node) == "continent":
            return node
        visited.add(node)
        node = parents.get(node)  # type: ignore[assignment]
    return None


def _get_suffix_rank(name: str) -> int | None:
    """Get geographic scale rank from Chinese location name suffix.

    Uses name morphology (the suffix) to determine the geographic scale.
    Returns a rank from TIER_ORDER (smaller = larger geographic entity),
    or None if no recognizable suffix is found.

    This is more reliable than LLM-classified location_tiers because the
    suffix is factual (from the name itself), not model-inferred.
    """
    if len(name) < 2:
        return None
    for suffix, tier in _NAME_SUFFIX_TIER:
        if name.endswith(suffix):
            # Single-char suffix: require name longer than suffix (proper noun + suffix)
            # Multi-char suffix: allow name == suffix (e.g., "坊市" matches "坊市")
            if len(suffix) >= 2 or len(name) > len(suffix):
                return TIER_ORDER.get(tier, 4)
    return None

def _find_common_parent(
    a: str,
    b: str,
    parent_votes: dict[str, Counter],
    known_locs: set[str],
) -> str | None:
    """Find best common parent for two sibling locations.

    Used when bidirectional conflict resolution detects a sibling pair
    (same suffix rank, close vote counts).  Searches the vote data for
    a third-party parent that both (or either) location has been voted
    under.

    Returns the best common parent name, or None if none found.
    """
    a_cands = {
        p: c for p, c in parent_votes.get(a, Counter()).items()
        if p != b and p != a and p in known_locs
    }
    b_cands = {
        p: c for p, c in parent_votes.get(b, Counter()).items()
        if p != a and p != b and p in known_locs
    }
    # Priority: common candidate parent for both
    common = set(a_cands) & set(b_cands)
    if common:
        return max(common, key=lambda p: a_cands[p] + b_cands[p])
    # Fallback: highest-voted non-sibling parent from either
    merged: Counter = Counter()
    for p, c in a_cands.items():
        merged[p] += c
    for p, c in b_cands.items():
        merged[p] += c
    if merged:
        return merged.most_common(1)[0][0]
    return None


# Realm/fantasy location keywords — locations containing these are
# dream worlds, spiritual realms, etc. that shouldn't adopt real-world
# children via primary setting inference.
_REALM_KEYWORDS = frozenset("幻梦仙灵冥虚魔")


def _is_realm_location(name: str) -> bool:
    """Check if a location name indicates a fantasy/dream realm."""
    return any(kw in name for kw in _REALM_KEYWORDS)


# Minimum score to assign a genre (otherwise "unknown")
_GENRE_MIN_SCORE = 5

# ── LLM prompt template ─────────────────────────────────────────

_PROMPTS_DIR = Path(__file__).parent.parent.parent / "extraction" / "prompts"

# Max entries in location_region_map / location_layer_map sent to LLM
_MAX_MAP_ENTRIES = 50

# LLM output schema for structured output
_LLM_OUTPUT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "operations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "op": {
                        "type": "string",
                        "enum": [
                            "ADD_REGION", "ADD_LAYER", "ADD_PORTAL",
                            "ASSIGN_LOCATION", "UPDATE_REGION",
                            "SET_TIER", "SET_ICON", "SET_PARENT",
                            "NO_CHANGE",
                        ],
                    },
                    "layer_id": {"type": "string"},
                    "name": {"type": "string"},
                    "cardinal_direction": {"type": "string"},
                    "region_type": {"type": "string"},
                    "description": {"type": "string"},
                    "layer_type": {"type": "string"},
                    "source_layer": {"type": "string"},
                    "source_location": {"type": "string"},
                    "target_layer": {"type": "string"},
                    "target_location": {"type": "string"},
                    "is_bidirectional": {"type": "boolean"},
                    "location_name": {"type": "string"},
                    "region_name": {"type": "string"},
                    "tier": {"type": "string"},
                    "icon": {"type": "string"},
                    "parent": {"type": "string"},
                },
                "required": ["op"],
            },
        },
        "reasoning": {"type": "string"},
    },
    "required": ["operations", "reasoning"],
}

# Valid LayerType values for ADD_LAYER
_VALID_LAYER_TYPES = {t.value for t in LayerType}


def _load_update_prompt_template() -> str:
    from src.extraction.prompt_registry import get_prompt
    return get_prompt("world_structure_update")



__all__ = [n for n in globals() if not n.startswith("__")]
