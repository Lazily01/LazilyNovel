"""Opt-in live writing benchmark; saves drafts without changing book contents.

Run from backend: .venv/bin/python scripts/evaluate_generation_stability.py
  --live --output /absolute/evidence/path --phase baseline
Reuse frozen inputs with --inputs /absolute/evidence/path/inputs.json.
"""
from __future__ import annotations

import argparse
import asyncio
import contextvars
from dataclasses import asdict
import json
import logging
from pathlib import Path
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import SessionLocal
from app.core.constants import SINGLE_USER_ID
from app.deps import get_text_config_for_task
from app.services import text_model
from app.services.chapter_contract import ChapterContract, ContractItem, render_for_writer, with_beats, word_range_bounds
from app.services.chapter_quality_controller import QualityPolicy, evaluate_chapter_quality, judge_auto_repair, should_repair
from app.services.chapter_writer import expand_chapter_body, generate_chapter_beats, patch_chapter_body, stream_chapter_body
from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools.writing._context import _load_chapter_context
from app.services.script_writer import generate_episode_with_quality, load_script_outline
from shared.models.user import User
from app.services.chapter_text import count_draft_words

CALLS = contextvars.ContextVar("benchmark_calls", default=None)


def save(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=list), encoding="utf-8")


async def snapshot_inputs() -> list[dict]:
    cases = []
    for form, story_id in (("short", 172), ("medium", 179), ("long", 176)):
        ctx = SimpleNamespace(deps=_ConvDeps(story_id=story_id, auto_sync=False))
        info = await _load_chapter_context(ctx, 1)
        info.pop("story")
        info["contract"] = asdict(info["contract"])
        cases.append({"case": form, "form": form, "story_id": story_id, "chapter": 1, "info": info})
    with SessionLocal() as db:
        outline = load_script_outline(db, 177)
    if outline:
        cases.append({"case": "script", "form": "script", "story_id": 177, "chapter": 1, "outline": outline})
    return cases


async def run_case(case: dict, cfg, output: Path, *, repair: bool = False) -> dict:
    call_logs: list[dict] = []
    token = CALLS.set(call_logs)
    started = time.monotonic()
    result = {"case": case["case"], "form": case["form"], "model": cfg.model}
    try:
        if case["form"] == "script":
            body, report, repaired = await generate_episode_with_quality(cfg, case["outline"], case["chapter"])
            result.update(report=report, repaired=repaired, passed=all(g["ok"] for g in report["gates"]))
        else:
            info = case["info"]
            contract_data = info["contract"]
            contract = ChapterContract(**{**contract_data, "items": tuple(ContractItem(**i) for i in contract_data["items"])})
            common = dict(chapter_title=info["title"], chapter_summary=info["summary"],
                          style_note=info["style_note"], prev_ending=info["prev_ending"],
                          prev_source_excerpt=info["prev_source_excerpt"], genre=info["genre"],
                          audience=info["audience"], anchors=info["anchors"], target_words=info["target_words"])
            beats = await generate_chapter_beats(cfg, **common,
                style_requirements=info["style_layer"] or info["style_profile"] or info["style_note"])
            (output / f"{case['case']}.beats.txt").write_text(beats, encoding="utf-8")
            contract = with_beats(contract, beats)
            body = await stream_chapter_body(cfg, **common, beats=beats, style_profile=info["style_profile"],
                                            style_layer=info["style_layer"], is_first_chapter=case["chapter"] == 1,
                                            contract_block=render_for_writer(contract), run_quality_gate=False)
            snap = evaluate_chapter_quality(body, contract=contract, hero=info["protagonist_name"])
            result["initial_words"] = count_draft_words(body)
            (output / f"{case['case']}.initial.txt").write_text(body, encoding="utf-8")
            if repair and should_repair(snap)[0]:
                words = count_draft_words(body)
                target = info["target_words"]
                policy = QualityPolicy.auto_chapter()
                if words < word_range_bounds(target)[0] and policy.allows_append(words, target):
                    candidate = await expand_chapter_body(
                        cfg, body, chapter_title=info["title"], chapter_summary=info["summary"], beats=beats,
                        target_words=target, needed_words=target - words, style_note=info["style_note"],
                        style_profile=info["style_profile"], style_layer=info["style_layer"], continuity_context=info["anchors"])
                elif words >= word_range_bounds(target)[0]:
                    candidate = await patch_chapter_body(
                        cfg, body, [i.message for i in sorted(snap.items, key=lambda i: i.severity != "hard")][:6],
                        chapter_title=info["title"], target_words=target,
                        style_layer=info["style_layer"] or info["style_profile"] or info["style_note"],
                        style_baseline=info["style_baseline"], continuity_context=info["anchors"])
                else:
                    candidate = None
                if candidate and not candidate.error:
                    after = evaluate_chapter_quality(candidate.text, contract=contract, hero=info["protagonist_name"])
                    decision = judge_auto_repair(snap, after, target_words=target, policy=policy)
                    result["repair_decision"] = asdict(decision)
                    (output / f"{case['case']}.candidate.txt").write_text(candidate.text, encoding="utf-8")
                    if decision.accepted:
                        body, snap = candidate.text, after
                elif candidate:
                    result["repair_error"] = candidate.error
            count = count_draft_words(body)
            bounds = word_range_bounds(info["target_words"])
            result.update(target=info["target_words"], words=count, bounds=bounds,
                          passed=bounds[0] <= count <= bounds[1], metrics=snap.metrics,
                          checks=[asdict(r) for r in snap.contract_results], issues=[asdict(i) for i in snap.items])
        (output / f"{case['case']}.txt").write_text(body, encoding="utf-8")
    except Exception as exc:
        result.update(passed=False, error=f"{type(exc).__name__}: {exc}")
    finally:
        result.update(elapsed_s=round(time.monotonic() - started, 2), calls=call_logs)
        CALLS.reset(token)
    save(output / f"{case['case']}.json", result)
    print(json.dumps({k: v for k, v in result.items() if k in ("case", "passed", "words", "target", "elapsed_s", "error")}, ensure_ascii=False), flush=True)
    return result


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", default="candidate")
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--cases", nargs="*")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--repair", action="store_true")
    args = parser.parse_args()
    output = args.output / args.phase
    output.mkdir(parents=True, exist_ok=True)
    draft_logger = logging.getLogger("app.services.chapter_writer")
    draft_logger.addHandler(logging.FileHandler(output / "draft-stages.log", encoding="utf-8"))
    draft_logger.setLevel(logging.INFO)
    draft_logger.propagate = False
    cases = json.loads(args.inputs.read_text()) if args.inputs else await snapshot_inputs()
    save(output / "inputs.json", cases)
    if not args.inputs:
        save(args.output / "inputs.json", cases)
    if args.cases:
        cases = [c for c in cases if c["case"] in args.cases]
    with SessionLocal() as db:
        cfg = get_text_config_for_task(db.get(User, SINGLE_USER_ID), db, "write")
    record = text_model._record_usage_from_openai

    def capture_usage(config, usage):
        logs = CALLS.get()
        if logs is not None:
            logs.append({k: (usage or {}).get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens",
                                                         "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")})
        record(config, usage)

    text_model._record_usage_from_openai = capture_usage
    results = []
    for repeat in range(args.repeats):
        for case in cases:
            current = dict(case)
            if args.repeats > 1:
                current["case"] = f"{case['case']}-{repeat + 1}"
            results.append(await run_case(current, cfg, output, repair=args.repair))
            save(output / "results.json", results)


if __name__ == "__main__":
    asyncio.run(main())
