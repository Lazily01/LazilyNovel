"""人工校准的地理补充坐标数据（自 geo_resolver 拆分）。"""
from __future__ import annotations


# ── Supplementary geo data ──────────────────────────────
# Supplementary geo data — entries NOT covered by zh_geonames.tsv or cities5000.
# zh_geonames.tsv covers ~25K city-level Chinese names; these fill the gaps.
# Categories: continents, oceans, countries, rivers, states (ADM1), landmarks,
# ambiguous overrides, Taiwan transliterations, historical/literary names.
_SUPPLEMENT_GEO: dict[str, tuple[float, float]] = {
    # ── Continents (not in GeoNames city data) ──
    "亚洲": (34.05, 100.62), "欧洲": (48.69, 9.14), "非洲": (1.65, 17.70),
    "北美洲": (48.17, -101.85), "南美洲": (-8.78, -55.49),
    "大洋洲": (-22.74, 140.02), "美洲": (19.43, -99.13),
    "南极洲": (-82.86, 135.0),
    # ── Oceans / seas / water bodies (not in GeoNames city data) ──
    "太平洋": (0.0, -160.0), "大西洋": (14.60, -28.27),
    "印度洋": (-20.0, 80.0), "北冰洋": (84.0, 0.0),
    "地中海": (35.0, 18.0), "红海": (20.0, 38.5),
    "波斯湾": (26.0, 52.0), "南海": (12.0, 113.0),
    "东海": (29.0, 126.0), "黄海": (35.0, 123.0),
    "渤海": (38.5, 119.5), "加勒比海": (15.0, -75.0),
    "黑海": (43.0, 35.0), "里海": (41.0, 51.0),
    "阿拉伯海": (14.0, 65.0), "墨西哥湾": (25.0, -90.0),
    "南太平洋": (-20.0, -140.0),
    # ── Countries (not in cities5000, only city-level entries there) ──
    "中国": (35.86, 104.20), "日本": (36.20, 138.25),
    "韩国": (36.50, 127.77), "朝鲜": (40.34, 127.51),
    "印度": (20.59, 78.96), "泰国": (15.87, 100.99),
    "越南": (14.06, 108.28), "缅甸": (19.76, 96.08),
    "马来西亚": (4.21, 101.98), "印度尼西亚": (-0.79, 113.92),
    "菲律宾": (12.88, 121.77),
    "英国": (55.38, -3.44), "法国": (46.23, 2.21),
    "德国": (51.17, 10.45), "意大利": (41.87, 12.57),
    "西班牙": (40.46, -3.75), "葡萄牙": (39.40, -8.22),
    "荷兰": (52.13, 5.29), "比利时": (50.50, 4.47),
    "瑞士": (46.82, 8.23), "奥地利": (47.52, 14.55),
    "瑞典": (60.13, 18.64), "挪威": (60.47, 8.47),
    "丹麦": (56.26, 9.50), "芬兰": (61.92, 25.75),
    "波兰": (51.92, 19.15), "希腊": (39.07, 21.82),
    "土耳其": (38.96, 35.24), "俄罗斯": (61.52, 105.32),
    "苏联": (61.52, 105.32),  # historical
    "美国": (37.09, -95.71), "加拿大": (56.13, -106.35),
    "墨西哥": (23.63, -102.55), "巴西": (-14.24, -51.93),
    "阿根廷": (-38.42, -63.62), "澳大利亚": (-25.27, 133.78),
    "新西兰": (-40.90, 174.89), "南非": (-30.56, 22.94),
    "埃及": (26.82, 30.80), "摩洛哥": (31.79, -7.09),
    "伊朗": (32.43, 53.69), "伊拉克": (33.22, 43.68),
    "沙特阿拉伯": (23.89, 45.08), "以色列": (31.05, 34.85),
    "巴勒斯坦": (31.95, 35.23), "叙利亚": (34.80, 38.99),
    "阿富汗": (33.94, 67.71), "巴基斯坦": (30.38, 69.35),
    "斯里兰卡": (7.87, 80.77), "尼泊尔": (28.39, 84.12),
    "蒙古": (46.86, 103.85), "孟加拉": (23.68, 90.36),
    "冰岛": (64.96, -19.02),
    "澳洲": (-25.27, 133.78),  # colloquial for 澳大利亚
    "新几内亚": (-6.0, 147.0),
    "寮国": (19.86, 102.50),  # Taiwan for 老挝
    "老挝": (19.86, 102.50),
    # ── Rivers (not in GeoNames city data) ──
    "恒河": (25.0, 83.0), "尼罗河": (26.0, 32.0),
    "密西西比河": (32.0, -91.0), "亚马逊河": (-3.4, -58.5),
    "多瑙河": (45.0, 29.0), "莱茵河": (50.0, 7.5),
    "伏尔加河": (55.0, 49.0),
    # ── Straits / canals (not in GeoNames city data) ──
    "暹罗湾": (9.0, 101.0), "孟加拉湾": (14.0, 88.0),
    "曼德海峡": (12.58, 43.33), "苏伊士运河": (30.46, 32.34),
    "巴拿马运河": (9.08, -79.68), "马六甲海峡": (2.5, 101.5),
    "英吉利海峡": (50.2, -1.0), "爱尔兰海峡": (53.5, -5.0),
    # ── Historical / literary names (not in GeoNames or wrong match) ──
    "锡兰": (7.87, 80.77),  # Sri Lanka old name
    "暹罗": (15.87, 100.99),  # Thailand old name
    "波斯": (32.43, 53.69),  # Iran old name
    "交趾支那": (10.82, 106.63),  # Cochinchina
    "安南": (16.46, 107.59),  # Annam
    "苏门答腊": (0.59, 101.34), "爪哇": (-7.61, 110.20),
    "婆罗洲": (0.96, 114.55), "好望角": (-34.36, 18.47),
    "果阿": (15.30, 74.12), "迦太基": (36.85, 10.33),
    # ── Cities not in zh_geonames.tsv (no zh alternate in GeoNames) ──
    "横滨": (35.44, 139.64), "布林迪西": (40.63, 17.94),
    "卡迪夫": (51.48, -3.18), "长崎": (32.75, 129.88),
    "马德拉斯": (13.08, 80.27), "贝拿勒斯": (25.32, 83.01),
    "阿拉哈巴德": (25.43, 81.85), "昌德纳戈尔": (22.87, 88.38),
    "大阪": (34.69, 135.50), "名古屋": (35.18, 136.91),
    "广岛": (34.40, 132.46), "菲尼克斯": (33.45, -112.07),
    "火奴鲁鲁": (21.31, -157.86),
    # ── Ambiguous city overrides (zh_alias picks wrong city by population) ──
    "华盛顿": (38.91, -77.04),  # override: zh_alias→UK Washington (pop 53K)
    "汉城": (37.57, 126.98),  # override: zh_alias→湖北汉城 (not Seoul)
    "伯明翰": (33.52, -86.80),  # override: Birmingham AL (not England)
    "剑桥": (42.37, -71.11),  # override: Cambridge MA (not UK)
    "西贡": (10.82, 106.63),  # override: Saigon/HCMC (not HK 西贡)
    "圣路易斯": (38.63, -90.20),  # override: St. Louis MO (not Brazil)
    "圣迭戈": (32.72, -117.16), "圣地亚哥": (32.72, -117.16),  # override: San Diego (not Chile)
    "里奇蒙": (37.54, -77.44),  # override: Richmond VA (not CA)
    "路易斯维尔": (38.25, -85.76),  # override: Louisville KY (not CO)
    # ── US states (ADM1 — not in cities5000, which only has city-level) ──
    "阿拉巴马": (32.32, -86.90), "阿拉巴马州": (32.32, -86.90),
    "佐治亚": (32.17, -82.90), "佐治亚州": (32.17, -82.90),
    "密西西比": (32.35, -89.40), "密西西比州": (32.35, -89.40),
    "田纳西": (35.52, -86.58), "田纳西州": (35.52, -86.58),
    "弗吉尼亚": (37.43, -78.66), "弗吉尼亚州": (37.43, -78.66),
    "加利福尼亚": (36.78, -119.42), "加利福尼亚州": (36.78, -119.42),
    "得克萨斯": (31.97, -99.90), "得克萨斯州": (31.97, -99.90),
    "佛罗里达": (27.66, -81.52), "佛罗里达州": (27.66, -81.52),
    "马萨诸塞": (42.41, -71.38), "马萨诸塞州": (42.41, -71.38),
    "伊利诺伊": (40.63, -89.40), "伊利诺伊州": (40.63, -89.40),
    "宾夕法尼亚": (41.20, -77.19), "宾夕法尼亚州": (41.20, -77.19),
    "俄亥俄": (40.42, -82.91), "俄亥俄州": (40.42, -82.91),
    "纽约州": (42.17, -74.95),
    "路易斯安那": (30.98, -91.96), "路易斯安那州": (30.98, -91.96),
    "北卡罗来纳": (35.76, -79.02), "北卡罗来纳州": (35.76, -79.02),
    "南卡罗来纳": (33.84, -81.16), "南卡罗来纳州": (33.84, -81.16),
    "科罗拉多": (39.55, -105.78), "科罗拉多州": (39.55, -105.78),
    "华盛顿州": (47.75, -120.74),
    "印第安纳": (40.27, -86.13), "印第安纳州": (40.27, -86.13),
    "密苏里": (37.96, -91.83), "密苏里州": (37.96, -91.83),
    "马里兰": (39.05, -76.64), "马里兰州": (39.05, -76.64),
    "康涅狄格": (41.60, -72.76), "康涅狄格州": (41.60, -72.76),
    "阿拉斯加": (64.20, -152.49), "阿拉斯加州": (64.20, -152.49),
    # ── US state abbreviations (colloquial Chinese) ──
    "加州": (36.78, -119.42), "德州": (31.97, -99.90),
    "麻省": (42.41, -71.38), "华府": (38.91, -77.04),
    # ── Fictional locations ──
    "绿弓镇": (32.32, -86.90),  # Greenbow (Forrest Gump), placed in Alabama
    # ── Taiwan-style transliterations (台湾译法, not in GeoNames) ──
    "亚拉巴马": (32.32, -86.90), "亚拉巴马州": (32.32, -86.90),
    "乔治亚": (32.17, -82.90), "乔治亚州": (32.17, -82.90),
    "印第安那": (40.27, -86.13), "印第安那州": (40.27, -86.13),
    "北卡罗莱纳": (35.76, -79.02), "北卡罗莱纳州": (35.76, -79.02),
    "南卡罗莱纳": (33.84, -81.16), "南卡罗莱纳州": (33.84, -81.16),
    "印第安那波里": (39.77, -86.16),  # Indianapolis (Taiwan)
    "木比耳": (30.69, -88.04),  # Mobile (Taiwan)
    "纳许维尔": (36.16, -86.78),  # Nashville (Taiwan)
    "沙凡纳": (32.08, -81.10),  # Savannah (Taiwan)
    "纽奥尔良": (29.95, -90.07),  # New Orleans (Taiwan)
    "曼菲斯": (35.15, -90.05),  # Memphis (Taiwan)
    "查尔斯屯": (32.78, -79.93),  # Charleston (Taiwan)
    "蒙乔乌利": (32.37, -86.30),  # Montgomery (Taiwan)
    "蒙夕": (32.37, -86.30),  # Montgomery (abbreviated)
    "休士顿": (29.76, -95.37),  # Houston (Taiwan)
    "德州休士顿": (29.76, -95.37),  # "Texas Houston" compound
    "萨瓦纳": (32.08, -81.10), "萨瓦那": (32.08, -81.10),  # Savannah variants
    # ── Vietnamese cities (common in war novels) ──
    "归仁": (13.77, 109.22),  # Quy Nhon
    "波来古": (13.97, 108.00),  # Pleiku
    # ── Landmarks / institutions (not in GeoNames city data) ──
    "维多利亚港": (22.29, 114.17),  # Victoria Harbour, HK
    "白宫": (38.90, -77.04), "国会山庄": (38.89, -77.01),
    "国会山": (38.89, -77.01), "华特·里德医院": (38.98, -77.10),
    "哈佛大学": (42.37, -71.12), "乔治亚大学": (33.95, -83.37),
    "迪斯尼乐园": (33.81, -117.92), "迪士尼乐园": (33.81, -117.92),
    # ── US military bases ──
    "狄克斯堡": (40.02, -74.58),  # Fort Dix
    "班宁堡": (32.35, -84.95), "乔治亚州班宁堡": (32.35, -84.95),
    "北极": (71.0, -156.0),  # Arctic (use Barrow)
    # ── City disambiguation overrides (zh_geonames.tsv picks wrong entry) ──
    "纽约": (40.71, -74.01),       # New York City (NOT Nebraska!)
    "北极海": (84.0, 0.0),          # Arctic Ocean (alt name for 北冰洋)
    # ── Maritime / oceanic (海底两万里, 神秘岛, adventure novels) ──
    "南冰洋": (-65.0, 0.0),          # Southern Ocean
    "南极海": (-65.0, 0.0),          # Southern Ocean (alt name)
    "中国海": (18.0, 114.0),         # China Sea (generic)
    "南中国海": (12.0, 113.0),       # South China Sea
    "北太平洋": (30.0, -160.0),      # North Pacific
    "南太平洋": (-20.0, -140.0),     # South Pacific (already exists but ensure)
    "北大西洋": (40.0, -30.0),       # North Atlantic
    "合恩角": (-55.98, -67.27),      # Cape Horn
    "好望角": (-34.36, 18.47),       # Cape of Good Hope
    "锡兰岛": (7.87, 80.77),        # Ceylon (Sri Lanka)
    "苏门答腊岛": (0.59, 101.34),    # Sumatra Island
    "爪哇岛": (-7.61, 110.20),       # Java Island
    "婆罗洲岛": (0.96, 114.55),      # Borneo Island
    "马达加斯加": (-18.77, 46.87),   # Madagascar
    "马达加斯加岛": (-18.77, 46.87), # Madagascar Island
    "克里特岛": (35.24, 24.90),      # Crete
    "直布罗陀": (36.14, -5.35),      # Gibraltar
    "直布罗陀海峡": (35.97, -5.50),  # Strait of Gibraltar
    "托雷斯海峡": (-10.0, 142.0),    # Torres Strait
    "白令海峡": (65.77, -169.0),     # Bering Strait
    "莫桑比克海峡": (-17.0, 42.0),   # Mozambique Channel
    "德雷克海峡": (-59.0, -62.0),    # Drake Passage
    "几内亚湾": (3.0, 3.0),          # Gulf of Guinea
    "哈得逊湾": (60.0, -85.0),       # Hudson Bay
    "阿拉伯半岛": (23.0, 45.0),      # Arabian Peninsula
    "安的列斯群岛": (17.0, -62.0),    # Antilles Islands (Caribbean)
    "克利亚峡": (52.0, -5.0),        # Unclear — Irish Sea area (Clew Bay?)
    "新赫布里底群岛": (-17.7, 168.3),# New Hebrides (now Vanuatu)
    "帕摩图群岛": (-17.5, -145.5),   # Tuamotu Archipelago
    "马贵斯群岛": (-9.0, -139.5),    # Marquesas Islands
    "克利斯波岛": (18.7, -111.2),    # Clarion Island (Crespo in novel)
    "格波罗尔岛": (-2.0, 134.0),     # Fictional — placed in Papua area
    "夏威夷群岛": (20.5, -157.0),    # Hawaiian Islands
    "瓦尼科罗岛": (-11.7, 166.9),    # Vanikoro Island
    "桑尼科夫岛": (73.0, 145.0),     # Sannikov Land (legendary Arctic island)
    "巴布亚": (-6.0, 147.0),         # Papua New Guinea
    "内布拉斯加": (41.5, -100.0),    # Nebraska
    "内布拉斯加州": (41.5, -100.0),  # Nebraska state
    "哈利法克斯": (44.65, -63.57),   # Halifax, Nova Scotia
    "利物浦": (53.41, -2.98),        # Liverpool
    "普鲁士": (52.52, 13.41),        # Prussia (Berlin area)
    "北美": (48.17, -101.85),        # North America
    "赤道": (0.0, 30.0),             # Equator (generic)
    "赤道线": (0.0, 30.0),           # Equator line
    "南极": (-82.86, 135.0),         # South Pole
    "南极洲": (-82.86, 135.0),       # Antarctica
    # ── Additional maritime / adventure novel supplements ──
    "麦哲伦海峡": (-52.5, -70.0),     # Strait of Magellan
    "日本海": (40.0, 135.0),          # Sea of Japan
    "托列斯海峡": (-10.0, 142.0),     # Torres Strait (alt transliteration)
    "珊瑚海": (-18.0, 155.0),        # Coral Sea
    "爱琴海": (38.5, 25.0),          # Aegean Sea
    "亚得里亚海": (42.5, 16.0),       # Adriatic Sea
    "巴芬湾": (73.0, -68.0),         # Baffin Bay
    "南极圈": (-66.5, 0.0),          # Antarctic Circle
    "北回归线": (23.5, 0.0),          # Tropic of Cancer
    "南回归线": (-23.5, 0.0),         # Tropic of Capricorn
    "维哥湾": (42.24, -8.72),        # Vigo Bay (Spain)
    "万尼科罗群岛": (-11.6, 166.9),   # Vanikoro Islands
    "罗夫丹群岛": (68.25, 14.5),      # Lofoten Islands (Norway)
    "青角群岛": (16.0, -24.0),        # Cape Verde Islands
    "阿梭尔群岛": (38.72, -27.22),    # Azores Islands
    "维蒂群岛": (-18.0, 178.0),       # Viti Levu (Fiji)
    "马露因群岛": (-51.75, -59.0),    # Falkland Islands (Malvinas)
    "纽芬兰岛": (48.5, -56.0),       # Newfoundland
    "纽芬兰": (48.5, -56.0),         # Newfoundland (short)
    "塞得港": (31.25, 32.29),        # Port Said (Egypt)
    "亚丁港": (12.78, 45.04),        # Aden (Yemen)
    "摩卡港": (13.32, 43.25),        # Mocha (Yemen)
    "墨尔本港": (-37.81, 144.96),     # Port Melbourne
    "斯勃齐堡": (78.0, 16.0),        # Spitsbergen
    "斯匹次卑尔根": (78.0, 16.0),     # Spitsbergen (alt)
    "新荷兰岛": (-25.0, 134.0),       # New Holland (old name for Australia)
    "马达邦角": (36.39, 22.48),       # Cape Matapan (Greece)
    "马纳尔岛": (9.03, 79.45),        # Mannar Island (Sri Lanka)
    "巴塔戈尼亚": (-41.0, -68.0),     # Patagonia
    "科罗曼德尔": (10.5, 79.8),       # Coromandel Coast (India, not Brazil)
    "台维斯海峡": (66.5, -58.0),      # Davis Strait
    "哈提拉斯角": (35.22, -75.53),    # Cape Hatteras
    "圣劳伦斯河": (47.0, -70.0),      # St. Lawrence River
    "密苏里河": (39.0, -94.5),        # Missouri River (at Kansas City)
    "魁北克": (46.81, -71.21),        # Quebec City
    "长岛": (40.79, -73.13),          # Long Island, NY
    "新泽西": (40.06, -74.41),        # New Jersey
    "新泽西州": (40.06, -74.41),      # New Jersey state
    "新泽西州海岸": (40.06, -74.41),   # New Jersey coast
    "多尔湾": (27.0, 34.0),           # Bay of Tor (Red Sea, Egypt)
    "巴哈麻水道": (25.0, -77.0),      # Bahamas Channel
    "捷萨别克湾": (37.5, -76.0),      # Chesapeake Bay
    "童女峡": (37.4, -75.8),          # (near Chesapeake, mapped contextually)
    "山德兰港": (54.91, -1.38),       # Sunderland (UK port)
    # ── Major world cities (missing from GeoNames zh_geonames resolution) ──
    "上海": (31.23, 121.47),          # Shanghai
    "伦敦": (51.51, -0.13),           # London
    "巴黎": (48.86, 2.35),            # Paris
    "威尼斯": (45.44, 12.34),         # Venice
    "格拉斯哥": (55.86, -4.25),       # Glasgow
    "旧金山": (37.78, -122.42),       # San Francisco
    "亚历山大港": (31.20, 29.92),      # Alexandria
    "苏伊士": (29.97, 32.55),         # Suez
    "庞贝城": (40.75, 14.49),         # Pompeii
    "俄国": (55.75, 37.62),           # Russia (old name, Moscow center)
    # ── European features ──
    "不列颠群岛": (54.0, -2.0),        # British Isles
    "翡翠岛": (53.4, -8.0),           # Ireland (Emerald Isle)
    "爱尔兰": (53.4, -8.0),           # Ireland
    "西班牙半岛": (40.0, -4.0),        # Iberian Peninsula
    "葡萄牙海岸": (39.0, -9.1),        # Portuguese coast
    "爱尔兰海岸": (53.0, -8.0),        # Irish coast
    "普罗文沙海岸": (43.3, 5.4),       # Provence coast
    "欧洲海岸": (43.0, 5.0),           # European coast (generic)
    "圣文孙特角": (37.0, -9.0),        # Cape St. Vincent
    "费罗哀群岛": (62.0, -7.0),        # Faroe Islands
    "哈夫尔港": (49.49, 0.11),         # Le Havre
    "圣马罗港": (48.65, -2.0),         # Saint-Malo
    "阿尔": (43.68, 4.63),            # Arles (Provence)
    "几沿尼群岛": (49.5, -2.5),        # Channel Islands (Guernsey area)
    # ── Mediterranean seas & islands ──
    "亚德里亚海": (42.5, 16.0),        # Adriatic Sea
    "亚德里亚海口": (40.0, 19.0),      # Adriatic entrance (Strait of Otranto)
    "爱奥尼亚海": (38.0, 19.0),        # Ionian Sea
    "西西里岛": (37.5, 14.0),          # Sicily
    "墨西哥海峡": (38.2, 15.6),        # Strait of Messina (old transliteration)
    "利比亚海峡": (37.0, 11.5),        # Strait of Sicily
    "利比亚海岸": (32.5, 15.0),        # Libyan coast
    "利亚沿海": (32.5, 15.0),          # Libyan coast (alt)
    "叙利亚海岸": (35.0, 35.8),        # Syrian coast
    "突尼斯": (33.9, 9.5),             # Tunisia
    "突尼斯海岸": (37.0, 10.0),        # Tunisian coast
    "北非": (30.0, 10.0),              # North Africa
    "阿尔及利亚": (28.0, 3.0),         # Algeria
    "希腊群岛": (37.5, 25.0),          # Greek Archipelago
    "斯波拉群岛": (39.0, 24.0),        # Sporades
    "罗得岛": (36.4, 28.2),            # Rhodes
    "嘉巴托斯岛": (35.6, 27.2),        # Karpathos
    "桑多休岛": (36.4, 25.4),          # Santorini
    "列卡岛": (38.7, 20.7),            # Lefkada
    "佐治岛": (37.6, 24.0),            # Greek island
    "铁那女神岛": (37.5, 25.2),        # Tinos
    "阿夫罗沙小岛": (35.9, 23.3),      # Cerigo area
    "雪利哥海面": (36.2, 23.0),        # Cerigo/Kythera sea
    "夫利那角": (41.0, 9.3),           # Cap Farina (Tunisia/Corsica area)
    # ── Red Sea & Arabia ──
    "亚丁湾": (12.0, 47.0),            # Gulf of Aden
    "亚喀巴湾": (28.5, 34.5),          # Gulf of Aqaba
    "苏伊士湾": (28.5, 33.5),          # Gulf of Suez
    "尤巴尔海峡": (12.6, 43.3),        # Bab el-Mandeb
    "铁哈马海岸": (15.0, 42.5),        # Tihama coast
    "丕林岛": (12.65, 43.43),          # Perim Island
    "北路斯海湾": (28.5, 34.0),        # Gulf area near Red Sea
    "北路斯城": (31.40, 30.42),        # Rosetta, Egypt
    "萨依斯城": (30.97, 30.77),        # Sais, ancient Egypt
    "苏阿京": (19.10, 37.33),          # Suakin, Sudan
    "光享达": (19.60, 37.20),          # Gondokoro/Red Sea port area
    "阿拉伯海底地道": (28.0, 33.5),    # Suez isthmus tunnel (fictional)
    "何烈山": (28.54, 33.97),          # Mount Horeb (=Sinai)
    "西奈山": (28.54, 33.97),          # Mount Sinai
    "哈达拉毛": (15.5, 48.0),          # Hadramaut, Yemen
    "马拉": (28.4, 33.8),              # Marah (biblical, near Sinai)
    "奇达": (21.49, 39.19),            # Jeddah
    "埃及海岸": (31.0, 30.0),          # Egyptian coast
    # ── Indian Ocean ──
    "印度半岛": (20.0, 78.0),          # Indian Peninsula
    "印度海": (15.0, 72.0),            # Indian Sea
    "阿曼海": (24.0, 60.0),            # Sea of Oman
    "阿曼": (21.5, 56.0),              # Oman
    "中东": (30.0, 45.0),              # Middle East
    "马尔代夫群岛": (3.2, 73.2),        # Maldives
    "拉克代夫群岛": (11.0, 72.5),      # Laccadive Islands
    "马斯卡林群岛": (-20.5, 57.5),     # Mascarene Islands
    "波旁岛": (-21.1, 55.5),           # Réunion (Île Bourbon)
    "吉檀岛": (7.0, 80.0),            # Near Sri Lanka
    "奶海": (10.0, 75.0),              # "Sea of Milk" (Indian Ocean area)
    "佐治玉呷": (11.75, 79.77),        # Cape Comorin area (Pondicherry)
    "马纳尔小岛": (9.03, 79.45),       # Mannar area
    "马纳尔湾": (8.9, 79.5),           # Gulf of Mannar
    "马纳尔礁石岩脉": (9.1, 79.4),     # Adam's Bridge reef
    # ── Southeast Asia / Oceania ──
    "东印度群岛": (-2.0, 118.0),        # East Indies
    "摩鹿加群岛": (-2.0, 127.0),        # Moluccas
    "巴布亚岛": (-5.0, 141.0),          # Papua
    "日本本土": (36.0, 138.0),          # Japan mainland
    "三罗格罗": (6.0, 121.0),           # Sulu (Philippines)
    "卡彭塔里亚海湾": (-14.0, 139.0),  # Gulf of Carpentaria
    "澳大利亚海岸": (-25.0, 150.0),    # Australian coast
    "甘伯兰海道": (-10.0, 142.0),      # Cumberland Passage (Torres Strait)
    "盎波尼岛": (-3.7, 128.2),         # Ambon Island
    "奥卢岛": (-17.7, 168.3),           # Vanuatu area
    "西林加巴当": (-13.6, 122.0),       # Seringapatam Reef
    "崩角": (18.5, 120.6),             # Cape Bojeador (Philippines)
    "白呷": (8.08, 77.55),             # Cape Comorin / Kanyakumari
    "尖呷": (1.26, 103.85),            # Singapore area cape
    # ── Pacific Ocean ──
    "社会群岛": (-17.5, -149.5),        # Society Islands
    "阿留申群岛": (52.0, -175.0),      # Aleutian Islands
    "阿留地安群岛": (52.0, -175.0),    # Aleutian Islands (alt)
    "东加塔布群岛": (-21.2, -175.2),   # Tongatapu (Tonga)
    "北加罗林群岛": (7.5, 150.0),      # Caroline Islands
    "航海家群岛": (-14.0, -171.0),     # Navigator Islands (Samoa)
    "留力口夷群岛": (7.0, 171.0),      # Marshall Islands area
    "留加衣群岛": (1.5, 173.0),        # Gilbert Islands (Kiribati)
    "加利福尼亚湾": (28.0, -112.0),    # Gulf of California
    "巴拿马湾": (8.0, -79.0),          # Gulf of Panama
    "火地岛": (-54.8, -68.3),          # Tierra del Fuego
    "加德路披岛": (29.2, -118.3),      # Guadalupe Island (Mexico)
    "帝文岛": (75.1, -87.0),           # Devon Island (Arctic)
    "铁匿利夫岛": (28.3, -16.5),       # Tenerife
    "嘉斯贡尼海湾": (44.5, -3.0),      # Bay of Biscay (Gascony)
    "塞内加尔岛": (14.67, -17.43),     # Gorée Island, Senegal
    "拉·白鲁斯群岛": (45.8, 142.0),   # La Pérouse Strait area
    "企林岛": (-3.0, 152.0),           # Keelung? / New Ireland area
    "帝位海": (10.0, 127.0),           # "Throne Sea" — Sulu Sea area
    "罗地小岛": (-10.5, 123.4),        # Roti Island (Indonesia)
    "韦塞尔角": (-12.0, 136.8),        # Cape Wessel (Australia)
    "小纹贝礁石": (-16.5, 145.5),      # Small reef near Barrier Reef
    "摩宜礁石": (20.8, -156.5),        # Molokai reef (Hawaii)
    "斯各脱暗礁群": (-14.7, 121.8),    # Scott Reef (Indian Ocean)
    "维多利亚暗礁": (-10.0, 142.0),    # Victoria Reef (Torres Strait)
    "依比尼亚": (40.0, -4.0),          # Iberia
    "嘉地埃": (36.53, -6.28),          # Cadiz
    "马露因海面": (-51.75, -59.0),     # Falklands sea area
    # ── Atlantic features ──
    "佛罗里达海峡": (24.0, -81.0),      # Florida Straits
    "佛罗里达湾": (25.0, -81.0),        # Florida Bay
    "加纳里群岛": (28.1, -15.4),        # Canary Islands
    "马德尔群岛": (32.6, -16.9),        # Madeira
    "萨尔加斯海": (30.0, -60.0),        # Sargasso Sea
    "挪威海": (68.0, 0.0),              # Norwegian Sea
    "桑罗克角": (-5.5, -35.3),          # Cape São Roque
    "圣·保罗岛": (0.92, -29.35),       # Saint Paul Rocks
    "阿棱尔群岛": (38.72, -27.22),     # Likely Azores (alt transliteration)
    "火岛": (40.63, -73.16),            # Fire Island (NY)
    "圣罗喀角": (-5.5, -35.3),          # Cape São Roque (alt)
    "佛利奥呷海面": (-23.0, -42.0),     # Cape Frio (Brazil)
    "美岛峡": (18.0, -67.9),            # Mona Passage
    "南大西洋": (-15.0, -25.0),         # South Atlantic
    "大西洋暖流": (35.0, -45.0),        # Gulf Stream area
    "大西洋洲": (30.0, -40.0),          # Atlantis
    "大西洋洲平原": (30.0, -40.0),      # Atlantis plain
    "大西洋海底": (30.0, -40.0),        # Atlantic seabed
    "纽芬兰岛暗礁脉": (46.0, -48.0),   # Grand Banks
    "海底电线": (45.0, -30.0),          # Transatlantic cable
    # ── South America ──
    "巴塔戈尼亚海岸": (-45.0, -67.0),  # Patagonian coast
    "巴西海岸": (-15.0, -39.0),         # Brazilian coast
    "非洲海岸": (0.0, 10.0),            # African coast
    "美洲联邦海岸": (38.0, -76.0),      # US east coast
    "日本海岸": (36.0, 136.0),          # Japanese coast
    "挪威海岸": (62.0, 5.0),            # Norwegian coast
    # ── Arctic ──
    "格陵兰岛": (72.0, -40.0),          # Greenland
    "喀拉海": (75.0, 65.0),             # Kara Sea
    "白海": (65.0, 38.0),               # White Sea
    "鄂毕湾": (70.0, 72.0),             # Ob Bay
    "李亚洛夫群岛": (74.0, 140.0),      # Liakhov Islands
    "北角": (71.17, 25.78),             # North Cape (Nordkapp)
    "南奥克内群岛": (-60.6, -45.5),     # South Orkney Islands
    "南设德兰群岛": (-62.0, -58.0),     # South Shetland Islands
    # ── Other adventure novel locations ──
    "圣·约翰港": (47.56, -52.71),       # St. John's, Newfoundland
    "种族角": (46.63, -53.07),          # Cape Race, Newfoundland
    "内心港": (47.56, -52.71),          # Heart's Content (telegraph station)
    "纽藏伯尔": (78.2, 15.6),           # Ny-Ålesund / Svalbard area
    "斯勃齐堡湾": (78.0, 16.0),        # Spitsbergen bay area
    # ── 神秘岛 (Jules Verne) — real-world references ──
    "里士满": (37.54, -77.44),          # Richmond, Virginia
    "伊利诺斯": (40.0, -89.0),          # Illinois
    "马萨诸塞": (42.41, -71.38),        # Massachusetts
    "衣阿华州": (42.0, -93.5),          # Iowa
    "格林威治": (51.48, 0.0),           # Greenwich
    "墨尔本": (-37.81, 144.96),         # Melbourne
    "墨西哥暖流": (30.0, -80.0),        # Gulf Stream
    "诺福克岛": (-29.03, 167.95),       # Norfolk Island
    "泰地岛": (-17.5, -149.5),          # Tahiti (old transliteration)
    "阿姆斯特丹群岛": (-37.85, 77.55),  # Amsterdam Island (Indian Ocean)
    "玻里尼西亚群岛": (-17.0, -150.0),  # Polynesia
    "福克兰群岛": (-51.75, -59.0),      # Falkland Islands
    "卡利松": (43.75, 4.43),            # Callison / Cailloux area
    "本德尔汗德": (25.5, 80.0),         # Bundelkhand, India
    "安全岛": (-34.0, -152.0),          # Safety Island (fictional, placed in Pacific)
    "百老汇大街": (40.76, -73.98),      # Broadway, NYC
    "西瑞": (36.2, -5.4),              # Ceuta area
    "罗佛敦群岛": (68.25, 14.5),        # Lofoten (alt transliteration)
}

