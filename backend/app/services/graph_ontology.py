"""小说知识图谱本体定义：实体/关系类型 + 提取指令。

从 novel_graph_service.py 拆出。Graphiti 用 Pydantic 模型定义实体/关系类型，
这些模型决定了灌入时 LLM 抽取什么、怎么抽取。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


# ─── 实体类型 ────────────────────────────────────────

class CharacterEntity(BaseModel):
    """小说角色"""
    full_name: str = Field(description="角色全名")
    role_type: str = Field(description="主角/配角/反派/导师/路人等")
    personality: str = Field(description="性格核心词，2-3个")
    motivation: str = Field(description="该角色目前最核心的动机/目标")
    behavior_tendency: str = Field(description="主动/被动、合作/对抗、理性/感性")
    current_state: str = Field(description="该角色当前处境，一句话概括")


class LocationEntity(BaseModel):
    """地点/场景"""
    location_name: str = Field(description="地点名称")
    description: str = Field(description="场景描述")
    era: str = Field(default="", description="时代背景")


class FactionEntity(BaseModel):
    """势力/组织"""
    faction_name: str = Field(description="势力名称")
    goal: str = Field(description="势力核心目标")
    stance: str = Field(default="", description="立场倾向")


class ForeshadowingEntity(BaseModel):
    """伏笔/悬念"""
    content: str = Field(description="伏笔内容")
    status: str = Field(description="pending(已埋) / paid_off(已收) / dropped(已弃)")
    related_characters: str = Field(default="", description="关联角色，逗号分隔")


class EventEntity(BaseModel):
    """关键事件"""
    event_name: str = Field(description="事件概述")
    chapter: str = Field(default="", description="发生在哪一章")
    impact: str = Field(default="", description="事件影响")


# ─── 关系类型 ────────────────────────────────────────

class RelationshipEdge(BaseModel):
    """角色关系"""
    relation_type: str = Field(description="关系类型：敌对/盟友/暗恋/师徒/亲子/从属等")
    description: str = Field(default="", description="关系补充说明")


class ParticipatesEdge(BaseModel):
    """参与关系（角色↔事件）"""
    role: str = Field(description="在该事件中的角色：发起者/受害者/旁观者等")


class BelongsToEdge(BaseModel):
    """从属关系（角色↔势力）"""
    position: str = Field(default="", description="在势力中的地位")


class OccursAtEdge(BaseModel):
    """发生地点（事件↔地点）"""
    time_hint: str = Field(default="", description="时间线索")


class ForeshadowedByEdge(BaseModel):
    """伏笔关联（伏笔↔角色/事件）"""
    hint: str = Field(default="", description="伏笔线索描述")


# ─── 注册本体 ────────────────────────────────────────

NOVEL_ENTITY_TYPES: dict[str, type[BaseModel]] = {
    "Character": CharacterEntity,
    "Location": LocationEntity,
    "Faction": FactionEntity,
    "Foreshadowing": ForeshadowingEntity,
    "Event": EventEntity,
}

NOVEL_EDGE_TYPES: dict[str, type[BaseModel]] = {
    "RELATES_TO": RelationshipEdge,
    "PARTICIPATES": ParticipatesEdge,
    "BELONGS_TO": BelongsToEdge,
    "OCCURS_AT": OccursAtEdge,
    "FORESHADOWED_BY": ForeshadowedByEdge,
    "LIVES_IN": OccursAtEdge,  # 角色所在地点（居住/来自/到访）
}

# 关系方向映射：(source_type, target_type) -> [edge_type_names]
NOVEL_EDGE_TYPE_MAP: dict[tuple[str, str], list[str]] = {
    ("Character", "Character"): ["RELATES_TO"],
    ("Character", "Event"): ["PARTICIPATES"],
    ("Character", "Faction"): ["BELONGS_TO"],
    ("Character", "Foreshadowing"): ["FORESHADOWED_BY"],
    ("Character", "Location"): ["LIVES_IN"],
    ("Location", "Character"): ["LIVES_IN"],
    ("Event", "Location"): ["OCCURS_AT"],
    ("Event", "Foreshadowing"): ["FORESHADOWED_BY"],
}

# 自定义提取指令（告诉 LLM 怎么从小说中提取）
NOVEL_EXTRACTION_INSTRUCTIONS = """
你正在分析一部小说的正文。请从文本中提取以下类型的实体和关系。

## 实体类型
- Character（角色）：有名字、对剧情有作用的人物
- Location（地点）：故事中反复出现的场景地点
- Faction（势力）：组织、阵营、帮派
- Foreshadowing（伏笔）：已埋下但尚未收束的悬念、预言、暗示
- Event（事件）：推动剧情的关键情节转折点

