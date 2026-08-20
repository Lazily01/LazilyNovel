from __future__ import annotations
from dataclasses import dataclass, field
@dataclass
class ExtractionMeta:
    """Quality metadata about the extraction process."""
    is_truncated: bool = False
    original_len: int = 0
    truncated_len: int = 0
    segment_count: int = 1


class ExtractionError(Exception):
    """Raised when chapter fact extraction fails after retries."""

