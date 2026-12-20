"""Run complete unseen sources through extraction/validation/name resolution.

Facts stay in audit files. Provider usage uses the existing ledger. Context is
built only from this run's preceding facts, never later author chapters.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


async def run(output: Path, phase: str, corpus: str):
    import app.models
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from app.core.database import SessionLocal
    from shared.models.llm_endpoint import LLMEndpoint
    from app.services.usage_tracker import usage_purpose
    from src.db.main_app_bridge import _endpoint_dict
    from src.infra.llm_client import _construct
    from src.infra.context_budget import detect_and_update_context_window
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    from src.extraction.fact_validator import FactValidator
    from src.extraction.name_resolver import NameResolver
    from src.extraction.context_summary_builder import ContextSummaryBuilder
    from src.extraction.diagnostics import recording, record
    from src.services.foreshadowing_service import _project_foreshadowing

    await detect_and_update_context_window()
    samples = json.loads((output / corpus).read_text())
    folder = output / phase
    folder.mkdir(exist_ok=True)
    files = [*BACKEND.joinpath('app').rglob('*.py'), *BACKEND.joinpath('shared').rglob('*.py'),
             *BACKEND.joinpath('analysis_engine/src').rglob('*.py'),
             *BACKEND.joinpath('analysis_engine/src/extraction/prompts').rglob('*.txt')]
    code_manifest = {str(path.relative_to(BACKEND)): hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in sorted(files)}
    code_sha = hashlib.sha256(json.dumps(code_manifest, sort_keys=True).encode()).hexdigest()
    manifest_path = folder / 'code-manifest.json'
    if manifest_path.exists():
        assert json.loads(manifest_path.read_text()) == code_manifest, 'Do not mix source versions in one audit phase'
    else:
        manifest_path.write_text(json.dumps(code_manifest, indent=2))
    preceding: dict[str, list] = {}
    texts: dict[str, dict] = {}
    resolver: dict[str, NameResolver] = {}
    builder = ContextSummaryBuilder()
    from src.models.chapter_fact import ChapterFact

    for sample in samples:
        sid = str(sample['story_id'])
        target = folder / (sample['id'] + '.json')
        facts = preceding.setdefault(sid, [])
        book_texts = texts.setdefault(sid, {})
        names = resolver.setdefault(sid, NameResolver())
        if target.exists():
            saved = json.loads(target.read_text())
            if saved.get('fact'):
                old = ChapterFact.model_validate(saved['fact'])
                facts.append(old)
                names.accumulate_from_chapter(old)
                book_texts[sample['chapter']] = sample['body']
            continue
        assert hashlib.sha256(sample['body'].encode()).hexdigest() == sample['sha256']
        projected, _ = _project_foreshadowing(sid, facts, book_texts)
        context = '\n\n'.join(filter(None, (
            builder._build_character_roster_section(facts),
            builder._build_foreshadowing_ledger_section(facts, verified=projected),
        )))
        with SessionLocal() as db:
            endpoint = db.get(LLMEndpoint, 18)
            if endpoint is None:
                raise RuntimeError('Saved audit endpoint 18 missing')
            client = _construct(_endpoint_dict(endpoint, 'text'), 0)
        extractor = ChapterFactExtractor(client)
        started = time.monotonic()
        print('START', sample['id'], sample['book'], len(sample['body']), flush=True)
        result = {'sample_id': sample['id'], 'source_sha256': sample['sha256'],
                  'source_code_sha256': code_sha,
                  'schema_sha256': hashlib.sha256(json.dumps(extractor._schema, sort_keys=True).encode()).hexdigest(),
                  'context_sha256': hashlib.sha256(context.encode()).hexdigest(),
                  'context_scope': 'only validated earlier samples from this run',
                  'endpoint_id': 18, 'model': client.model,
                  'verification_boundary': 'full extraction + validator + name resolver; no author fact or text write'}
        try:
            with usage_purpose('audit_root_holdout'):
                fact, usage, meta = await extractor.extract(sid, sample['chapter'], sample['body'], context)
            with recording(meta.trace):
                record('validator.input', fact)
                fact = FactValidator().validate(fact)
                record('validator.output', fact)
                fact = names.resolve(fact)
                record('name_resolver.output', fact)
            fact.source_digest = sample['sha256']
            result.update(fact=fact.model_dump(), usage=asdict(usage), trace=meta.trace,
                          segment_count=meta.segment_count)
            facts.append(fact)
            book_texts[sample['chapter']] = sample['body']
            names.accumulate_from_chapter(fact)
        except Exception as error:
            result['error_type'] = type(error).__name__
        result['seconds'] = round(time.monotonic() - started, 2)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print('DONE', sample['id'], result['seconds'], result.get('error_type', ''), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--phase', default='holdout-v1')
    parser.add_argument('--corpus', default='holdout-corpus.json')
    args = parser.parse_args()
    asyncio.run(run(args.output, args.phase, args.corpus))