## 关系类型（必须按实体类型选择，禁止一律用 RELATES_TO）
- RELATES_TO：角色对角色（敌对/盟友/暗恋/师徒/亲子/主仆等，fact 里写明具体关系）
- PARTICIPATES：角色对事件（参与/经历/目睹）
- BELONGS_TO：角色对势力（从属/加入/效力）
- OCCURS_AT：事件对地点（发生在某处）
- FORESHADOWED_BY：伏笔对角色/事件（关联）
- LIVES_IN：角色对地点（居住/出生/来自/到访某地）

## 不要提取（极其重要，宁少勿滥）
1. 【自序/前言/后记/译本序】不是正文，其中提到的人名（如真实作家、历史人物）一律不提取
2. 【群组/集合实体】禁止提取"三个儿子""朋友们""几个女儿"这类群体，只提取有独立名字的个体
3. 【只出现一次的无名路人】没有名字、仅出现一次的背景人物（如"瘦子""路边的老人"）不提取
4. 【模糊指代】"那个叫什么英的女人"这类连名字都不确定的指代，不提取
5. 【抽象概念/主题/观点】"命运""苦难""时代变迁"等不是实体
6. 【修饰语当实体】"生于意大利的乐队长"里"意大利"是修饰语不是地点实体
7. 【作品外人物】只在正文中被阅读、引用、授课或举例提到的作家、历史人物、
   神话/戏剧/小说人物，不属于本故事世界，不要提取为 Character；只有在本故事
   世界中实际出场、行动、说话或持续影响剧情的人物才提取
8. 【背景描述】"穿仆人制服的人"、"漂亮的年轻女士"、"高大的绅士"、"头发灰白的老人"
   等只出现一次的无名背景人物不要提取；有明确姓名或在多章持续出现的称谓角色才保留

## 角色提取规则
1. 角色名必须使用全名/常用名，不要带"同学""小姐""老板"等称谓后缀
   正确：秦朝 | 错误：秦朝同学、秦老板
2. 【名字一致性-极其重要】同一个角色在全文出现时，必须始终使用完全相同的名字：
   - 禁止用不同叫法指代同一人（"卡佳"和"公爵的女儿"和"卡佳小姐"必须统一为一个名字）
   - 如果角色有全名+简称（如"叶戈尔.叶菲莫夫"简称"叶菲莫夫"），全篇统一用全名或统一用简称，禁止混用
   - 不确定是否同一人时，优先合并为同一名字，不要创建近似实体
   - 关系提取时引用的实体名，必须和实体列表里的名字逐字一致（否则关系会被丢弃）
3. 【叙事视角词不是角色名-极其重要】
   - 第一人称小说中，"我/叙述者/旁白"指主角本人：
     文中出现主角名字时，统一用真名（如"涅朵奇卡"），禁止命名为"叙述者"或"我"
     全文找不到主角名字时，命名为"主角"
   - "作者""作家""旁白""叙述者"等叙事视角词不是角色，不要提取为实体
   - 第三人称小说正常按角色名提取，不受此条影响
4. 【本名优先，称谓即名字-极其重要】
   - 角色有本名必须用本名作为实体名（如"涅朵奇卡""叶戈尔.叶菲莫夫"）
   - 角色没有本名、文中只用称谓称呼（如"妈妈""地主""伯爵""继父""乐队长"）--
     直接用该称谓作为实体名，不要在称谓后加限定（禁止"涅朵奇卡的妈妈"这种，
     就叫"妈妈"；全文只有一个妈妈时尤其如此）
   - 禁止用"主角""叙述者"等泛化视角词代替称谓
5. 【关系目标必须真实-极其重要】
   - 关系的 source/target 必须是指向实体列表中的真实实体，禁止把修饰语/定语当实体
   - 只有真正的场景地点（小说中反复出现的空间）才提取为 Location 实体

## 事件提取规则（极其重要）
1. 【主角的反复行为要每次都抽】如果主角有贯穿全书的反复行为（如反复卖血、反复做梦、反复远行），
   每一次发生都要作为独立事件提取，事件名写明是第几次/为何发生（如"许三观为娶亲首次卖血"）
2. 【关键转折才提】事件必须是推动剧情的转折点（角色命运改变、冲突爆发/解决、秘密揭露），
   日常琐事（吃饭、走路、闲聊）不提取，除非它承载了伏笔或冲突
3. 事件名要具体，写清"谁+做了什么+为什么"，禁止笼统的"冲突""对话""相遇"

## 伏笔规则
- pending（已埋）：刚在本章首次埋下，尚未有任何回应
- paid_off（已收）：之前埋下的伏笔在本章被明确回应/揭晓
- dropped（已废弃）：该伏笔线索已明确被作者抛弃或不再成立
- 如果一条伏笔在前几章是 pending，但本章给出了回应，必须将其 status 改为 paid_off 并说明回应的内容
- 如果一条伏笔在前几章是 pending，本章继续铺垫但未揭晓，保持 pending 并更新 content 补充新的铺垫细节

## 总原则
宁可少而精，不要多而杂。只提取对理解人物关系和剧情走向有价值的实体，关系同理。
"""
