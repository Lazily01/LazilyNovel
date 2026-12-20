from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from collections import Counter
from src.models.entity_dict import EntityDictEntry
from ._patterns import _DIALOGUE_VERB_SUFFIX, _NON_ENTITY_EDGE_CHARS, _STOPWORDS
from src.services.alias_resolver.safety import _alias_safety_level
import logging
logger = logging.getLogger("src.extraction/entity_pre_scanner")
class MergeMixin:
    def _merge_candidates(
        self,
        word_freq: Counter,
        ngram_freq: Counter,
        dialogue_names: Counter,
        title_words: Counter,
        naming_names: Counter,
        suffix_types: dict[str, str],
        full_text: str,
    ) -> list[EntityDictEntry]:
        """Merge all sources into a deduplicated candidate list."""
        # Clean dialogue verb suffixes: "宋江道" -> redirect freq to "宋江"
        for source in (word_freq, ngram_freq):
            to_redirect: list[tuple[str, str, int]] = []
            for name, freq in list(source.items()):
                m = _DIALOGUE_VERB_SUFFIX.match(name)
                if m:
                    clean_name = m.group(1)
                    to_redirect.append((name, clean_name, freq))
            for dirty, clean, freq in to_redirect:
                del source[dirty]
                source[clean] = source.get(clean, 0) + freq

        # Deduplicate n-grams: remove substrings, then only keep n-grams NOT in jieba
        # (the whole point of n-grams is to catch words jieba missed)
        jieba_names = set(word_freq.keys())
        deduped_ngrams = self._dedup_ngrams(ngram_freq, jieba_names)
        # Only keep n-grams that jieba didn't find (supplementary role)
        ngram_only = Counter({
            gram: freq for gram, freq in deduped_ngrams.items()
            if gram not in jieba_names
        })

        # Collect all unique names
        all_names: set[str] = set()
        all_names.update(word_freq.keys())
        all_names.update(ngram_only.keys())
        all_names.update(dialogue_names.keys())
        all_names.update(title_words.keys())
        all_names.update(naming_names.keys())

        # ── Upgrade numeric-prefix names ──
        # jieba often splits "二愣子" into "二"+"愣子", "三太子" into "三"+"太子".
        # When both "X" and "数X" exist, the full form is the correct entity name.
        # Remove the short form and transfer its frequency to the long form.
        short_to_remove: set[str] = set()
        for name in list(all_names):
            if len(name) >= 3 and name[0] in self._NUM_PREFIXES:
                short_form = name[1:]
                if short_form in all_names and short_form not in short_to_remove:
                    # Verify: long form should have meaningful frequency
                    long_freq = max(
                        word_freq.get(name, 0), ngram_only.get(name, 0),
                        dialogue_names.get(name, 0), title_words.get(name, 0),
                        naming_names.get(name, 0),
                    )
                    if long_freq >= 3:
                        short_to_remove.add(short_form)
                        # Transfer frequency from short sources to long form
                        for source in (word_freq, ngram_only, dialogue_names, title_words, naming_names):
                            if short_form in source:
                                source[name] = source.get(name, 0) + source.pop(short_form)
                        logger.debug(
                            "Numeric-prefix upgrade: '%s' → '%s'", short_form, name,
                        )
        all_names -= short_to_remove

        # Dynamic minimum frequency based on text length
        text_len = len(full_text)
        if text_len > 1_000_000:
            min_freq = 10
        elif text_len > 200_000:
            min_freq = 5
        else:
            min_freq = 3

        def _raw_freq(n: str) -> int:
            return max(
                word_freq.get(n, 0),
                ngram_only.get(n, 0),
                dialogue_names.get(n, 0),
                title_words.get(n, 0),
                naming_names.get(n, 0),
            )

        pre_freqs = {n: _raw_freq(n) for n in all_names}
        # 过滤破碎 n-gram 切片与对话动词误切前缀（如 "周野没"←"周野"+"没说话"、"控室"←"监控室"、"像头"←"摄像头"）
        fragment_noise: set[str] = set()
        for name in all_names:
            if name in naming_names or len(name) < 2:
                continue
            f_self = pre_freqs.get(name, 0)
            # 1) 姓名后误黏否定/体貌字：如 "周野没"（当 "周野" 存在且频次更高）
            if name[-1] in "没不别也很着了过" and name[:-1] in all_names and pre_freqs.get(name[:-1], 0) >= f_self:
                fragment_noise.add(name)
                continue
            # 2) 实体词尾黏连方位/场所字：如 "录像里" / "车厢里" / "监控台前"
            if (
                len(name) >= 3
                and name[-1] in "里中上前下后内外边"
                and (name[:-1] in word_freq or name[:-1] in dialogue_names or name[:-1] in naming_names)
            ):
                fragment_noise.add(name)
                continue
            # 3) 残片收敛：
            #    - 纯 n-gram 残片：是更长有效词的真子串且无独立来源（如 控室⊂监控室、灰衣⊂灰衣人）
            #    - 即使 jieba 误切出了词尾残片（如 把"灰衣人"切成"灰"+"衣人"），若文本中几乎所有出现都嵌在更长完整词中，也视为残片
            is_ngram_only = (
                name not in word_freq
                and name not in title_words
                and name not in dialogue_names
                and name not in naming_names
            )
            occ_self = full_text.count(name) if name not in title_words else 0
            for longer in all_names:
                if len(longer) > len(name) and name in longer:
                    if longer[0] in _NON_ENTITY_EDGE_CHARS or longer[-1] in _NON_ENTITY_EDGE_CHARS or longer[-1] in "说问道喊叫笑看听来去走站坐":
                        continue
                    if is_ngram_only and pre_freqs.get(longer, 0) >= max(2, int(f_self * 0.6)):
                        fragment_noise.add(name)
                        break
                    if (
                        occ_self > 0
                        and name not in dialogue_names
                        and full_text.count(longer) >= max(2, int(occ_self * 0.9))
                    ):
                        fragment_noise.add(name)
                        break
        all_names -= fragment_noise

        # Build entries
        entries: dict[str, EntityDictEntry] = {}
        for name in all_names:
            if name in _STOPWORDS or "的" in name:
                continue
            if name[0] in _NON_ENTITY_EDGE_CHARS or name[-1] in _NON_ENTITY_EDGE_CHARS:
                continue

            # Merge frequency from all sources (take max between jieba and ngram)
            freq = max(word_freq.get(name, 0), ngram_only.get(name, 0))
            # Add dialogue, title, and naming counts to boost signal
            freq = max(freq, dialogue_names.get(name, 0), title_words.get(name, 0),
                       naming_names.get(name, 0))

            # High-confidence sources (dialogue, title, naming) use lower threshold
            is_high_signal = name in dialogue_names or name in title_words or name in naming_names
            threshold = max(2, min_freq // 2) if is_high_signal else min_freq
            if freq < threshold:
                continue

            safety = _alias_safety_level(name)
            # Determine best source (priority: naming > dialogue > title > suffix > freq)
            if name in naming_names:
                source = "naming"
                confidence = "high"
            elif name in dialogue_names and safety >= 2:
                source = "dialogue"
                confidence = "high"
            elif name in dialogue_names:
                source = "dialogue"
                confidence = "low"
            elif name in title_words:
                source = "title"
                confidence = "high"
            elif name in suffix_types:
                source = "suffix"
                confidence = "medium"
            elif name in word_freq:
                source = "freq"
                confidence = "medium" if word_freq[name] >= 10 else "low"
            else:
                source = "ngram"
                confidence = "low"

            # Entity type from suffix or default
            entity_type = suffix_types.get(name, "unknown")
            # Naming-pattern & safe dialogue names are persons; generic dialogue nouns wait for LLM classification
            if (name in naming_names or (name in dialogue_names and safety >= 2)) and entity_type == "unknown":
                entity_type = "person"

            # Extract sample context
            sample_context = self._extract_sample_context(name, full_text)

            entries[name] = EntityDictEntry(
                name=name,
                entity_type=entity_type,
                frequency=freq,
                confidence=confidence,
                aliases=[],
                source=source,
                sample_context=sample_context,
            )

        # Sort by frequency descending, cap at 500 candidates.
        # Naming-pattern matches (叫作X/名叫X) are always included: they are
        # explicitly introduced character names — the highest-quality signal —
        # and there are typically very few (< 30).
        sorted_entries = sorted(entries.values(), key=lambda e: e.frequency, reverse=True)
        top_entries = sorted_entries[:500]
        included = {e.name for e in top_entries}
        for entry in sorted_entries[500:]:
            if entry.name in naming_names and entry.name not in included:
                top_entries.append(entry)
        return top_entries
