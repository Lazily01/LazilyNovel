import hashlib
import pytest
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION

from app.services.memory_upgrade import classify_memory
from app.core.analysis_engine import ensure_analysis_engine_importable
ensure_analysis_engine_importable()
from src.models.chapter_fact import ChapterFact


def test_version_status_never_calls_old_shape_current_or_wrong_source_verified():
    digest = "a" * 64
    assert classify_memory(None, digest) == "missing"
    assert classify_memory({"chapter_id": 1, "novel_id": "1"}, digest) == "legacy"
    data = ChapterFact(chapter_id=1, novel_id="1", source_digest=digest,
                       memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True, semantic_reviews=[]).model_dump()
    assert classify_memory(data, digest) == "current"
    assert classify_memory(data, "b" * 64) == "source_changed"
    data["semantic_reviews"] = None
    assert classify_memory(data, digest) == "review_pending"


@pytest.mark.asyncio
async def test_upgrade_selects_only_needed_owned_chapters_and_does_not_charge_current_gaps(monkeypatch):
    from app.services import memory_upgrade
    from src.db import novel_store, chapter_store
    from src.services import analysis_service
    called = []

    async def plan(_sid):
        return {"chapters": [{"chapter_id": 10, "chapter_number": 1, "needs_upgrade": True},
            {"chapter_id": 20, "chapter_number": 2, "needs_upgrade": False},
            {"chapter_id": 30, "chapter_number": 3, "needs_upgrade": True}]}

    async def registered(*_args):
        return True

    async def chapters(*_args):
        return []

    class Service:
        async def start(self, *args, **kwargs):
            called.append((args, kwargs))
            return "upgrade-id"

    monkeypatch.setattr(memory_upgrade, "upgrade_plan", plan)
    monkeypatch.setattr(novel_store, "ensure_novel_row", registered)
    monkeypatch.setattr(chapter_store, "list_chapters", chapters)
    monkeypatch.setattr(analysis_service, "get_analysis_service", lambda: Service())
    result = await memory_upgrade.start_upgrade(1)
    assert result["chapters"] == [1, 3]
    assert called[0][1] == {"force": True, "target_chapters": [1, 3]}
    assert not (await memory_upgrade.start_upgrade(1, [20]))["started"]
    with pytest.raises(ValueError, match="不属于"):
        await memory_upgrade.start_upgrade(1, [999])
    assert len(called) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("chapter_meta", [
    {"id": 33, "analysis_status": "failed"},
    {"id": 33, "analysis_status": "pending", "error_type": "semantic_review"},
])
async def test_paid_candidate_retry_reuses_primary_only_when_source_and_context_match(monkeypatch, chapter_meta):
    from types import SimpleNamespace
    from src.services.analysis_service.pipeline import PipelineMixin
    from src.db import fact_revision_store
    from src.extraction.chapter_fact_extractor.types import ExtractionMeta
    from src.infra.llm_client import LlmUsage
    body, context = "完整正文", "前序人物与伏笔"
    digest = hashlib.sha256(body.encode()).hexdigest()
    snapshot = {"fact_json": ChapterFact(novel_id="1", chapter_id=3, source_digest=digest).model_dump(),
                "context_digest": hashlib.sha256(context.encode()).hexdigest(), "segment_count": 1}
    requests = []

    async def build(*_args, **_kwargs):
        return context

    async def candidate(*_args):
        return snapshot

    class Extractor:
        async def extract(self, **kwargs):
            requests.append(kwargs)
            return ChapterFact(novel_id="1", chapter_id=3), LlmUsage(), ExtractionMeta()

    pipeline = PipelineMixin()
    pipeline.context_builder = SimpleNamespace(build=build)
    pipeline.extractor = Extractor()
    monkeypatch.setattr(fact_revision_store, "get_candidate", candidate)
    result = await pipeline._prefetch_extract("1", 3, body, None, None,
        chapter_meta=chapter_meta)
    assert result[1].source_digest == digest and result[2].total_tokens == 0
    assert requests == []
    snapshot["context_digest"] = "different"
    await pipeline._prefetch_extract("1", 3, body, None, None,
        chapter_meta=chapter_meta)
    assert len(requests) == 1
