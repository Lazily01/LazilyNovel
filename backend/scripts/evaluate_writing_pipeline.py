"""Live sequential writing against an isolated SQLite copy of acceptance books.

Only reads the running application's database. All manuscript writes, revisions,
run budgets and usage records go into --output/pipeline.sqlite3. Fact extraction
is disabled so analysis storage is never modified by this benchmark.
"""
from __future__ import annotations

import argparse
import asyncio
from copy import deepcopy
import hashlib
import json
import logging
from pathlib import Path
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine

from app import models
from app.core import database
from app.deps import get_text_config_for_task
from app.models.analysis_result import AnalysisResult
from app.models.craft_doc import CraftDoc
from app.models.prompt_template import PromptTemplate
from app.models.script_outline import ScriptOutline
from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools.textutils import _html_to_text, _leaf_texts
from app.services.conversation_tools.writing.tool_write import write_chapter
from app.services.outline_service import parse_outline
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User, UserRole


def values(row, *, exclude=()):
    return {c.name: deepcopy(getattr(row, c.name)) for c in row.__table__.columns if c.name not in exclude}


def manuscript_hash(db) -> str:
    rows = db.query(Chapter.id, Chapter.content_version, Chapter.novel_content).order_by(Chapter.id).all()
    return hashlib.sha256(json.dumps([tuple(r) for r in rows], ensure_ascii=False).encode()).hexdigest()


