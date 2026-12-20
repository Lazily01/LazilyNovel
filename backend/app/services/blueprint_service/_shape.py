"""蓝图长短形态互转：短篇→长篇自动分卷 / 长篇→短篇折叠平铺。"""
from __future__ import annotations


def upgrade_blueprint_to_long(bp: dict) -> dict:
    """短篇 → 长篇：平铺章按阈值自动分卷，启用篇→卷→章三层。"""
    from app.core.config import settings

    if bp.get("length_type") == "long":
        return bp
    flat: list[dict] = []
    for act in bp.get("acts") or []:
        flat.extend(act.get("chapters") or [])
    if not flat:
        bp["acts"] = []
    else:
        size = settings.long_upgrade_volume_size
        acts: list[dict] = []
        for i in range(0, len(flat), size):
            chunk = flat[i:i + size]
            acts.append({
                "name": f"第{i // size + 1}篇",
                "range": [chunk[0]["number"], chunk[-1]["number"]],
                "line": "",
                "opponents": "",
                "cost": "",
                "climax": "",
                "volumes": [{
                    "name": f"第{i // size + 1}卷",
                    "range": [chunk[0]["number"], chunk[-1]["number"]],
                    "goal": "",
                    "climax": "",
                    "next_entry": "",
                    "chapters": chunk,
                }],
            })
        bp["acts"] = acts
    bp["length_type"] = "long"
    return bp


def downgrade_blueprint_to_short(bp: dict) -> dict:
    """长篇 → 短篇：卷章结构折叠回单 act 平铺。"""
    if bp.get("length_type") in ("short", "medium"):
        if bp.get("length_type") == "medium":
            bp["length_type"] = "short"
        return bp
    flat: list[dict] = []
    for act in bp.get("acts") or []:
        for vol in act.get("volumes") or []:
            flat.extend(vol.get("chapters") or [])
    if flat:
        bp["acts"] = [{
            "name": "正文",
            "range": [flat[0]["number"], flat[-1]["number"]],
            "line": "",
            "opponents": "",
            "cost": "",
            "climax": "",
            "volumes": [],
            "chapters": flat,
        }]
    else:
        bp["acts"] = []
    bp["length_type"] = "short"
    return bp
