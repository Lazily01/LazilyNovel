"""Source-local identities cannot revive through automatic alias unions."""
import hashlib

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable
ensure_analysis_engine_importable()
from src.extraction.participant_review import review_participants
from src.infra.llm_client import LlmUsage
from src.models.chapter_fact import ChapterFact
from src.services.alias_resolver import merge


async def automatic_aliases(monkeypatch, facts, dictionary=()):
    async def sources(*args, **kwargs):
        return list(dictionary), [{"fact_json": fact.model_dump()} for fact in facts], ""
    monkeypatch.setattr(merge, "_load_alias_sources", sources)
    return (await merge._build_merged("anonymous-alias-test", chapter_end=5))[0]


@pytest.mark.asyncio
async def test_fresh_unresolved_counterpart_clears_primary_false_alias_before_real_merge(monkeypatch):
    body = "陈末站在镜前。\n镜像独立开口说话，身份仍未确定。\n陈末也叫阿末。"
    fact = ChapterFact(novel_id="anonymous-alias-test", chapter_id=2,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        characters=[{"name": "陈末", "new_aliases": ["镜像", "阿末"]}],
        present_characters=["陈末"])

    class Client:
        calls = 0
        async def generate(self, **kwargs):
            self.calls += 1
            import json
            payload = json.loads(kwargs["prompt"])
            if "claims" in payload:
                return {"decisions": [{"id": claim["id"], "verdict": "rejected", "support_line": 2,
                    "reason": "原文身份仍未确定，不能把独立镜像认作陈末", "category": "single_actor", "same_entity":False}
                    for claim in payload["claims"]]}, LlmUsage()
            if self.calls == 1:
                return {"participants": [{"reference": "陈末", "evidence_line": 1},
                                         {"reference": "镜像", "evidence_line": 2}]}, LlmUsage()
            return {"decisions": [
                {"id": 0, "narrative_frame": "current", "participation": "visible", "identity_kind": "named",
                 "support_line": 1, "existing_candidate": 0, "same_identity": True, "reason": "实名本人在镜前"},
                {"id": 1, "narrative_frame": "current", "participation": "communicating", "identity_kind": "unresolved",
                 "support_line": 2, "existing_candidate": 0, "same_identity": True, "reason": "只有外貌相同，未确认身份"},
            ]}, LlmUsage()

    from src.extraction.diagnostics import new_trace, recording
    trace = new_trace("anonymous-alias-test", 2, body, "scripted")
    with recording(trace):
        result = await review_participants(fact, body, Client())
    assert result.complete
    assert fact.characters[0].new_aliases == ["阿末"]
    assert fact.local_participants[0].name == "镜像（第2章未实名）"
    aliases = await automatic_aliases(monkeypatch, [fact])
    assert "镜像" not in aliases and "镜像" not in aliases.values()
    assert aliases == {"阿末": "陈末"}
    assert any(row.get("stage") == "participant.local_alias_separated" for row in trace["stages"])


@pytest.mark.asyncio
async def test_old_false_alias_cannot_merge_scoped_roles_from_later_source(monkeypatch):
    old = ChapterFact(novel_id="anonymous-alias-test", chapter_id=1,
        characters=[{"name": "陈末", "new_aliases": ["镜像"]},
                    {"name": "女眷", "new_aliases": ["林悦"]}])
    current = ChapterFact(novel_id="anonymous-alias-test", chapter_id=2,
        characters=[{"name": "陈末"}, {"name": "林悦"}],
        local_participants=[{"name": "镜像（第2章未实名）"}, {"name": "女眷（第2章未实名）"}])
    later = ChapterFact(novel_id="anonymous-alias-test", chapter_id=3,
        local_participants=[{"name": "女眷（第3章未实名）"}])
    previous = [value.model_dump() for value in (old, current, later)]
    aliases = await automatic_aliases(monkeypatch, [old, current, later])
    assert aliases == {}
    # The read projection does not destroy paid old candidates or author data.
    assert [value.model_dump() for value in (old, current, later)] == previous


@pytest.mark.asyncio
async def test_global_prescan_cannot_reintroduce_a_source_local_identity(monkeypatch):
    fact = ChapterFact(novel_id="anonymous-alias-test", chapter_id=2,
        characters=[{"name": "陈末", "new_aliases": ["阿末"]}],
        local_participants=[{"name": "镜像（第2章未实名）"}])
    dictionary = [
        {"name": "镜像", "frequency": 100, "aliases": ["陈末"], "entity_type": "person"},
        {"name": "陈末", "frequency": 10, "aliases": ["镜像", "阿末", None], "entity_type": "person"},
    ]
    aliases = await automatic_aliases(monkeypatch, [fact], dictionary)
    assert aliases == {"阿末": "陈末"}


@pytest.mark.asyncio
async def test_global_identity_prior_cannot_override_source_local_scope(monkeypatch):
    from src.services import person_knowledge_prior

    fact = ChapterFact(novel_id="anonymous-alias-test", chapter_id=2,
        characters=[{"name": "陈末"}], local_participants=[{"name": "镜像（第2章未实名）"}])
    monkeypatch.setattr(person_knowledge_prior, "get_person_priors", lambda title: [["陈末", "镜像"]])
    assert await automatic_aliases(monkeypatch, [fact]) == {}


@pytest.mark.asyncio
async def test_source_local_coreference_aliases_also_block_old_automatic_named_aliases(monkeypatch):
    old = ChapterFact(novel_id="anonymous-alias-test", chapter_id=1,
        characters=[{"name": "林悦", "new_aliases": ["影子"]}])
    current = ChapterFact(novel_id="anonymous-alias-test", chapter_id=2,
        local_participants=[{"name": "镜像（第2章未实名）", "new_aliases": ["影子"]}])
    assert await automatic_aliases(monkeypatch, [old, current]) == {}


@pytest.mark.asyncio
async def test_explicit_stable_alias_and_author_override_still_win(monkeypatch):
    from src.db import entity_override_store
    from src.services.alias_resolver import cache, map_builder

    named = ChapterFact(novel_id="anonymous-alias-test", chapter_id=1,
        characters=[{"name": "林悦", "new_aliases": ["林小悦"]}])
    current = ChapterFact(novel_id="anonymous-alias-test", chapter_id=2,
        local_participants=[{"name": "镜像（第2章未实名）"}])
    assert await automatic_aliases(monkeypatch, [named, current]) == {"林小悦": "林悦"}

    async def no_cleaning(novel_id, aliases, **kwargs):
        return aliases

    author_records = [{"override_type": "alias_merge", "override_json": {
        "canonical": "林悦", "members": ["林小悦", "镜像"],
    }}]
    async def overrides(*args, **kwargs):
        return author_records

    monkeypatch.setattr(map_builder, "_remove_cross_character_aliases", no_cleaning)
    monkeypatch.setattr(entity_override_store, "load_overrides", overrides)
    cache.invalidate_alias_cache("anonymous-alias-test")
    try:
        aliases = await map_builder.build_alias_map("anonymous-alias-test", chapter_end=2)
        assert aliases == {"林小悦": "林悦", "镜像": "林悦"}
        assert author_records[0]["override_json"]["members"] == ["林小悦", "镜像"]
    finally:
        cache.invalidate_alias_cache("anonymous-alias-test")