# ── Chinese historical / literary geographic supplement ──
# These override GeoNames because GeoNames matches them to wrong modern places.
# E.g., "西域" → GeoNames finds a village in Zhejiang; correct: Xinjiang region.
# Checked BEFORE GeoNames to prevent mismatches.
_SUPPLEMENT_CN: dict[str, tuple[float, float]] = {
    # Historical regions (武侠/历史小说常用)
    "中原": (34.75, 113.65),      # Central Plains (Henan area)
    "西域": (40.0, 80.0),          # Western Regions (Xinjiang / Central Asia)
    "江南": (30.5, 120.0),         # South of Yangtze (Jiangsu/Zhejiang)
    "塞外": (42.0, 112.0),         # Beyond the Great Wall (Inner Mongolia)
    "关外": (42.0, 123.0),         # Beyond Shanhai Pass (Manchuria)
    "关内": (34.5, 109.0),         # Inside the passes (Guanzhong)
    "关中": (34.3, 108.9),         # Guanzhong Plain (Shaanxi)
    "大漠": (42.0, 105.0),         # Gobi Desert
    "岭南": (23.1, 113.3),         # South of the Nanling Mountains (Guangdong)
    "塞北": (42.0, 112.0),         # North of the Great Wall
    "漠北": (46.0, 105.0),         # Northern desert (Mongolia)
    "漠南": (41.0, 112.0),         # Southern desert (Inner Mongolia)
    "江北": (32.0, 118.0),         # North of Yangtze
    "河北": (38.0, 114.5),         # Historical Hebei (north of Yellow River)
    "河南": (34.0, 113.5),         # Historical Henan (south of Yellow River)
    "河东": (35.5, 111.0),         # East of Yellow River (Shanxi)
    "河西": (38.5, 100.0),         # Hexi Corridor (Gansu)
    "山东": (36.5, 117.0),         # Shandong
    "山西": (37.5, 112.0),         # Shanxi
    "淮西": (32.0, 116.0),         # West of Huai River
    "淮南": (32.5, 117.0),         # South of Huai River
    "淮北": (33.5, 117.0),         # North of Huai River
    "川蜀": (30.5, 104.0),         # Sichuan
    "巴蜀": (30.5, 104.0),         # Ba-Shu (Sichuan/Chongqing)
    "荆楚": (30.5, 112.0),         # Jingchu (Hubei)
    "荆襄": (32.0, 112.0),         # Jingxiang region
    "燕赵": (39.0, 116.0),         # Yan-Zhao (Hebei/Beijing area)
    "苗疆": (27.0, 109.0),         # Miao territory (Guizhou/Hunan border)
    "回疆": (40.0, 78.0),          # Muslim territories (southern Xinjiang)
    "藏地": (31.0, 91.0),          # Tibet
    "吐蕃": (31.0, 91.0),          # Tubo (historical Tibet)
    # Historical capitals & cities (容易被 GeoNames 匹配到同名现代小区)
    "长安": (34.26, 108.94),       # Ancient Xi'an (NOT Shijiazhuang Chang'an Qu)
    "汴梁": (34.80, 114.35),       # Kaifeng (Song capital)
    "汴京": (34.80, 114.35),       # Kaifeng
    "东京": (34.80, 114.35),       # Kaifeng (Song-era Eastern Capital)
    "临安": (30.25, 120.17),       # Hangzhou (Southern Song capital)
    "金陵": (32.06, 118.80),       # Nanjing
    "建康": (32.06, 118.80),       # Nanjing (historical)
    "姑苏": (31.30, 120.62),       # Suzhou
    "平江": (31.30, 120.62),       # Suzhou (Song-era name)
    "大都": (39.90, 116.40),       # Beijing (Yuan capital)
    "燕京": (39.90, 116.40),       # Beijing (historical)
    "北平": (39.90, 116.40),       # Beijing (Republic era)
    "襄阳": (32.01, 112.14),       # Xiangyang
    "成都": (30.57, 104.07),       # Chengdu
    "大理": (25.69, 100.18),       # Dali (Yunnan)
    "昆明": (25.04, 102.68),       # Kunming
    # Famous mountains & landmarks (武侠常用)
    "天山": (42.0, 85.0),          # Tianshan Mountains (Xinjiang, NOT Inner Mongolia)
    "昆仑山": (36.0, 84.0),        # Kunlun Mountains
    "昆仑": (36.0, 84.0),          # Kunlun
    "华山": (34.48, 110.09),       # Mount Hua (Shaanxi)
    "泰山": (36.25, 117.10),       # Mount Tai (Shandong)
    "嵩山": (34.48, 112.95),       # Mount Song (Henan, home of Shaolin)
    "武当山": (32.40, 111.00),     # Wudang Mountain (Hubei)
    "峨眉山": (29.52, 103.33),     # Mount Emei (Sichuan)
    "衡山": (27.25, 112.65),       # Mount Heng (Hunan)
    "恒山": (39.68, 113.73),       # Mount Heng (Shanxi)
    "少林寺": (34.51, 112.94),     # Shaolin Temple
    "武当": (32.40, 111.00),       # Wudang
    "峨眉": (29.52, 103.33),       # Emei
    "终南山": (34.05, 108.85),     # Zhongnan Mountain
    "点苍山": (25.67, 100.10),     # Cangshan (Dali, Yunnan)
    "苍山": (25.67, 100.10),       # Cangshan
    "桃花岛": (29.78, 122.17),     # Peach Blossom Island
    "光明顶": (30.14, 118.17),     # Bright Summit (Huangshan)
    "黄山": (30.14, 118.17),       # Huangshan
    # Passes & strategic points
    "玉门关": (40.36, 93.86),      # Yumen Pass
    "阳关": (39.93, 94.05),        # Yang Pass
    "雁门关": (39.17, 112.87),     # Yanmen Pass
    "山海关": (40.00, 119.75),     # Shanhai Pass
    "函谷关": (34.52, 110.86),     # Hangu Pass
    "潼关": (34.49, 110.24),       # Tong Pass
    "剑门关": (32.29, 105.57),     # Jianmen Pass
    # Chinese seas (also in SUPPLEMENT_GEO, but needed here for CN-scope novels)
    "渤海": (38.5, 119.5),         # Bohai Sea
    "东海": (29.0, 126.0),         # East China Sea
    "黄海": (35.0, 123.0),         # Yellow Sea
    "南海": (12.0, 113.0),         # South China Sea
    # Rivers & water bodies
    "洞庭湖": (29.30, 112.80),     # Dongting Lake
    "鄱阳湖": (29.15, 116.27),     # Poyang Lake
    "太湖": (31.22, 120.13),       # Taihu Lake
    "西湖": (30.24, 120.14),       # West Lake (Hangzhou)
    "长江": (30.0, 115.0),         # Yangtze River (central section)
    "黄河": (35.0, 110.0),         # Yellow River
    "钱塘江": (30.20, 120.20),     # Qiantang River
    "大运河": (33.0, 117.0),       # Grand Canal
    "塔克拉玛干": (39.0, 83.0),    # Taklamakan Desert
    # Historical regions / states (西域)
    "高昌": (42.86, 89.53),        # Gaochang (Turpan, Xinjiang)
    "楼兰": (40.52, 89.73),        # Loulan (ancient Xinjiang city)
    "龟兹": (41.72, 82.97),        # Kucha (Xinjiang)
    "于阗": (37.12, 79.92),        # Khotan (Xinjiang)
    "敦煌": (40.14, 94.66),        # Dunhuang
    # ── Three Kingdoms / historical states & administrative divisions ──
    # Ancient state names (kingdom-level entities, no modern GeoNames match)
    "蜀": (30.57, 104.07),         # Shu (Sichuan)
    "蜀汉": (30.57, 104.07),       # Shu-Han
    "蜀国": (30.57, 104.07),       # Kingdom of Shu
    "西蜀": (30.57, 104.07),       # Western Shu
    "魏": (36.0, 114.0),           # Wei (northern China)
    "曹魏": (36.0, 114.0),         # Cao-Wei
    "魏国": (36.0, 114.0),         # Kingdom of Wei
    "东吴": (31.0, 120.0),         # Eastern Wu (Jiangnan)
    "吴国": (31.0, 120.0),         # Kingdom of Wu
    "江东": (31.0, 119.0),         # East of the Yangtze (Wu territory)
    "西川": (30.5, 104.0),         # Western Sichuan
    "东川": (31.0, 105.0),         # Eastern Sichuan (Bazhong area)
    # Ancient 州 (provinces / regions — many differ from modern city of same name)
    "冀州": (37.5, 115.5),         # Ji Province (Hebei)
    "兖州": (35.5, 116.8),         # Yan Province (Shandong)
    "豫州": (33.0, 114.0),         # Yu Province (Henan)
    "益州": (30.5, 104.0),         # Yi Province (Sichuan)
    "扬州": (31.5, 119.0),         # Yang Province (historical: Jiangsu/Anhui/Zhejiang)
    "幽州": (39.9, 116.4),         # You Province (Beijing area)
    "并州": (37.5, 112.0),         # Bing Province (Taiyuan)
    "凉州": (37.9, 102.6),         # Liang Province (Wuwei, Gansu)
    "雍州": (34.3, 108.9),         # Yong Province (Guanzhong)
    "交州": (21.0, 105.8),         # Jiao Province (Vietnam/Guangxi)
    "司隶": (34.6, 112.4),         # Sili (capital region, Luoyang area)
    "西凉": (37.9, 102.6),         # Western Liang (Gansu)
    # Ancient cities (different names from modern, or too small for GeoNames)
    "许都": (34.0, 113.8),         # Xu Capital (Xuchang)
    "许昌": (34.0, 113.8),         # Xuchang
    "邺城": (36.3, 114.6),         # Ye City (Wei capital, near Handan)
    "邺郡": (36.3, 114.6),         # Ye Commandery
    "下邳": (34.3, 117.9),         # Xiapi (northern Jiangsu)
    "小沛": (34.7, 116.6),         # Xiaopei (near Pei County)
    "江夏": (30.6, 114.3),         # Jiangxia (Wuhan area)
    "夏口": (30.6, 114.3),         # Xiakou (Wuhan area)
    "樊城": (32.0, 112.1),         # Fancheng (north of Xiangyang)
    "新野": (32.5, 112.4),         # Xinye (Nanyang, Henan)
    "江陵": (30.3, 112.2),         # Jiangling (Jingzhou core)
    "南郡": (30.3, 112.2),         # Nan Commandery (Jingzhou)
    "柴桑": (29.7, 116.0),         # Chaisang (Jiujiang area)
    "建业": (32.06, 118.80),       # Jianye (Nanjing, Wu capital)
    "寿春": (32.6, 116.8),         # Shouchun (Anhui)
    "合淝": (31.8, 117.3),         # Hefei (ancient spelling)
    "宛城": (33.0, 112.5),         # Wan City (Nanyang)
    "汝南": (33.0, 114.4),         # Runan (Henan)
    "陈留": (34.8, 114.3),         # Chenliu (Kaifeng area)
    "南阳": (33.0, 112.5),         # Nanyang
    "陇西": (35.0, 104.6),         # Longxi (Gansu)
    "南郑": (33.0, 106.9),         # Nanzheng (Hanzhong area)
    "汉中": (33.1, 107.0),         # Hanzhong
    # Battle sites & strategic locations
    "官渡": (34.8, 114.0),         # Guandu (Battle of Guandu)
    "赤壁": (29.7, 113.9),         # Chibi (Battle of Red Cliffs)
    "长坂坡": (30.8, 111.8),       # Changbanpo (Battle of Changban)
    "华容道": (29.5, 112.7),       # Huarong Path
    "虎牢关": (34.8, 113.2),       # Hulao Pass (Tiger Trap Pass)
    "白帝城": (31.0, 109.5),       # Baidi City (Fengjie, Chongqing)
    "五丈原": (34.2, 107.6),       # Wuzhangyuan (Zhuge Liang's last campaign)
    "街亭": (34.7, 105.9),         # Jieting (Ma Su's defeat)
    "定军山": (33.1, 106.8),       # Mount Dingjun
    "麦城": (30.7, 111.8),         # Mai City (Guan Yu's death)
    "阳平关": (33.0, 106.5),       # Yangping Pass
    "斜谷": (33.9, 107.5),         # Xie Valley (northern Sichuan route)
    "剑阁": (32.2, 105.5),         # Jiange Pass (Shu gateway)
    "葭萌关": (32.4, 105.8),       # Jiameng Pass
    "褒斜道": (33.5, 107.2),       # Baoxie Road (Qinling crossing)
    # Ancient commanderies / counties (三国演义 + 水浒传 + general historical)
    "巴西": (31.4, 106.4),         # 巴西郡 in Sichuan (NOT Brazil!)
    "河内": (35.0, 113.0),         # Henei commandery (NOT Hanoi!)
    "蓝田": (34.2, 109.3),         # Lantian, Shaanxi (NOT Hong Kong!)
    "平原": (37.2, 116.4),         # Pingyuan county, Shandong
    "碣石": (39.9, 119.5),         # Jieshi, Hebei coast
    "涿郡": (39.5, 115.9),         # Zhuo commandery (Hebei)
    "涿县": (39.5, 115.9),         # Zhuo county (Hebei)
    "桃园": (39.5, 115.9),         # Peach Garden (Zhuo, NOT Taiwan!)
    "广宗": (37.1, 115.1),         # Guangzong (Hebei, Yellow Turban battle)
    "颍川": (34.2, 113.5),         # Yingchuan commandery (Henan)
    "陈仓": (34.4, 107.4),         # Chencang (Baoji, Shaanxi)
    "定军山": (33.1, 106.8),       # Mount Dingjun
    "上方谷": (34.0, 107.3),       # Shangfang Valley
    "白马": (35.5, 114.6),         # Baima (Hua county, Henan)
    "安邑": (35.0, 111.0),         # Anyi (southern Shanxi)
    "乌林": (29.8, 113.5),         # Wulin (south bank of Red Cliffs)
    # Other historical place names commonly used across Chinese novels
    "洛阳": (34.62, 112.45),       # Luoyang (override for correct ancient center)
    "荆州": (30.33, 112.24),       # Jingzhou (override for historical center)
    "徐州": (34.26, 117.19),       # Xuzhou
    "青州": (36.7, 118.5),         # Qingzhou
    "长沙": (28.23, 112.94),       # Changsha
    # ── Literary fiction → real prototype mappings ──
    # 平凡的世界 (路遥) — set in northern Shaanxi (陕北), fictional names map to real places
    "黄土高原": (36.5, 109.0),     # Loess Plateau (陕北 center, override GeoNames)
    "原西": (36.58, 110.17),       # 原西县 → 延川县 (Yanchuan, Shaanxi)
    "原西县": (36.58, 110.17),     # Same as above
    "黄原": (36.59, 109.49),       # 黄原地区 → 延安 (Yan'an)
    "黄原地区": (36.59, 109.49),   # Same as above
    "黄原城": (36.59, 109.49),     # Same — the city center
    "铜城": (34.90, 108.95),       # 铜城 → 铜川 (Tongchuan, Shaanxi)
    "双水村": (36.60, 110.20),     # Fictional village near 延川
    "石圪节": (36.55, 110.15),     # Fictional town near 延川
    "石圪节公社": (36.55, 110.15), # Same — commune level
    "大牙湾煤矿": (34.95, 109.00),# Fictional mine near 铜川
    # 白鹿原 (陈忠实) — set in 关中平原 near Xi'an
    "白鹿原": (34.20, 109.10),     # Bailuyuan → east of Xi'an (Lantian area)
    "白鹿村": (34.20, 109.10),     # Same — the village
    "滋水县": (34.15, 109.05),     # Fictional county near Xi'an
    # ── 神秘岛 (Jules Verne) — Lincoln Island is in the South Pacific ──
    # The novel places it at ~34°57'S, 150°30'W. Key island landmarks must be
    # in the supplement to prevent GeoNames false matches (e.g., 富兰克林山→Tennessee).
    "林肯岛": (-34.95, -150.50),   # Lincoln Island (South Pacific)
    "富兰克林山": (-34.93, -150.48),  # Mount Franklin (island volcano, NOT Tennessee)
    "慈悲河": (-34.97, -150.52),   # Mercy River (flows from Mount Franklin)
    "红河": (-34.96, -150.53),     # Red Creek / Falls River
    "格兰特湖": (-34.94, -150.51), # Lake Grant
    "联合湾": (-34.98, -150.49),   # Union Bay
    "鲨鱼湾": (-34.99, -150.47),   # Shark Gulf
    "眺望岗": (-34.92, -150.47),   # Prospect Heights
    "达卡洞": (-34.96, -150.48),   # Dakkar Grotto (Captain Nemo's base)
    "盘蛇半岛": (-34.99, -150.52), # Serpentine Peninsula
    "花岗石宫": (-34.95, -150.49), # Granite House (main dwelling)
    "壁炉": (-34.95, -150.49),     # The Chimneys (first shelter)
    "眺望岗高地": (-34.92, -150.46), # Prospect Heights plateau
}

