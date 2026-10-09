"""Apply explicit, sourced same-person declarations from a complete reread."""
from __future__ import annotations

from src.extraction.diagnostics import record
from src.extraction.name_references import apply_person_names
from .source_evidence import resolve_quote


def identity_schema():
    return {"type": "array", "items": {"type": "object", "properties": {
        "canonical": {"type": "string"}, "aliases": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "string"}, "evidence_line": {"type": ["integer", "null"]},
    }, "required": ["canonical", "aliases", "evidence", "evidence_line"]}}


def apply_identities(fact, updates, body):
    if not isinstance(updates, list):
        updates = []
    # An explicit narrator name declaration is stronger than hoping a model
    # remembers to emit the pronoun alias. Ignore dialogue when resolving the
    # first-person narrator, since each speaker can say "I".
    import re
    unquoted = re.sub(r'“[^”]*”|"[^"]*"', lambda match: " " * len(match[0]), body)
    declared = re.search(r"我的名字[，,:：\s]*(?:叫|是)?\s*([\u4e00-\u9fff·]{2,8})[，,。；;]", unquoted)
    if declared and any(value.name == "我" for value in fact.characters):
        named = declared[1]
        owners = [value.name for value in fact.characters if value.name == named or named in value.new_aliases]
        if len(owners) == 1 and owners[0] != "我":
            updates = [*updates, {"canonical": owners[0], "aliases": ["我"], "evidence": body[declared.start():declared.end()]}]
    names = {value.name for value in [*fact.characters, *fact.local_participants]}
    distinct = {frozenset((value.person_a, value.person_b)) for value in fact.relationships
                if value.person_a != value.person_b and value.evidence.strip()
                and value.relation_type not in {"自己", "自身", "别名", "化名", "同一人"}}
    mapping = {}
    for update in updates:
        if not isinstance(update, dict) or update.get("canonical") not in names or not isinstance(update.get("aliases"), list):
            continue
        quote = resolve_quote(body, update.get("evidence"), update.get("evidence_line"))
        if not quote:
            record("review.identity_rejected", canonical=update.get("canonical"), reason="identity_quote_not_in_source")
            continue
        canonical = update["canonical"]
        for alias in update["aliases"]:
            if alias not in names or alias == canonical or frozenset((alias, canonical)) in distinct:
                continue
            if alias in mapping and mapping[alias] != canonical:
                continue
            mapping[alias] = canonical
            record("review.identity_alias", alias=alias, canonical=canonical, evidence=quote)
    if not mapping:
        return
    # Also rename a qualified relative's anchor after the narrator's explicit
    # identity becomes known, rather than leaving I's father and Name's father.
    for name in names:
        for alias, canonical in list(mapping.items()):
            if name.startswith(alias + "的"):
                from src.extraction.fact_validator._functions import _is_generic_person
                candidate = canonical + name[len(alias):]
                if _is_generic_person(candidate, known_names=names) is None:
                    mapping[name] = candidate
    apply_person_names(fact, mapping)
    for value in fact.local_participants:
        value.name = mapping.get(value.name, value.name)
        for observation in value.attitudes or []:
            observation.target = mapping.get(observation.target, observation.target)
    # Once a local name is explicitly resolved to an existing stable person,
    # move its observations to that person and stop showing a duplicate row.
    stable = {value.name for value in fact.characters}
    resolved_local = [value for value in fact.local_participants if value.name in stable]
    fact.characters.extend(resolved_local)
    fact.local_participants = [value for value in fact.local_participants if value.name not in stable]
    # A narrator alias can turn two qualified parent names into the same
    # reference. Re-qualify bare kinship words with the now unique anchor.
    from src.extraction.post_validate import _qualify_kinship_names
    _qualify_kinship_names(fact, body)
    from src.extraction.fact_validator import FactValidator
    # This validation deduplicates even one fact after names were renamed;
    # the segment merger intentionally returns a single input unchanged.
    validator = FactValidator()
    fact.characters = validator._validate_characters(fact.characters)
    if fact.present_characters is not None:
        fact.present_characters = list(dict.fromkeys(fact.present_characters))
