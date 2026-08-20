"""ChapterFact extractor: sends chapter text to LLM and parses structured output."""

from .chunking import _SEGMENT_THRESHOLD_2, _SEGMENT_THRESHOLD_3, _merge_chapter_facts, _normalize_field_names, _split_chapter_text
from .extractor import ChapterFactExtractor
from .prompts import _GENRE_CONTEXT, _PROMPTS_DIR, _load_examples, _load_system_prompt, _load_vot_guide
from .schema import RELATION_TYPE_VOCABULARY, _build_extraction_schema
from .types import ExtractionError, ExtractionMeta
