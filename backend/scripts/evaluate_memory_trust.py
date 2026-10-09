"""Source-annotated identity metrics; no reviewer verdict is treated as gold truth."""
from __future__ import annotations
import argparse
import json
from pathlib import Path


def evaluate(gold_path: Path, phase: Path):
    annotations = json.loads(gold_path.read_text())["samples"]
    rows = []
    for sid, gold in annotations.items():
        path = phase / (sid + ".json")
        if not path.exists():
            continue
        data = json.loads(path.read_text())
        expected = set(gold.get("named_present", []))
        forbidden = {name.split("（", 1)[0] for name in gold.get("not_present", [])}
        versions = {}
        for label, key in (("raw", "fact_before"), ("consumed", "consumed_fact")):
            fact = data[key]
            present = set(fact.get("present_characters") or [])
            hit = present & expected
            versions[label] = {"expected_named": len(expected), "named_hits": len(hit),
                "named_recall": len(hit) / len(expected) if expected else None,
                "missing_expected_names": sorted(expected - present),
                "forbidden_names_present": sorted(present & forbidden),
                "other_present_names_for_manual_identity_review": sorted(present - expected - forbidden),
                "local_participants": [person["name"] for person in fact.get("local_participants") or []],
                "state_outputs": [{"name": person["name"], "claim": person.get("appearance")}
                                  for person in fact.get("characters") or [] if person.get("appearance") and person["name"] in present],
                "current_scene_outputs": [scene for scene in fact.get("scene_contexts") or [] if scene.get("narrative_frame") == "current"],
                "events_for_manual_subject_check": [{"actor": event.get("actor"), "summary": event["summary"]} for event in fact.get("events") or []],
                "foreshadowing_for_manual_check": [{"name": item["name"], "content": item.get("content")} for item in fact.get("foreshadowing") or []]}
        rows.append({"sample": sid, "versions": versions, "review_protocol_complete": data["review_complete"]})
    summary = {}
    for label in ("raw", "consumed"):
        expected = sum(row["versions"][label]["expected_named"] for row in rows)
        hit = sum(row["versions"][label]["named_hits"] for row in rows)
        forbidden = sum(len(row["versions"][label]["forbidden_names_present"]) for row in rows)
        summary[label] = {"expected_named_mentions": expected, "named_hits": hit,
                          "named_recall": hit / expected if expected else None,
                          "explicitly_forbidden_presence_errors": forbidden}
    return {"boundary": "identity recall and explicit negatives use pre-model manual source gold; unmatched identity labels, states, scenes, subjects and suspense require manual judgment, not a model self-score",
            "samples": len(rows), "summary": summary, "manual_review_rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--phase", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.gold, args.phase)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps({"samples": result["samples"], "summary": result["summary"]}, ensure_ascii=False))