def save(path: Path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chapters", type=int, default=10)
    parser.add_argument("--forms", nargs="*", default=["short", "medium", "long", "script"])
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    db_path = args.output / "pipeline.sqlite3"
    if args.resume:
        if not db_path.is_file():
            raise RuntimeError("No existing isolated pipeline database to resume")
        args.output = args.output / f"resume-{int(time.time())}"
    args.output.mkdir(parents=True, exist_ok=True)
    source_paths = ["chapter_writer.py", "chapter_text.py", "chapter_quality_controller.py", "chapter_contract.py",
                    "script_writer.py", "script_quality.py", "conversation_tools/writing/modes.py",
                    "conversation_tools/writing/_guard.py"]
    services = Path(__file__).resolve().parents[1] / "app/services"
    save(args.output / "source-hashes.json", {p: hashlib.sha256((services / p).read_bytes()).hexdigest() for p in source_paths})
    draft_logger = logging.getLogger("app.services.chapter_writer")
    draft_logger.addHandler(logging.FileHandler(args.output / "draft-stages.log", encoding="utf-8"))
    draft_logger.setLevel(logging.INFO)
    draft_logger.propagate = False
    if db_path.exists() and not args.resume:
        raise RuntimeError("Choose a new output directory; existing evidence will not be overwritten")
    original_engine = database.SessionLocal.kw["bind"]
    sources = {"short": 172, "medium": 179, "long": 176, "script": 177}
    snapshots = []
    with database.SessionLocal() as db:
        cfg = get_text_config_for_task(db.get(User, 1), db, "write")
        original_hash = manuscript_hash(db)
        for form in args.forms:
            story = db.get(Story, sources[form])
            snapshot = {"form": form, "story": values(story), "rows": []}
            for model in (AnalysisResult, CraftDoc, ScriptOutline):
                for row in db.query(model).filter(model.story_id == story.id).all():
                    snapshot["rows"].append((model, values(row, exclude=("id",))))
            if story.style_template_id:
                snapshot["template"] = values(db.get(PromptTemplate, story.style_template_id))
            snapshots.append(snapshot)
    engine = create_engine(f"sqlite:///{db_path}")
    models.Base.metadata.create_all(engine)
    database.SessionLocal.configure(bind=engine)
    from app.services import revise_trace
    revise_trace._TRACE = args.output / "revise-trace.jsonl"
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from src.db import main_app_bridge
    # Keep credentials in memory while the manuscript/run stores use isolated SQLite.
    check_config = {"id": -1, "api_key": cfg.api_key, "model": cfg.model, "base_url": cfg.base_url,
                    "protocol": cfg.protocol, "thinking_budget": cfg.thinking_budget,
                    "max_output_tokens": cfg.max_output_tokens, "capabilities": cfg.capabilities}
    main_app_bridge.fetch_active_text_endpoint_sync = lambda: check_config

    async def active_text():
        return check_config

    main_app_bridge.fetch_active_text_endpoint = active_text
    with database.SessionLocal() as db:
        if args.resume:
            snapshots = [{"form": form, "story": values(db.get(Story, sources[form] + 100000))} for form in args.forms]
        else:
            db.add(User(id=1, username="isolated-writing-eval", password_hash="not-a-login", role=UserRole.admin))
            for item in snapshots:
                story_data = item["story"]
                original_id = story_data["id"]
                story_data["id"] = original_id + 100000
                story_data["title"] = "[稳定性验收] " + story_data["title"]
                db.add(Story(**story_data))
                if item.get("template") and not db.get(PromptTemplate, item["template"]["id"]):
                    db.add(PromptTemplate(**item["template"]))
                for model, row in item["rows"]:
                    row["story_id"] = story_data["id"]
                    db.add(model(**row))
            db.commit()
    semaphore = asyncio.Semaphore(2)

    async def run_book(item):
        form = item["form"]
        story = item["story"]
        chapter_count = min(args.chapters, len(_leaf_texts(parse_outline(story["plots"]))))
        if form == "script":
            with database.SessionLocal() as db:
                outline = db.query(ScriptOutline).filter_by(story_id=story["id"]).first()
                chapter_count = min(args.chapters, len(json.loads(outline.outline)["episodes"]))
        deps = _ConvDeps(story_id=story["id"], user_id=1, cfg=cfg, auto_sync=False,
                         user_message=f"请连写{chapter_count}章，按全书规划和选中的文风，每章按作品设置。",
                         turn_write_limit=chapter_count)
        ctx = SimpleNamespace(deps=deps)
        results = []
        async with semaphore:
            for n in range(1, chapter_count + 1):
                with database.SessionLocal() as db:
                    existing = db.query(Chapter).filter_by(story_id=story["id"], chapter_number=n).first()
                    if existing and (existing.novel_content or "").strip():
                        continue
                started = time.monotonic()
                result = {"form": form, "chapter": n, "story_id": story["id"]}
                try:
                    result["receipt"] = await write_chapter(ctx, n)
                    with database.SessionLocal() as db:
                        chapter = db.query(Chapter).filter_by(story_id=story["id"], chapter_number=n).first()
                        result.update(saved=bool(chapter and chapter.novel_content), words=chapter.word_count if chapter else 0)
                        text = _html_to_text(chapter.novel_content) if chapter else ""
                    (args.output / f"{form}-{n:02d}.txt").write_text(text, encoding="utf-8")
                except Exception as exc:
                    result.update(saved=False, error=f"{type(exc).__name__}: {exc}")
                    if n in deps.turn_retained_drafts:
                        (args.output / f"{form}-{n:02d}.rejected.txt").write_text(deps.turn_retained_drafts[n], encoding="utf-8")
                result["elapsed_s"] = round(time.monotonic() - started, 2)
                results.append(result)
                save(args.output / f"{form}-results.json", results)
                print(json.dumps({k: v for k, v in result.items() if k != "receipt"}, ensure_ascii=False), flush=True)
                if not result["saved"]:
                    break
        return {"form": form, "planned": chapter_count, "results": results}

    try:
        results = await asyncio.gather(*(run_book(s) for s in snapshots))
        save(args.output / "results.json", results)
    finally:
        database.SessionLocal.configure(bind=original_engine)
        with database.SessionLocal() as db:
            after_hash = manuscript_hash(db)
        save(args.output / "production-integrity.json", {"before": original_hash, "after": after_hash,
                                                          "unchanged": original_hash == after_hash})


if __name__ == "__main__":
    asyncio.run(main())
