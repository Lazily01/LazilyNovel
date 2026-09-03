from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import re
from collections import Counter
from src.models.entity_dict import EntityDictEntry
from ._patterns import _BARE_SPEAKER_PATTERN, _DIALOGUE_PATTERN, _NAMING_PATTERN, _SPEAKER_BEFORE_PATTERN, _STOPWORDS, _SUFFIX_RULES
class Phase1Mixin:
    def _phase1_scan(
        self,
        chapters: list[str],
        titles: list[str],
        full_text: str,
    ) -> list[EntityDictEntry]:
        """Run all Phase 1 statistical scans and merge candidates."""
        # 1a. jieba word frequency
        word_freq = self._scan_word_freq(full_text)

        # 1b. n-gram frequency
        ngram_freq = self._scan_ngrams(full_text)

        # 1c. Dialogue attribution
        dialogue_names = self._extract_dialogue_names(full_text)

        # 1d. Chapter title words
        title_words = self._extract_title_words(titles)

        # 1e. Naming introduction patterns (叫作/名叫/绰号...)
        naming_names = self._extract_naming_patterns(full_text)

        # 1f. Suffix pattern matching
        all_names = (
            set(word_freq.keys()) | set(ngram_freq.keys())
            | set(dialogue_names.keys()) | set(title_words.keys())
            | set(naming_names.keys())
        )
        suffix_types = self._match_suffix_patterns(all_names)

        # 1g. Merge all sources
        candidates = self._merge_candidates(
            word_freq, ngram_freq, dialogue_names, title_words,
            naming_names, suffix_types, full_text,
        )

        return candidates

    # Chinese numeral characters — used by _scan_word_freq for nickname recovery
    _NUM_PREFIXES = frozenset("一二三四五六七八九十")
    _NUMERAL_CHARS = frozenset("一二三四五六七八九十百千万亿零两")

    def _scan_word_freq(self, full_text: str) -> Counter:
        """jieba POS-tagged word frequency: keep nouns 2-8 chars.

        Caps input at 1M chars for performance. For longer novels, the first
        1M chars capture sufficient frequency distribution.
        """
        import jieba.posseg as pseg

        # Cap for performance: 1M chars ≈ 100 万字
        text = full_text[:1_000_000] if len(full_text) > 1_000_000 else full_text

        counter: Counter = Counter()
        for word, flag in pseg.cut(text):
            if len(word) < 2 or len(word) > 8:
                continue
            if word in _STOPWORDS:
                continue
            # nr=person name, ns=place, nz=proper noun, n=general noun
            if flag.startswith(("nr", "ns", "nz", "n")):
                counter[word] += 1
            # Numeric-prefix nickname recovery (3+ chars): jieba often
            # misclassifies nicknames like "二愣子"/"三太子" as verbs.
            # Keep them regardless of POS tag, as long as they are not
            # purely numeric words (一百, 三千万).
            elif (
                len(word) >= 3
                and word[0] in self._NUM_PREFIXES
                and not all(c in self._NUMERAL_CHARS for c in word)
            ):
                counter[word] += 1

        # If text was capped, extrapolate frequencies
        if len(full_text) > 1_000_000:
            ratio = len(full_text) / 1_000_000
            for word in counter:
                counter[word] = int(counter[word] * ratio)

        return counter

    def _scan_ngrams(
        self, full_text: str, min_n: int = 2, max_n: int = 4, min_freq: int = 5
    ) -> Counter:
        """Character-level n-gram frequency to catch words jieba missed.

        Optimized: splits text into CJK-only segments first, then scans
        segments rather than the entire raw text. Caps input at 500K chars.
        """
        # Cap text for performance (500K chars ≈ 50 万字, enough for patterns)
        text = full_text[:500_000] if len(full_text) > 500_000 else full_text

        # Split into pure-CJK segments (skip punctuation, whitespace, etc.)
        segments = re.findall(r'[\u4e00-\u9fff]{2,}', text)

        counter: Counter = Counter()
        for seg in segments:
            for n in range(min_n, min(max_n + 1, len(seg) + 1)):
                for i in range(len(seg) - n + 1):
                    gram = seg[i:i + n]
                    counter[gram] += 1

        # Filter low frequency and stopwords
        return Counter({
            gram: freq for gram, freq in counter.items()
            if freq >= min_freq and gram not in _STOPWORDS
        })

    def _extract_dialogue_names(self, full_text: str) -> Counter:
        """Extract speaker names from dialogue attribution patterns.

        Uses three patterns to cover classical, modern, and web novel styles.
        """
        counter: Counter = Counter()

        # Pattern 1: "..." X道 (classical)
        for m in _DIALOGUE_PATTERN.finditer(full_text):
            name = m.group(2).strip()
            if 2 <= len(name) <= 6 and name not in _STOPWORDS:
                counter[name] += 1

        # Pattern 2: X道："..." (modern with colon)
        for m in _SPEAKER_BEFORE_PATTERN.finditer(full_text):
            name = m.group(1).strip()
            if 2 <= len(name) <= 6 and name not in _STOPWORDS:
                counter[name] += 1

        # Pattern 3: X道/X说道 (bare, no quotes needed — catches web novels)
        for m in _BARE_SPEAKER_PATTERN.finditer(full_text):
            name = m.group(1).strip()
            if 2 <= len(name) <= 4 and name not in _STOPWORDS:
                counter[name] += 1

        return counter

    def _extract_title_words(self, titles: list[str]) -> Counter:
        """Extract meaningful words from chapter titles."""
        import jieba

        counter: Counter = Counter()
        for title in titles:
            # Remove common chapter prefixes like "第X章", "第X回"
            cleaned = re.sub(r'^第[一二三四五六七八九十百千万零\d]+[章回节卷篇][\s：:]*', '', title)
            cleaned = re.sub(r'^\d+[\s\.、：:]+', '', cleaned)
            if not cleaned:
                continue

            for word in jieba.cut(cleaned):
                if len(word) < 2 or len(word) > 6:
                    continue
                if word in _STOPWORDS:
                    continue
                # Keep Chinese words only
                if all('\u4e00' <= c <= '\u9fff' for c in word):
                    counter[word] += 1

        return counter

    def _extract_naming_patterns(self, full_text: str) -> Counter:
        """Extract names introduced via explicit naming patterns.

        Catches "叫作二愣子", "名叫韩立", "绰号行者" etc.  These are very
        high-confidence person name signals. Caps input at 2M chars (naming
        introductions cluster in the first portion of a novel).
        """
        text = full_text[:2_000_000] if len(full_text) > 2_000_000 else full_text
        counter: Counter = Counter()
        for m in _NAMING_PATTERN.finditer(text):
            name = m.group(1).strip()
            if name and name not in _STOPWORDS:
                counter[name] += 1
        return counter

    def _match_suffix_patterns(
        self, candidates: set[str]
    ) -> dict[str, str]:
        """Match suffix patterns to infer entity types.

        For single-char suffixes, the prefix must be >= 2 chars
        (e.g., "梁山泊" OK, "下山" rejected).
        """
        result: dict[str, str] = {}
        for name in candidates:
            if len(name) < 3:
                continue
            for entity_type, suffixes in _SUFFIX_RULES.items():
                for suffix in suffixes:
                    prefix_len = len(name) - len(suffix)
                    if prefix_len < 2:
                        continue
                    if name.endswith(suffix):
                        result[name] = entity_type
                        break
                if name in result:
                    break
        return result

    @staticmethod
    def _dedup_ngrams(ngram_freq: Counter, jieba_names: set[str]) -> Counter:
        """Remove n-grams that are substrings of known jieba words or longer n-grams.

        If "哈姆莱特" exists (jieba or ngram), remove "哈姆莱", "姆莱特", "哈姆", "莱特" etc.
        Optimized: only check longer words (3+ chars) and generate their substrings directly.
        """
        if not ngram_freq:
            return ngram_freq

        # Collect all longer words (3+ chars) from jieba and ngrams
        long_words = [w for w in (jieba_names | set(ngram_freq.keys())) if len(w) >= 3]

        substrings_to_remove: set[str] = set()
        for word in long_words:
            word_freq = max(ngram_freq.get(word, 0), 1)
            # Generate all substrings of this word
            for start in range(len(word)):
                for end in range(start + 2, len(word)):
                    sub = word[start:end]
                    if sub in ngram_freq and sub != word:
                        if ngram_freq[sub] <= word_freq * 1.2:
                            substrings_to_remove.add(sub)

        return Counter({
            gram: freq for gram, freq in ngram_freq.items()
            if gram not in substrings_to_remove
        })

    def _extract_sample_context(
        self, name: str, full_text: str, context_len: int = 25
    ) -> str | None:
        """Extract a sample context around the first occurrence of a name."""
        idx = full_text.find(name)
        if idx < 0:
            return None
        start = max(0, idx - context_len)
        end = min(len(full_text), idx + len(name) + context_len)
        snippet = full_text[start:end].replace("\n", " ").strip()
        return snippet

    # ------------------------------------------------------------------
    # Phase 2: LLM classification
    # ------------------------------------------------------------------
