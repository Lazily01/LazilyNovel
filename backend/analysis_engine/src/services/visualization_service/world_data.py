"""世界观页轻量数据源（列表/详情视图，零地图依赖）。

geo/地图链归档（2026-09-21，ADR-0002 执行）后，原 get_map_data（~800 行
装配 + map_layout_service / geo_resolver / geo_tiering）一并入档。世界工作
台的列表/详情仍需要「地点清单 + 地理上下文」，本模块只生产这份数据 ——
不产布局、坐标、轨迹、地形、质量诊断。响应形状与前端 MapData 兼容
（地图字段为空壳），地图视图已随链下线。
"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from collections import defaultdict

from src.db import world_structure_store
from .graph import _load_facts_in_range, get_analyzed_range

# 角色优先级：同一地点多章出现时取最显著角色（与归档版一致）
_ROLE_PRIORITY = {"setting": 3, "boundary": 2, "referenced": 1}
# 抽取 type → 前端层级枚举（tier_map 缺失时的兜底；前端 tierLabel 还有二级兜底）
_TYPE_TIER = {
    "world": "world", "continent": "continent", "kingdom": "kingdom",
    "region": "region", "province": "region", "country": "kingdom",
    "city": "city", "town": "town", "village": "village",
    "landmark": "landmark", "building": "building", "room": "room",
}


async def get_world_data(novel_id: str, chapter_start: int, chapter_end: int) -> dict:
    first, last = await get_analyzed_range(novel_id)
    if chapter_end <= 0:
        if last > 0:
            chapter_start = chapter_start if chapter_start > 0 else first
            chapter_end = last
        else:
            chapter_end = chapter_start
    elif chapter_start <= 0:
        chapter_start = first if first > 0 else 1

    facts = await _load_facts_in_range(novel_id, chapter_start, chapter_end)

    loc_info: dict[str, dict] = {}
    loc_chapters: dict[str, set[int]] = defaultdict(set)
    loc_role: dict[str, str | None] = {}

    for fact in facts:
        ch = fact.chapter_id
        for loc in fact.locations:
            loc_chapters[loc.name].add(ch)
            if loc.name not in loc_info:
                loc_info[loc.name] = {"name": loc.name, "type": loc.type, "parent": loc.parent}
            elif loc.parent and not loc_info[loc.name]["parent"]:
                loc_info[loc.name]["parent"] = loc.parent
            if loc.role:
                cur = loc_role.get(loc.name)
                if cur is None or _ROLE_PRIORITY.get(loc.role, 0) > _ROLE_PRIORITY.get(cur, 0):
                    loc_role[loc.name] = loc.role

    def get_level(name: str, visited: set[str] | None = None) -> int:
        if visited is None:
            visited = set()
        if name in visited:
            return 0  # 环：父链成环按根处理
        visited.add(name)
        info = loc_info.get(name)
        if not info or not info["parent"]:
            return 0
        return 1 + get_level(info["parent"], visited)

    try:
        ws = await world_structure_store.load(novel_id)
    except Exception:
        ws = None
    tier_map = ws.location_tiers if ws else {}

    locations = [
        {
            "id": name,
            "name": name,
            "type": info["type"],
            "parent": info["parent"],
            "level": get_level(name),
            "mention_count": len(loc_chapters.get(name, set())),
            "tier": tier_map.get(name) or _TYPE_TIER.get((info["type"] or "").strip(), "city"),
            "icon": "generic",
            "role": loc_role.get(name),
        }
        for name, info in loc_info.items()
    ]
    locations.sort(key=lambda loc: (-loc["mention_count"], loc["name"]))

    # 地理上下文：地点描写 + 空间关系原文证据（详情面板「这里发生过的事」）
    geo_context: list[dict] = []
    for fact in facts:
        entries: list[dict] = []
        for loc in fact.locations:
            if loc.description:
                entries.append({"type": "location", "name": loc.name, "text": loc.description})
        for sr in fact.spatial_relationships:
            if sr.narrative_evidence:
                entries.append({
                    "type": "spatial",
                    "name": f"{sr.source} → {sr.target}",
                    "text": sr.narrative_evidence,
                })
        if entries:
            geo_context.append({"chapter": fact.chapter_id, "entries": entries})

    return {
        "locations": locations,
        "trajectories": {},
        "spatial_constraints": [],
        "layout": [],
        "layout_mode": "hierarchy",
        "terrain_url": None,
        "analyzed_range": [first, last],
        "geography_context": geo_context,
    }
