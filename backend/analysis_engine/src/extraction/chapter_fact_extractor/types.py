from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from dataclasses import dataclass
@dataclass
class ExtractionMeta:
    """Quality metadata about the extraction process."""
    is_truncated: bool = False
    original_len: int = 0
    truncated_len: int = 0
    segment_count: int = 1
    trace: dict | None = None
    context_digest: str = ""


class ExtractionError(Exception):
    """Raised when chapter fact extraction fails after retries."""
