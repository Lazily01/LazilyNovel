"""Replay only support checks on a provenance-verified completed source stage.

Audit files only. This is not a production upgrade and does not certify that
old domain protocols satisfy a new contract. Full-pipeline acceptance is separate.
"""
import argparse
import asyncio
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

import app.models  # noqa: F401
from app.core.analysis_engine import ensure_analysis_engine_importable
ensure_analysis_engine_importable()
from app.core.database import SessionLocal
from app.services.usage_tracker import usage_purpose
from shared.models.llm_endpoint import LLMEndpoint
from src.db.main_app_bridge import _endpoint_dict
from src.infra.llm_client import _construct
from src.models.chapter_fact import ChapterFact
from src.extraction.diagnostics import new_trace, recording
from src.extraction.semantic_review import review_source_support, review_complete, project_semantic_fact


async def run(args):
    args.output.mkdir(parents=True,exist_ok=True)
    backend=Path(__file__).resolve().parents[1]
    inputs={str(f.relative_to(backend)):hashlib.sha256(f.read_bytes()).hexdigest()
        for root in [backend/'analysis_engine/src/extraction',backend/'analysis_engine/src/models',backend/'analysis_engine/src/infra']
        for f in root.rglob('*')if f.is_file()and f.suffix in {'.py','.txt','.json','.j2','.md'}}
    for relative in ['shared/chinese_numbers.py','shared/memory_time.py']:
        inputs[relative]=hashlib.sha256((backend/relative).read_bytes()).hexdigest()
    args.output.joinpath('code-manifest.json').write_text(json.dumps(inputs,indent=2)+'\n')
    with SessionLocal() as db:
        client=_construct(_endpoint_dict(db.get(LLMEndpoint,18),'text'),0)
    for sample in json.loads(args.corpus.read_text()):
        assert all(hashlib.sha256((backend/f).read_bytes()).hexdigest()==sha for f,sha in inputs.items())
        target=args.output/(sample['id']+'.json')
        if target.exists():continue
        saved=json.loads(args.fact_dir.joinpath(target.name).read_text())
        digest=hashlib.sha256(sample['body'].encode()).hexdigest()
        assert saved['source_sha256']==sample['sha256']==digest
        fact=ChapterFact.model_validate(saved['fact'])
        assert fact.source_review_complete and fact.source_digest==digest
        # Do not reuse semantic proofs or silently call old-domain data a new
        # production protocol. This audit tests support-stage behavior only.
        fact.semantic_reviews=None
        trace=new_trace(fact.novel_id,fact.chapter_id,sample['body'],client.model)
        print('START',sample['id'],'semantic-only',flush=True)
        with usage_purpose('audit_memory_trust'),recording(trace):
            usage=await review_source_support(fact,sample['body'],client)
        result={'sample_id':sample['id'],'boundary':'semantic-stage audit only; original source-stage version not recertified; noauthorwrite',
            'source_sha256':digest,'original_paid_file':str(args.fact_dir/target.name),'code_manifest':inputs,
            'fact':fact.model_dump(),'consumed_fact':project_semantic_fact(fact).model_dump(),
            'review_complete':review_complete(fact),'trace':trace,'usage':asdict(usage)}
        target.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print('DONE',sample['id'],result['review_complete'],flush=True)
    assert all(hashlib.sha256((backend/f).read_bytes()).hexdigest()==sha for f,sha in inputs.items())


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--corpus',type=Path,required=True)
    parser.add_argument('--fact-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    asyncio.run(run(parser.parse_args()))
