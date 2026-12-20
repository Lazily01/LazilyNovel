"""Entity dictionary entry model for pre-scan results."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from pydantic import BaseModel


class EntityDictEntry(BaseModel):
    name: str
    entity_type: str = "unknown"
    frequency: int = 0
    confidence: str = "medium"  # low / medium / high
    aliases: list[str] = []
    source: str  # freq / ngram / dialogue / title / suffix / llm
    sample_context: str | None = None
