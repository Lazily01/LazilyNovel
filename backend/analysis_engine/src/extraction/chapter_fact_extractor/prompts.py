from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from pathlib import Path
_PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
_GENRE_CONTEXT: dict[str, str] = {
    "fantasy": "\n- **题材提示**：这是一部修仙/奇幻小说。仙人、妖兽、灵兽、魔尊等是常见角色类型，应当提取。洞府、秘境、仙界、魔界等是合法地点。\n",
    "wuxia": "\n- **题材提示**：这是一部武侠小说。大侠、掌门、帮主等可能是有名字的角色。总舵、分舵、密道等是合法地点。\n",
    "historical": "\n- **题材提示**：这是一部历史/古典小说。太尉、知府等官职后有姓氏时是角色名。衙门、宫殿等是合法地点。\n",
    "realistic": "\n- **题材提示**：这是一部现实主义小说。队长、书记等通常是职务泛称而非人名。注意区分真实人名和职务称呼。\n",
    "urban": "\n- **题材提示**：这是一部都市小说。注意区分公司名、品牌名和地点名。\n",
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
