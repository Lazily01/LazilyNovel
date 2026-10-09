"""Replay source-support review or full extraction on complete saved audit chapters."""
from __future__ import annotations
import argparse
import asyncio
from collections import Counter
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
import time

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


async def run(args):
    import app.models
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from app.core.database import SessionLocal
    from app.services.usage_tracker import usage_purpose
    from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
    from src.db.main_app_bridge import _endpoint_dict
    from src.infra.llm_client import _construct
    from src.models.chapter_fact import ChapterFact
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    from src.extraction.fact_validator import FactValidator
    from src.extraction.name_resolver import NameResolver
    from src.extraction.diagnostics import new_trace, recording, record
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, review_complete, project_semantic_fact
    from src.extraction.chapter_grounding import review_chapter_grounding
    samples = json.loads(args.corpus.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    paths = [BACKEND/'analysis_engine/src/models/chapter_fact.py',
             BACKEND/'analysis_engine/src/extraction/semantic_review.py',
             BACKEND/'analysis_engine/src/extraction/diagnostics.py',
             BACKEND/'analysis_engine/src/infra/openai_client.py',
             BACKEND/'analysis_engine/src/extraction/chapter_grounding.py',
             BACKEND/'analysis_engine/src/extraction/participant_review.py',
             BACKEND/'analysis_engine/src/extraction/event_review.py',
             BACKEND/'analysis_engine/src/extraction/scene_context_review.py',
             BACKEND/'analysis_engine/src/extraction/local_participants.py',
             BACKEND/'shared/memory_time.py', BACKEND/'shared/chinese_numbers.py',
             BACKEND/'shared/plain_text.py', BACKEND/'analysis_engine/src/db/main_app_bridge.py']
    # Full extraction also depends on parser, validator, resolver and prompt
    # files. Freeze those inputs, not just the final review helpers.
    for folder in (BACKEND/'analysis_engine/src/extraction',
                   BACKEND/'analysis_engine/src/models',
                   BACKEND/'analysis_engine/src/infra'):
        paths.extend(p for p in folder.rglob('*')
                     if p.is_file() and p.suffix in {'.py', '.md', '.txt', '.json', '.j2'})
    manifest = {str(p.relative_to(BACKEND)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(set(paths))}
    (args.output/'review-code-manifest.json').write_text(json.dumps(manifest, indent=2))
    for sample in samples:
        assert all(hashlib.sha256((BACKEND/p).read_bytes()).hexdigest() == h for p,h in manifest.items()), 'Review source changed before next sample'
        target = args.output/(sample['id']+'.json')
        if target.exists():
            continue
        assert hashlib.sha256(sample['body'].encode()).hexdigest() == sample['sha256']
        with SessionLocal() as db:
            endpoint = db.get(LLMEndpoint, args.endpoint_id)
            if endpoint is None or endpoint.kind != LLMEndpointKind.text:
                raise ValueError("Audit endpoint must be a saved text model")
            client = _construct(_endpoint_dict(endpoint, 'text'), 0)
        trace = new_trace(str(sample['story_id']), sample['chapter'], sample['body'], client.model)
        started = time.monotonic()
        print('START', sample['id'], 'review-only' if args.fact_dir else 'full-extraction', flush=True)
        usage = None
        with usage_purpose('audit_memory_trust'):
            if args.fact_dir:
                saved = json.loads((args.fact_dir/target.name).read_text())
                data = saved['fact']
                if saved.get('paid_original_input') is True:
                    assert saved.get('source_sha256') == sample['sha256']
                    assert isinstance(saved.get('original_paid_file'), str)
                elif 4 <= data.get('memory_contract_version', 0) < MEMORY_CONTRACT_VERSION:
                    previous_trace = saved.get('trace') or {}
                    assert previous_trace.get('source_sha256') == sample['sha256']
                    original = next((entry.get('data') for entry in previous_trace.get('stages', [])
                                     if entry.get('stage') == 'source_grounding.input'
                                     and isinstance(entry.get('data'), dict)), None)
                    assert original is not None, 'Old folded candidate has no paid pre-review snapshot'
                    data = original
                fact = ChapterFact.model_validate(data)
            else:
                extractor = ChapterFactExtractor(client)
                fact, usage, meta = await extractor.extract(str(sample['story_id']), sample['chapter'], sample['body'], '')
                trace = meta.trace
                with recording(trace):
                    record('validator.input', fact)
                    fact = FactValidator().validate(fact)
                    record('validator.output', fact)
                    fact = NameResolver().resolve(fact)
                    record('name_resolver.output', fact)
            before = fact.model_dump()
            with recording(trace):
                extra = await review_chapter_grounding(fact, sample['body'], client)
            if usage:
                extra.prompt_tokens += usage.prompt_tokens
                extra.completion_tokens += usage.completion_tokens
                extra.total_tokens += usage.total_tokens
        fact.source_digest = sample['sha256']
        result = {'sample_id':sample['id'],'source_sha256':sample['sha256'],
            'mode':'review-only replay' if args.fact_dir else 'complete-source full extraction',
            'boundary':f'audit files only; no author text/fact write; model endpoint{args.endpoint_id}',
            'endpoint_id':args.endpoint_id,
            'code_manifest':manifest,'fact_before':before,'fact':fact.model_dump(),
            'consumed_fact':project_semantic_fact(fact).model_dump(),
            'review_complete':review_complete(fact),'verdicts':dict(Counter(r.verdict for r in fact.semantic_reviews or [])),
            'usage':asdict(extra),'trace':trace,'seconds':round(time.monotonic()-started,2)}
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print('DONE',sample['id'],result['review_complete'],result['verdicts'],result['seconds'],flush=True)
    assert all(hashlib.sha256((BACKEND/p).read_bytes()).hexdigest()==h for p,h in manifest.items()), 'Review source changed during phase'


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--corpus',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--fact-dir',type=Path)
    parser.add_argument('--endpoint-id',type=int,default=18)
    asyncio.run(run(parser.parse_args()))
