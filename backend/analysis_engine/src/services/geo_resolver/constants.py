"""Geo 匹配常量与过滤正则（自 geo_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import re


# ── Constants ────────────────────────────────────────────

# Common Chinese geographic suffixes to strip for fuzzy matching
_GEO_SUFFIXES = re.compile(
    r"(城|府|州|县|镇|村|寨|山|河|湖|泊|谷|寺|庙|宫|殿|关|岭|峰|洞|岛|港|塘|坊|营|堡|隘|驿)$"
)

# Feature codes that represent administrative/populated places (preferred in disambiguation)
_ADMIN_CODES = frozenset({
    "PPLC",   # capital
    "PPLA",   # seat of first-order admin
    "PPLA2",  # seat of second-order admin
    "PPLA3",
    "PPLA4",
    "PPL",    # populated place
    "ADM1",   # first-order admin
    "ADM2",
    "ADM3",
    "ADM4",
})

# Stricter subset for geo_type DETECTION — excludes PPL (generic villages with pop=0
# that share names with common Chinese words) and ADM4/PPLA4 (sub-district level, too
# granular — e.g. 大观园 is an ADM4 in Beijing, 玉皇庙 is an ADM4 in Shaanxi)
_NOTABLE_FEATURE_CODES = frozenset({
    "PPLC",   # capital
    "PPLA",   # seat of first-order admin (province capital)
    "PPLA2",  # seat of second-order admin (prefecture capital)
    "PPLA3",  # seat of third-order admin (county seat)
    "ADM1",   # first-order admin (province/state)
    "ADM2",   # second-order admin (prefecture)
    "ADM3",   # third-order admin (county)
})

# Genre hints that are definitively fantasy → skip geo resolution entirely
_FANTASY_GENRES = frozenset({"fantasy", "xianxia"})


# Patterns indicating a name is NOT a real geographic place (for detection filtering)
_NON_GEO_PATTERNS = re.compile(
    r"(号$|车厢|车站|码头|包厢|酒吧|饭店|旅店|旅馆|俱乐部|协会|学会|法庭|银行|"
    r"商行|商店|办公|仓库|警[署卫]|领事馆|教堂$|大厅|售票|围墙|祭坛|行政|"
    r"火车$|列车|客轮|雪橇|甲板|大街|街$|院$|栅栏|灌木|丛林|树丛|"
    r"林间|密林|空[地场]|道上|河滨$|河边$|郊外$|花园$|舞台$|餐厅|烟馆|理发|"
    # Interior / positional — common in mansion/estate novels
    r"房$|房中$|房内$|房里$|门口$|门前$|门外$|"
    r"前边|后面|外边|里边|隔壁|对门|旁边|前头|外头|里头|上面|下面|"
    # Generic/directional — matches GeoNames places in wrong locations
    r"^北方$|^南方$|^东方$|^西方$|^北岸$|^南岸$|^东岸$|^西岸$|^海滨$|"
    r"^中军帐$|^大寨$|^水寨$|^旱寨$|^蜀营$|^魏寨$|^吴营$|"
    # Vessels / vehicles / ship interior — not geographic
    r"号船|号舰|客厅$|图书室$|舱房$|甲板$|^平台$|"
    r"^小艇$|^潜水船$|^潜水艇$|^牢狱$|楼梯$|铁梯$|^餐厅$|^走廊$|"
    r"珊瑚墓地|珊瑚王国|海底地道|阿拉伯海底地道|"
    # Abstract / meta-geographic — matches GeoNames but wrong semantics
    r"^海洋$|^地球$|^世界$|^冰山$|^大陆$|^黑水$|^海底$|^暖流$|^黑潮$|"
    # Generic structures — CN GeoNames is very noisy; nearly any 2-3 char word
    # matches some village. These are common non-geographic references in novels.
    r"^井下$|^井口$|^井底$|^沟底$|^水库$|^水井$|^池塘$|^鱼池$|"
    r"^操场$|^体育场$|^阳台$|^院子$|院子里$|^食堂$|小食堂$|^宿舍$|"
    r"^图书馆$|^大礼堂$|^机场$|^矿区$|^砖场$|砖瓦厂$|"
    r"^公路$|公路边$|^铁路$|^公社$|^街道$|^小镇$|^二楼$|"
    r"^窑洞$|石窑洞$|^土窑$|^破庙$|^戏台$|^杂货铺$|^铁匠铺$|"
    r"^花坛$|^草滩$|^碾盘$|^坟地$|^烟地$|^土场$|"
    r"^山梁$|^山洼$|^山湾$|山背后$|^对面山$|^小山沟$|"
    r"^报社$|^学校$|学校院子$|^中学$|^省城$|家属区$|"
    r"^土台子$|^老坑$|^城门洞$|^彩门$|^风门$|"
    # Generic natural features — Chinese terms that match Japanese/US GeoNames
    # entries via kanji/transliteration (e.g., 高山→Takayama, 河流→JP river town)
    r"^高山$|^河流$|^对岸$|^左岸$|^右岸$|^海岸$|^海角$|^海面$|"
    r"^悬崖$|^峭壁$|^沙丘$|^岩石$|^山石$|^石穴$|^石窟$|^岩洞$|"
    r"^火山$|^火山口$|^火山锥$|^高地$|^高原$|^平原$|^陆地$|^通道$|"
    r"^森林$|^竹林$|^松林$|^矮树林$|^瀑布$|^小湖$|^小岛$|^池子$|"
    r"^港湾$|^河湾$|^河岸$|^满潮线$|^水平线$|"
    # Man-made structures / farming / mining — fictional island locations
    r"^棚屋$|^畜栏$|^兽棚$|^鸽棚$|^猪圈$|^牲口棚$|^菜园$|^家禽场$|"
    r"^风磨$|^磨坊$|^煤矿$|^铁矿$|^煤层$|^硫磺泉$|^造船所$|^麦田$|"
    r"^营地$|^营棚$|^广场$|^吊篮$|^气球$|^大车$|^平底船$|"
    # Geological / terrain descriptors — compound terms
    r"^花岗石|^玄武岩|^熔岩|^乳香树|灌木地带$|"
    r"啄木鸟林$|有加利树林$|松柏科森林$|"
    # Additional terrain / water generics
    r"^分水岭$|^峡谷$|^山谷$|^山坡$|^山脚$|^山腰$|^礁石$|^暗礁$|"
    r"^栅栏$|^厩房$|^前仓$|^潜水艇$|^南军$|^北军$)"
)


