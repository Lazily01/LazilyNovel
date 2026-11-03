"""ChapterFact Pydantic models for structured novel chapter analysis."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from pydantic import BaseModel, Field, field_validator
from typing import Literal


class AbilityGained(BaseModel):
    dimension: str = ""  # "境界" / "技能" / "身份"
    name: str = ""
    description: str = ""


class CharacterLocationFact(BaseModel):
    location: str = Field(description="本章实际到达/身处的场所；未到达的目的地、回忆、照片和转述不是当前位置")
    evidence: str = ""
    narrative_frame: Literal["current", "flashback", "reported", "dream", "planned", "unknown"] = "unknown"


class CharacterEmotionFact(BaseModel):
    label: str = Field(max_length=20, description="本章显露的具体情绪，如紧张、平静；不是性格或善恶")
    evidence: str = ""
    source_start: int | None = None  # Server-resolved codepoint offset in this source version.
    narrative_frame: Literal["current", "flashback", "reported", "dream", "planned", "unknown"] = "unknown"
    basis: Literal["explicit", "behavior"] = "behavior"


class CharacterAttitudeFact(BaseModel):
    target: str = Field(description="态度所指向的具体人物姓名或固定称呼；不能用主角、他等泛称")
    label: str = Field(max_length=20, description="本章对该对象的态度，如关心、戒备、敌意；不是长期关系")
    evidence: str = ""
    source_start: int | None = None
    narrative_frame: Literal["current", "flashback", "reported", "dream", "planned", "unknown"] = "unknown"
    basis: Literal["explicit", "behavior"] = "behavior"


class CharacterFact(BaseModel):
    name: str
    # 建书契约里的稳定人物身份；正文抽取识别到已知人物时复用，不能用姓名代替。
    character_id: str | None = None
    new_aliases: list[str] = []
    # Source-only attendance review owns these fields; passive patients,
    # visible bodies and unresolved figures need not invent a visit or action.
    presence_evidence: str = ""
    presence_frame: Literal["current", "flashback", "reported", "dream", "planned", "unknown"] = "unknown"
    # description 会随 JSON schema 进抽取提示词（schema.py 直接 dump 模型），
    # 是 LLM 唯一能看到的字段说明 —— 2026-09-21 前无 description，实测 LLM
    # 只填外貌（「眼下发青」），处境状态（卧床/被羁押/已判刑）从未进事实库，
    # 写作锚点的状态通道因此无米下锅。
    appearance: str | None = Field(
        default=None,
        description="本章末该人物一个主要持续处境（卧床/被羁押/重伤未愈等），无处境可记一项外貌；短暂动作进events。整句必须由appearance_evidence直接支持，不打包多个出处，不把他人的话/动作归给此人；无则不填",
    )
    # None distinguishes legacy records from newly classified but unknown states.
    appearance_frame: Literal["current", "flashback", "reported", "dream", "planned", "unknown"] | None = None
    appearance_evidence: str = Field(default="", description="本章正文中直接支持该状态的连续逐字原句")
    abilities_gained: list[AbilityGained] = []
    locations_in_chapter: list[str] = []
    location_observations: list[CharacterLocationFact] | None = None
    # None = legacy/not extracted; [] = read this chapter, no supported observation.
    emotions: list[CharacterEmotionFact] | None = None
    attitudes: list[CharacterAttitudeFact] | None = None
    affect_review_needed: bool = False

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
    actor: str | None = Field(default=None,description="动作实际执行者：获得=实际取得者；赠予=给出者；使用=使用者。不能把给出者放到获得actor")
    recipient: str | None = Field(default=None,description="赠予/转交的接受者；获得动作的取得者放actor，此字段null。持有/带来不代表本章刚获得")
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
    actor: str | None = None
    evidence: str | None = None  # None = legacy; new events require a source quote.
    narrative_frame: Literal["current", "flashback", "reported", "dream", "planned", "unknown"] | None = None


class ConceptFact(BaseModel):
    name: str
    category: str  # 修炼体系/种族/货币/功法/...
    definition: str | None = ""
    related: list[str] = []


class ForeshadowingFact(BaseModel):
    name: str
    # 建书契约里的计划伏笔身份；与图谱自己的 canonical_id 分开保存。
    plan_foreshadow_id: str | None = None
    content: str = ""
    status: str = "pending"  # pending=已埋未收 / paid_off=已回收 / dropped=已废弃
    related: list[str] = []  # 关联的角色/事件名
    # None = legacy provenance unavailable; new extraction must supply a quote.
    seed_evidence: str | None = Field(default=None, description="本章新增或推进该未解问题的连续逐字原句；仅在旧上下文出现不算本章推进")
    # FORESHADOW_PAYOFF_CONTRACT.md 契约字段（可选向后兼容）
    source_chapter: int | None = None  # 首次埋下的正文章节号（>0）
    canonical_id: str | None = None  # 稳定标识 (story_id:source_chapter:canonical_name)
    payoff_of: str | None = None  # 若当前章回收，指向原伏笔的 canonical_id（不能用名称代替）
    payoff_evidence: str = ""  # 本章回收的原文逐字引句
    resolution: str = ""  # 回收说明（解答了什么核心问题）
    payoff_source_digest: str = ""  # 语义复核时所指来源版本
    payoff_reviewed: bool = False  # 服务端独立语义复核结果，禁止采用抽取模型自报值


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


class SceneContextFact(BaseModel):
    """Chapter-local setting, with separate narrative frames and source quotes."""
    narrative_frame: Literal["current", "flashback", "reported", "dream", "planned", "unknown"] = "unknown"
    time: str = ""
    time_evidence: str = ""
    location: str = ""
    location_evidence: str = ""
    environment: str = Field(default="", description="从environment_evidence逐字复制一段短的天气、光线、声音或空间布置原文，不改写或拼接；人物动作/持物/体感不是环境")
    environment_evidence: str = ""

    @field_validator("time", "time_evidence", "location", "location_evidence", "environment", "environment_evidence", mode="before")
    @classmethod
    def _empty_unknown_dimension(cls, value):
        return "" if value is None else value


class FactSemanticReview(BaseModel):
    """Server-reconstructed claim plus a separate source-support verdict."""
    claim_id: str
    kind: str
    subject: str = ""
    target: str = ""
    claim: str = ""
    evidence: str = ""
    narrative_frame: str = "unknown"
    source_start: int | None = None
    verdict: Literal["supported", "uncertain", "rejected", "not_reviewed"] = "not_reviewed"
    reason: str = ""
    support_evidence: str = ""
    category: str = ""
    counter_evidence: str = ""
    replacement_claim: str = ""
    replacement_evidence: str = ""
    replacement_category: str = ""


class ChapterFact(BaseModel):
    source_digest: str = ""  # 服务端保存时记录的正文指纹，旧事实缺省待核
    memory_contract_version: int = 0  # Server-only capability version, not a quality score.
    source_review_complete: bool = False  # Source-only roster/event/scene protocols completed.
    # full = 跑过 grounding 复核；light = 只跑主抽取（分层抽取的非关键章）。
    # 轻量事实仍参与写作锚点，但没有「逐句原文支持」这层保证。
    review_mode: Literal["full", "light"] = "full"
    source_review_signature: str = ""  # Server fingerprint for retrying only the unfinished support stage.
    semantic_reviews: list[FactSemanticReview] | None = None
    chapter_id: int
    novel_id: str
    characters: list[CharacterFact] = []
    # Concrete but unnamed participants belong to this chapter, not a
    # cross-chapter person identity inferred from a shared occupation/title.
    local_participants: list[CharacterFact] = []
    # None = legacy extraction did not classify presence; [] = classified, nobody on scene.
    # Keep characters broad for relationships/foreshadowing; this is live-scene attendance only.
    present_characters: list[str] | None = None
    # Server flag: removed/ambiguous declared actors are not a complete roster.
    presence_review_needed: bool = False
    # None = legacy/not classified; [] = classified, no explicit setting.
    scene_contexts: list[SceneContextFact] | None = None
    relationships: list[RelationshipFact] = []
    locations: list[LocationFact] = []
    spatial_relationships: list[SpatialRelationship] = []
    item_events: list[ItemEventFact] = []
    org_events: list[OrgEventFact] = []
    events: list[EventFact] = []
    new_concepts: list[ConceptFact] = []
    foreshadowing: list[ForeshadowingFact] = []
    world_declarations: list[WorldDeclaration] = []
