"""Opt-in, file-isolated extraction audit using the saved production text model.

prepare snapshots source chapters and existing facts without modifying novels.
run calls the real extractor, saves every provider result and final validated fact,
and never inserts extracted facts into the author's database. Usage is recorded by
the existing client. Output contains source text but never credentials.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
import urllib.request
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import app.models  # noqa: E402,F401
from app.core.analysis_engine import ensure_analysis_engine_importable  # noqa: E402

ensure_analysis_engine_importable()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


async def prepare(output: Path) -> None:
    from src.db.main_app_bridge import html_to_plain
    from src.extraction.context_summary_builder import ContextSummaryBuilder
    from app.core.database import SessionLocal
    from sqlalchemy import text

    # Literature, fantasy, suspense, urban suspense, the live example, romance.
    selected = {96: [1, 2, 3], 69: [1, 2, 3], 132: [1, 2, 3],
                101: [1, 2, 3], 134: [1, 2, 3], 116: [1]}
    stories = json.load(urllib.request.urlopen("http://127.0.0.1:8000/api/stories"))
    titles = {story["id"]: story["title"] for story in stories}
    samples = []
    builder = ContextSummaryBuilder()
    for story_id, numbers in selected.items():
        chapters = json.load(urllib.request.urlopen(
            f"http://127.0.0.1:8000/api/stories/{story_id}/chapters"))
        for chapter in chapters:
            number = chapter["chapter_number"]
            if number not in numbers:
                continue
            body = html_to_plain(chapter.get("novel_content") or "")
            if not body.strip():
                continue
            with SessionLocal() as db:
                existing = db.execute(text(
                    "SELECT f.fact_json, f.is_truncated, f.llm_model FROM analyzer_chapter_facts f "
                    "JOIN analyzer_chapters c ON c.id=f.chapter_id AND c.novel_id=f.novel_id "
                    "WHERE f.novel_id=:n AND c.chapter_num=:c"
                ), {"n": str(story_id), "c": number}).mappings().first()
            context = await builder.build(str(story_id), number)
            samples.append({"id": f"{story_id}-{number}", "story_id": story_id,
                            "book": titles[story_id], "chapter": number,
                            "chapter_db_id": chapter["id"], "title": chapter["title"],
                            "body": body, "sha256": hashlib.sha256(body.encode()).hexdigest(),
                            "context": context, "existing": dict(existing) if existing else None})
    write_json(output / "corpus.json", samples)
    print(json.dumps({"books": len(selected), "samples": len(samples),
                      "chapters": [{"id": s["id"], "book": s["book"], "chars": len(s["body"])}
                                   for s in samples]}, ensure_ascii=False), flush=True)


async def extend(output: Path) -> None:
    """Add complete local EPUB chapters and later-book chapters without replacing snapshots."""
    from app.services.ebook_parser import parse_ebook
    from src.db.main_app_bridge import html_to_plain
    from src.extraction.context_summary_builder import ContextSummaryBuilder

    corpus_path = output / "corpus.json"
    samples = json.loads(corpus_path.read_text())
    known = {sample["id"] for sample in samples}
    root = BACKEND.parents[1] / "小说文章"
    for slug, filename, numbers in (
        ("golden", "黄金时代.epub", [1, 3, 11]),
        ("netochka", "涅朵奇卡：一个女人的一生.epub", [1, 5]),
    ):
        path = next(root.rglob(filename))
        data = path.read_bytes()
        book = parse_ebook(data, ".epub")
        for number in numbers:
            identifier = f"root-{slug}-{number}"
            if identifier in known:
                continue
            chapter = book.chapters[number - 1]
            body = chapter["content"]
            samples.append({"id": identifier, "story_id": f"audit-root-{slug}",
                "book": filename.removesuffix(".epub"), "chapter": number,
                "chapter_db_id": None, "title": chapter["title"], "body": body,
                "sha256": hashlib.sha256(body.encode()).hexdigest(), "context": "",
                "source_path": str(path), "file_sha256": hashlib.sha256(data).hexdigest(),
                "existing": None})
    builder = ContextSummaryBuilder()
    for story_id, number in ((96, 29), (69, 25), (101, 30)):
        identifier = f"{story_id}-{number}"
        if identifier in known:
            continue
        chapters = json.load(urllib.request.urlopen(f"http://127.0.0.1:8000/api/stories/{story_id}/chapters"))
        chapter = next(c for c in chapters if c["chapter_number"] == number)
        body = html_to_plain(chapter.get("novel_content"))
        title = json.load(urllib.request.urlopen(f"http://127.0.0.1:8000/api/stories/{story_id}"))["title"]
        samples.append({"id": identifier, "story_id": story_id, "book": title,
            "chapter": number, "chapter_db_id": chapter["id"], "title": chapter["title"],
            "body": body, "sha256": hashlib.sha256(body.encode()).hexdigest(),
            "context": await builder.build(str(story_id), number), "existing": None})
    write_json(corpus_path, samples)
    print(json.dumps({"books": len({s['book'] for s in samples}), "samples": len(samples),
        "added": [{"id": s["id"], "chars": len(s["body"])} for s in samples if s["id"] not in known]}, ensure_ascii=False))


async def run(output: Path, phase: str, only: str, endpoint_id: int | None) -> None:
    from app.services.usage_tracker import usage_purpose
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    from src.extraction.fact_validator import FactValidator
    from src.infra.context_budget import detect_and_update_context_window
    from src.infra.llm_client import get_llm_client, _construct

    await detect_and_update_context_window()
    samples = json.loads((output / "corpus.json").read_text())
    if only:
        ids = set(only.split(","))
        samples = [sample for sample in samples if sample["id"] in ids]
    folder = output / phase
    folder.mkdir(parents=True, exist_ok=True)
    code_paths = [
        "analysis_engine/src/extraction/prompts/extraction_system.txt",
        "analysis_engine/src/models/chapter_fact.py",
        "analysis_engine/src/extraction/chapter_fact_extractor/schema.py",
        "analysis_engine/src/extraction/chapter_fact_extractor/extractor.py",
        "analysis_engine/src/extraction/chapter_fact_extractor/chunking.py",
        "analysis_engine/src/extraction/chapter_fact_extractor/source_evidence.py",
        "analysis_engine/src/extraction/post_validate.py",
        "analysis_engine/src/extraction/fact_validator/validator.py",
        "analysis_engine/src/extraction/fact_validator/characters.py",
        "analysis_engine/src/extraction/fact_validator/events.py",
        "analysis_engine/src/extraction/fact_validator/_functions.py",
        "analysis_engine/src/infra/openai_client.py",
    ]
    source_hashes = {p: hashlib.sha256((BACKEND / p).read_bytes()).hexdigest() for p in code_paths}
    # Sequential chapters per book keep costs and the causal context visible.
    # Each sample uses a fresh client to isolate instrumentation and settings.
    for sample in samples:
        target = folder / f"{sample['id']}.json"
        if target.exists():
            continue
        client = get_llm_client()
        if endpoint_id is not None:
            from app.core.database import SessionLocal
            from shared.models.llm_endpoint import LLMEndpoint
            from src.db.main_app_bridge import _endpoint_dict
            with SessionLocal() as db:
                ep = db.get(LLMEndpoint, endpoint_id)
                if not ep or ep.kind.value != "text":
                    raise ValueError("Audit endpoint must be an existing text model")
                client = _construct(_endpoint_dict(ep, "text"), 0)
        extractor = ChapterFactExtractor(client)
        original_generate = client.generate
        calls = []

        async def traced_generate(**kwargs):
            started = time.monotonic()
            call_metadata = {"system_sha256": hashlib.sha256(kwargs.get("system", "").encode()).hexdigest(),
                             "prompt_sha256": hashlib.sha256(kwargs.get("prompt", "").encode()).hexdigest(),
                             "requested_max_tokens": kwargs.get("max_tokens")}
            try:
                result, usage = await original_generate(**kwargs)
                calls.append({"seconds": round(time.monotonic() - started, 2),
                              **call_metadata, "usage": asdict(usage), "result": result})
                return result, usage
            except Exception as exc:
                calls.append({"seconds": round(time.monotonic() - started, 2),
                              **call_metadata, "error_type": type(exc).__name__})
                raise

        client.generate = traced_generate
        started = time.monotonic()
        print(f"START {phase} {sample['id']} {sample['book']} {len(sample['body'])} chars", flush=True)
        result = {"id": sample["id"], "model": client.model, "source_sha256": sample["sha256"],
                  "started_at": datetime.now(timezone.utc).isoformat(), "source_code_sha256": source_hashes,
                  "context_sha256": hashlib.sha256(sample["context"].encode()).hexdigest(),
                  "context_mode": "frozen source corpus context", "endpoint_id": endpoint_id,
                  "verification_boundary": "extractor + deterministic validation; no author database insertion"}
        try:
            with usage_purpose(f"audit_{phase[:24]}"):
                fact, usage, meta = await extractor.extract(
                    novel_id=str(sample["story_id"]), chapter_id=sample["chapter"],
                    chapter_text=sample["body"], context_summary=sample["context"],
                )
            result.update(fact=FactValidator().validate(fact).model_dump(),
                          usage=asdict(usage), meta=asdict(meta))
        except Exception as exc:
            result["error_type"] = type(exc).__name__
        finally:
            client.generate = original_generate
        result.update(seconds=round(time.monotonic() - started, 2), calls=calls)
        write_json(target, result)
        print(f"DONE {phase} {sample['id']} calls={len(calls)} seconds={result['seconds']} "
              f"error={result.get('error_type', '')}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "extend", "run"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--phase", default="baseline")
    parser.add_argument("--only", default="")
    parser.add_argument("--endpoint-id", type=int)
    args = parser.parse_args()
    asyncio.run(prepare(args.output) if args.mode == "prepare" else extend(args.output) if args.mode == "extend" else
                run(args.output, args.phase, args.only, args.endpoint_id))


if __name__ == "__main__":
    main()
