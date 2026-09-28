"""ChapterFact Pydantic models for structured novel chapter analysis."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from pydantic import BaseModel, Field, field_validator


class AbilityGained(BaseModel):
    dimension: str = ""  # "境界" / "技能" / "身份"
    name: str = ""
    description: str = ""


class CharacterFact(BaseModel):
    name: str
    new_aliases: list[str] = []
    # description 会随 JSON schema 进抽取提示词（schema.py 直接 dump 模型），
    # 是 LLM 唯一能看到的字段说明 —— 2026-09-21 前无 description，实测 LLM
    # 只填外貌（「眼下发青」），处境状态（卧床/被羁押/已判刑）从未进事实库，
    # 写作锚点的状态通道因此无米下锅。
    appearance: str | None = Field(
        default=None,
        description="本章末该人物的外貌与处境状态，优先处境（如：卧床不起/被羁押/已判刑/重伤未愈/躲藏中），外貌次要；无则不填",
    )
    abilities_gained: list[AbilityGained] = []
    locations_in_chapter: list[str] = []

    @field_validator("abilities_gained", mode="before")
    @classmethod
    def _coerce_abilities(cls, v: list) -> list:
        """LLM sometimes returns plain strings instead of AbilityGained dicts."""
        if not isinstance(v, list):
            return []
        result = []
        for item in v:
            if isinstance(item, str):
                result.append({"dimension": "技能", "name": item, "description": ""})
            elif isinstance(item, dict):
                result.append(item)
        return result


class RelationshipFact(BaseModel):
    person_a: str
    person_b: str
    relation_type: str
    is_new: bool = True
    previous_type: str | None = None
    evidence: str = ""


class LocationFact(BaseModel):
    name: str
    type: str
    parent: str | None = None
    parent_evidence: str | None = None  # v0.63.0: evidence for parent assignment (≤30 chars)
    peers: list[str] | None = None  # same-level spatially adjacent/parallel entities
    description: str | None = None
    role: str | None = None  # "setting" | "referenced" | "boundary"


class ItemEventFact(BaseModel):
    item_name: str
    item_type: str
    action: str  # 出现/获得/使用/赠予/消耗/丢失/损毁
    actor: str | None = None
    recipient: str | None = None
    description: str | None = None


class OrgRelation(BaseModel):
    other_org: str
    type: str  # 盟友/敌对/从属/竞争


class OrgEventFact(BaseModel):
    org_name: str = ""
    org_type: str = ""
    member: str | None = None
    role: str | None = None
    action: str = "其他"  # 加入/离开/晋升/阵亡/叛出/逐出 (default for LLM omission tolerance)
    description: str | None = None
    org_relation: OrgRelation | None = None


class EventFact(BaseModel):
    summary: str
    type: str  # 战斗/成长/社交/旅行/其他
    importance: str = "medium"  # high/medium/low
    participants: list[str] = []
    location: str | None = None


class ConceptFact(BaseModel):
    name: str
    category: str  # 修炼体系/种族/货币/功法/...
    definition: str | None = ""
    related: list[str] = []


class ForeshadowingFact(BaseModel):
    name: str
    content: str = ""
    status: str = "pending"  # pending=已埋未收 / paid_off=已回收 / dropped=已废弃
    related: list[str] = []  # 关联的角色/事件名
    # FORESHADOW_PAYOFF_CONTRACT.md 契约字段（可选向后兼容）
    source_chapter: int | None = None  # 首次埋下的正文章节号（>0）
    canonical_id: str | None = None  # 稳定标识 (story_id:source_chapter:canonical_name)
    payoff_of: str | None = None  # 若当前章回收，指向原伏笔的 canonical_id 或原始名称
    payoff_evidence: str = ""  # 本章回收的原文逐字引句
    resolution: str = ""  # 回收说明（解答了什么核心问题）


class SpatialRelationship(BaseModel):
    source: str
    target: str
    relation_type: str  # direction/distance/contains/adjacent/separated_by/terrain/in_between/travel_path/relative_scale/cluster
    value: str = ""  # e.g. "north_of", "三天路程（步行）", "河流", "on_coast"; empty for contains/adjacent
    confidence: str = "medium"  # high/medium/low
    narrative_evidence: str = ""
    distance_class: str | None = None  # "near"/"medium"/"far"/"very_far"
    confidence_score: float | None = None  # 0.0-1.0, numeric confidence for solver
    waypoints: list[str] | None = None  # travel_path only: intermediate locations

    @field_validator(
        "source", "target", "relation_type", "value", "confidence",
        "narrative_evidence", mode="before",
    )
    @classmethod
    def _coerce_none_to_empty(cls, v: object) -> object:
        """Weak/local LLMs emit null for these string fields (esp. `value` on
        contains/adjacent relations). Coerce None -> "" so one null field does
        not fail validation of the entire chapter. Downstream consumers already
        skip entries with empty source/target/value."""
        return "" if v is None else v


class WorldDeclaration(BaseModel):
    declaration_type: str  # region_division / layer_exists / portal / region_position
    content: dict  # type-specific structured content
    narrative_evidence: str = ""
    confidence: str = "medium"  # high / medium / low


class ChapterFact(BaseModel):
    chapter_id: int
    novel_id: str
    characters: list[CharacterFact] = []
    # None = legacy extraction did not classify presence; [] = classified, nobody on scene.
    # Keep characters broad for relationships/foreshadowing; this is live-scene attendance only.
    present_characters: list[str] | None = None
    relationships: list[RelationshipFact] = []
    locations: list[LocationFact] = []
    spatial_relationships: list[SpatialRelationship] = []
    item_events: list[ItemEventFact] = []
    org_events: list[OrgEventFact] = []
    events: list[EventFact] = []
    new_concepts: list[ConceptFact] = []
    foreshadowing: list[ForeshadowingFact] = []
    world_declarations: list[WorldDeclaration] = []
