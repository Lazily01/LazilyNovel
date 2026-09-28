from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.models.chapter_fact import ChapterFact
RELATION_TYPE_VOCABULARY = frozenset({
    # 血亲
    "父子", "父女", "母子", "母女", "兄弟", "兄妹", "姐弟", "姐妹",
    "叔侄", "姑侄", "祖孙", "继父子", "继父女",
    # 亲密
    "夫妻", "恋人", "爱慕", "求亲", "逼婚",
    # 师承/从属
    "师徒", "主仆", "君臣", "上下级", "同门", "师兄弟",
    # 社交
    "朋友", "结拜兄弟", "同学", "同事", "同僚", "邻居", "熟人",
    "陌生人", "同乡", "医患", "同伙", "发小", "冤家",
    # 修仙/家族类
    "表亲", "婚约", "血脉",
    # 敌对（细分优先，笼统"敌对"兜底）
    "情敌", "宿敌", "仇人", "对手", "敌对",
    # 利益/交易/管制（商业、卖血、江湖等场景）
    "债主", "债户", "买家与卖家", "雇与佣", "监管与被管", "合伙",
    # 其他（救助/照护类）
    "救助", "收养", "监护", "宠物主人", "合作",
})
def _build_extraction_schema() -> dict:
    """Build a customized JSON schema with stricter constraints for better LLM output."""
    schema = ChapterFact.model_json_schema()

    # Remove $defs reference layer if present — flatten for simpler LLM consumption
    # Add minItems hints to encourage non-empty arrays
    defs = schema.get("$defs", {})

    # Patch EventFact: require participants with minItems=1
    if "EventFact" in defs:
        props = defs["EventFact"].get("properties", {})
        if "participants" in props:
            props["participants"]["minItems"] = 1
            props["participants"].pop("default", None)
        if "location" in props:
            # Remove default null to encourage filling
            props["location"].pop("default", None)

    # Patch RelationshipFact: constrain relation_type to the stable vocabulary
    if "RelationshipFact" in defs:
        props = defs["RelationshipFact"].get("properties", {})
        if "relation_type" in props:
            props["relation_type"]["enum"] = sorted(RELATION_TYPE_VOCABULARY)
            props["relation_type"]["description"] = (
                "关系类型，必须从枚举中选择语义最接近的一个，禁止自创类型词"
            )

    # Patch ChapterFact: require non-empty characters, relationships, locations, events
    root_props = schema.get("properties", {})
    if "present_characters" in root_props:
        # New extractions must state attendance explicitly; legacy stored facts
        # may still omit the field and remain distinguishable from an empty list.
        root_props["present_characters"].pop("anyOf", None)
        root_props["present_characters"].pop("default", None)
        root_props["present_characters"]["type"] = "array"
        root_props["present_characters"]["items"] = {"type": "string"}
        schema.setdefault("required", []).append("present_characters")
    for field in ("characters", "relationships", "locations", "events"):
        if field in root_props:
            root_props[field]["minItems"] = 1
            root_props[field].pop("default", None)

    return schema
