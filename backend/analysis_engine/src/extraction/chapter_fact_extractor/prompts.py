from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from pathlib import Path
_PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
_GENRE_CONTEXT: dict[str, str] = {
    "fantasy": "\n- **题材提示**：这是一部修仙/玄幻小说。仙人、妖兽、灵兽、魔尊等是常见角色类型，应当提取。宗门/圣地/家族势力进 org_events；洞府、秘境、仙界、魔界等是合法地点；功法/境界/丹药规则写入 new_concepts。\n",
    "wuxia": "\n- **题材提示**：这是一部武侠小说。大侠、掌门、帮主等可能是有名字的角色。帮派/门派/镖局进 org_events；总舵、分舵、密道等是合法地点；武学/阵法进 new_concepts。\n",
    "historical": "\n- **题材提示**：这是一部历史/古典小说。太尉、知府等官职后有姓氏时是角色名；名·字·号写入别名。朝廷机构/军队/世家进 org_events；衙门、宫殿、州县等是合法地点。\n",
    "realistic": "\n- **题材提示**：这是一部现实主义小说。队长、书记等无姓氏职务通常是泛称而非人名。工厂、医院、公社、学校、单位等在承担用工/管理/所属职责时应记录 org_events，作为物理空间时记录 locations；时代制度/政策/习俗写入 new_concepts。\n",
    "urban": "\n- **题材提示**：这是一部都市小说。注意区分真实人名和纯职务称呼；公司、集团、团队、医院、学校等机构在涉成员任职、雇佣或业务互动时应记录 org_events，不要全数只放 locations。\n",
    "mystery": "\n- **题材提示**：这是一部悬疑/推理小说。重点捕捉专案组、警局、车队、机构等 org_events，关键物证的来源/存放差异（item_events），未解动机/反常痕迹/时间线索（foreshadowing），并严格区分当前主叙事与回忆/转述层（narrative_frame）。若同一人物在揭晓前用化名行动，不要臆测合并。\n",
    "scifi": "\n- **题材提示**：这是一部科幻/星际/末世小说。科学理论、技术体系、飞船级数、纪元或社会法则写入 new_concepts；科研机构、舰队、财团、避难所势力进 org_events；行星、星域、空间站、基地进 locations 并保持层级准确。\n",
    "western_fantasy": "\n- **题材提示**：这是一部西幻/奇幻/译文风格小说。完整译名（如「克莱恩·莫雷蒂」「安纳金」）不得被截断，其常用简短名或尊称/代号在原文明确指向同一人时列入 new_aliases；教会、骑士团、家族、神秘结社进 org_events；魔药/序列/魔法体系与神灵禁忌写入 new_concepts。\n",
}
def _load_system_prompt() -> str:
    from src.extraction.prompt_registry import get_prompt
    return get_prompt("extraction_system")


def _load_vot_guide() -> str:
    """Load VoT spatial reasoning guide. Returns empty string if file missing."""
    from src.extraction.prompt_registry import get_prompt
    try:
        return get_prompt("vot_spatial_guide")
    except FileNotFoundError:
        return ""


def _load_examples() -> list[dict]:
    from src.extraction.prompt_registry import get_prompt_json
    return get_prompt_json("extraction_examples")


# Stable relation-type vocabulary shared by the extraction prompt (recommended
# list) AND the JSON schema enum. The enum is the hard constraint: the LLM must
# pick the closest word from this list instead of inventing ad-hoc types like
# "熟人与工作人员" or composite "主仆/医患". Kept generic — covers blood ties,
# intimacy, mentorship, social, hostility and caretaking across novel genres.
