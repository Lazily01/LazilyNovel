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
    schema["properties"].pop("presence_review_needed", None)
    schema["properties"].pop("local_participants", None)
    schema["properties"].pop("memory_contract_version", None)
    schema["properties"].pop("semantic_reviews", None)
    schema["properties"].pop("source_review_complete", None)
    schema["properties"].pop("source_review_signature", None)
    for field in ("chapter_id", "novel_id"):
        schema["properties"].pop(field, None)
    schema["required"] = [field for field in schema.get("required", []) if field not in {"chapter_id", "novel_id"}]

    defs = schema.get("$defs", {})
    defs.pop("FactSemanticReview", None)
    # These selection fields are transport-only. The server reconstructs an
    # exact source quote before validation; stored facts keep the quote itself.
    for model, fields in {
        "CharacterFact": ("appearance_evidence",), "RelationshipFact": ("evidence",),
        "SceneContextFact": ("time_evidence", "location_evidence", "environment_evidence"),
        "ForeshadowingFact": ("seed_evidence", "payoff_evidence"),
        "LocationFact": ("parent_evidence",),
        "CharacterEmotionFact": ("evidence",), "CharacterAttitudeFact": ("evidence",),
        "EventFact": ("evidence",),
        "CharacterLocationFact": ("evidence",),
        "WorldDeclaration": ("narrative_evidence",),
    }.items():
        for field in fields:
            defs[model]["properties"][f"{field}_line"] = {
                "anyOf": [{"type": "integer", "minimum": 1}, {"type": "null"}],
                "description": "直接支持对应值的本章[L编号]原文行；服务端复制该整行，不拼接/改写。无依据填null",
            }

    if "CharacterFact" in defs:
        props = defs["CharacterFact"]["properties"]
        props.pop("affect_review_needed", None)
        props.pop("presence_evidence", None)
        props.pop("presence_frame", None)
        props.pop("locations_in_chapter", None)
        props["location_observations"].pop("anyOf", None)
        props["location_observations"].pop("default", None)
        props["location_observations"].update(type="array", items={"$ref": "#/$defs/CharacterLocationFact"})
        defs["CharacterFact"].setdefault("required", []).append("location_observations")
        props["appearance_frame"].pop("anyOf", None)
        props["appearance_frame"].pop("default", None)
        props["appearance_frame"].update(type="string", enum=["current", "flashback", "reported", "dream", "planned", "unknown"])
        props["appearance_frame"]["description"] = "appearance所指叙事层；回忆、转述往事/异地事件、梦境和计划不更新主叙事当前状态。无状态或无法判定填unknown"
        props["character_id"]["description"] = "已登记人物的稳定契约 ID；只能从人物候选清单原样复制，新人物或旧事实没有 ID 时填 null"
        defs["CharacterFact"].setdefault("required", []).extend(["appearance_frame", "appearance_evidence"])
        for field, model in (("emotions", "CharacterEmotionFact"), ("attitudes", "CharacterAttitudeFact")):
            props[field].pop("anyOf", None)
            props[field].pop("default", None)
            props[field].update(type="array", items={"$ref": f"#/$defs/{model}"})
            defs["CharacterFact"].setdefault("required", []).append(field)

    # These fields have no consumer beyond extraction/validation. Keep legacy
    # decoding in the model, but stop spending provider output on new values.
    defs["LocationFact"]["properties"].pop("peers", None)
    defs["SpatialRelationship"]["properties"].pop("confidence_score", None)
    defs["SpatialRelationship"]["properties"].pop("confidence", None)
    defs["SpatialRelationship"]["properties"].pop("waypoints", None)
    defs["WorldDeclaration"]["properties"].pop("confidence", None)
    # Region divisions and portals contribute source-checked locations. The
    # retired map solver was the only consumer of the other declaration types.
    defs["WorldDeclaration"]["properties"]["declaration_type"]["enum"] = ["region_division", "portal"]
    for model in ("CharacterEmotionFact", "CharacterAttitudeFact", "CharacterLocationFact"):
        if model == "CharacterLocationFact":
            defs[model].setdefault("required", []).extend(["evidence", "narrative_frame"])
            continue
        defs[model].setdefault("required", []).extend(["evidence", "narrative_frame", "basis"])
    from src.extraction.affect import EMOTION_LABELS, ATTITUDE_LABELS
    for model in ("CharacterEmotionFact", "CharacterAttitudeFact"):
        defs[model]["properties"].pop("source_start", None)
    defs["CharacterEmotionFact"]["properties"]["label"]["enum"] = sorted(EMOTION_LABELS)
    defs["CharacterAttitudeFact"]["properties"]["label"]["enum"] = sorted(ATTITUDE_LABELS)

    # Unknown actors/places and genuinely empty chapters must remain representable.
    if "EventFact" in defs:
        props = defs["EventFact"].get("properties", {})
        props["actor"]["description"] = "动作的实际执行者；participants无固定顺序，不用其首项猜主体。无法确认填null"
        props["evidence"].pop("anyOf", None)
        props["evidence"].pop("default", None)
        props["evidence"]["type"] = "string"
        props["narrative_frame"].pop("anyOf", None)
        props["narrative_frame"].update(type="string", enum=["current", "flashback", "reported", "dream", "planned", "unknown"])
        defs["EventFact"].setdefault("required", []).extend(["actor", "evidence", "narrative_frame"])
        if "participants" in props:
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

    if "ForeshadowingFact" in defs:
        props = defs["ForeshadowingFact"]["properties"]
        props.pop("plan_foreshadow_id", None)
        props.pop("payoff_reviewed", None)
        props.pop("payoff_source_digest", None)
        props.pop("source_chapter", None)
        props["status"]["enum"] = ["pending", "paid_off"]
        props["seed_evidence"].pop("anyOf", None)
        props["seed_evidence"].pop("default", None)
        props["seed_evidence"]["type"] = "string"
        defs["ForeshadowingFact"].setdefault("required", []).append("seed_evidence")
        props["payoff_of"]["description"] = "回收目标的完整候选ID；只能从前序候选清单复制，不能使用名称或自造ID"
        props["canonical_id"]["description"] = "继续同一个前序未解问题时从FS_CANDIDATE复制ID；本章新问题填null，服务端生成身份；不能自造ID或借用仅名字相似的问题"
        props["payoff_evidence"]["description"] = "本章正文中逐字相同、直接揭晓目标问题的完整引句"
        props["resolution"]["description"] = "说明原问题的哪些事实被解答；猜测、部分回应不算回收"
    schema["properties"].pop("source_digest", None)

    # Require classification without requiring fictional entities to fill arrays.
    root_props = schema.get("properties", {})
    if "present_characters" in root_props:
        # New extractions must state attendance explicitly; legacy stored facts
        # may still omit the field and remain distinguishable from an empty list.
        root_props["present_characters"].pop("anyOf", None)
        root_props["present_characters"].pop("default", None)
        root_props["present_characters"]["type"] = "array"
        root_props["present_characters"]["items"] = {"type": "string"}
        schema.setdefault("required", []).append("present_characters")
    if "scene_contexts" in root_props:
        root_props["scene_contexts"].pop("anyOf", None)
        root_props["scene_contexts"].pop("default", None)
        root_props["scene_contexts"].update(type="array", items={"$ref": "#/$defs/SceneContextFact"})
        schema.setdefault("required", []).append("scene_contexts")
    for field in ("characters", "relationships", "locations", "events"):
        if field in root_props:
            root_props[field].pop("default", None)

    return schema
