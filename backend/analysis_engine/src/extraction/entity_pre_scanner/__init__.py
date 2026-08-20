"""Entity pre-scan: full-text statistical scanning + LLM classification.

Phase 1 (this module): CPU-only statistical scan using jieba, n-gram,
dialogue attribution, chapter titles, and suffix patterns.
Phase 2 (prescan_prompts.py + LLM call): LLM classification of candidates.
"""

from ._patterns import _BARE_SPEAKER_PATTERN, _DIALOGUE_PATTERN, _DIALOGUE_VERBS, _DIALOGUE_VERB_SUFFIX, _NAMING_PATTERN, _SPEAKER_BEFORE_PATTERN, _STOPWORDS, _SUFFIX_RULES
from .scanner import EntityPreScanner
