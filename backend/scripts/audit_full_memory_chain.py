"""Run the existing production API against clearly marked QA copies.

Never edit source books. The manifest makes creation and analysis resumable;
provider credentials remain in the application's existing configuration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def api(path: str, method: str = "GET", payload=None):
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    request = urllib.request.Request("http://127.0.0.1:8000" + path, data=body, method=method,
                                    headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def write(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2))


def setup(output: Path):
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from src.db.main_app_bridge import html_to_plain
    samples = json.loads((output / "corpus.json").read_text())
    path = output / "full-chain-manifest.json"
    manifest = json.loads(path.read_text()) if path.exists() else {"copies": []}
    selected = [96, 69, 101, 134, 116]
    library = api("/api/stories")
    author_snapshot = json.loads((output / "author-sources-before-qa.json").read_text())
    protected_stories = {c["story_id"] for c in author_snapshot}
    for source_id in selected:
        record = next((c for c in manifest["copies"] if c["source_story_id"] == source_id), None)
        if record and record.get("source_verified"):
            continue
        source = [s for s in samples if s["story_id"] == source_id and s["chapter"] <= 3]
        source.sort(key=lambda s: s["chapter"])
        title = f"[QA记忆链路] {source[0]['book']} · 原文完整副本"
        if record:
            # Keep the failed import for diagnosis instead of deleting text.
            assert record["story_id"] not in protected_stories
            current = api(f"/api/stories/{record['story_id']}")
            assert current["title"].startswith("[QA记忆链路]")
            old_chapters = api(f"/api/stories/{record['story_id']}/chapters")
            write(output / f"retained-import-{record['story_id']}.json", {"story": current, "chapters": old_chapters})
            api(f"/api/stories/{record['story_id']}", "PUT", {"title": "[QA旧版导入保留] " + source[0]["book"]})
            manifest.setdefault("retained_copies", []).append(record)
            manifest["copies"].remove(record)
            write(path, manifest)
        existing = next((s for s in library if s["title"] == title), None)
        if existing is None:
            def heading(sample):
                caption = re.sub(r"^第\s*[0-9一二三四五六七八九十百]+\s*章\s*", "", sample["title"])
                return f"第{sample['chapter']}章 {caption}\n{sample['body']}"
            text = "\n\n".join(heading(s) for s in source)
            imported = api("/api/stories/import-novel", "POST", {
                "title": title, "text": text, "build_graph": False,
                "description": "Codex独立测试副本；原书正文不参与编辑，供提取、记忆与写作引用回归。",
            })
            story_id = imported["story"]["id"] if "story" in imported else imported["id"]
        else:
            story_id = existing["id"]
        record = {"source_story_id": source_id, "story_id": story_id, "title": title,
                  "sample_ids": [s["id"] for s in source], "status": "imported"}
        manifest["copies"].append(record)
        write(path, manifest)
        chapters = api(f"/api/stories/{story_id}/chapters")
        if len(chapters) != len(source):
            raise RuntimeError(f"QA import chapter count mismatch for {source_id}; manifest retained")
        record["chapters"] = []
        for original, copied in zip(source, sorted(chapters, key=lambda c: c["chapter_number"])):
            body = html_to_plain(copied["novel_content"])
            # Import formatting can add paragraph breaks; semantic source must
            # retain all characters rather than silently dropping a tail.
            if "".join(body.split()) != "".join(original["body"].split()):
                raise RuntimeError(f"QA source mismatch: {original['id']}")
            record["chapters"].append({"id": copied["id"], "number": copied["chapter_number"],
                                       "source_sha256": hashlib.sha256(body.encode()).hexdigest(),
                                       "source_chars": len(body), "sample_id": original["id"]})
        record["source_verified"] = True
        record["status"] = "import_verified"
        write(path, manifest)
        print("QA_COPY", source_id, story_id, len(chapters), flush=True)


def start(output: Path):
    path = output / "full-chain-manifest.json"
    manifest = json.loads(path.read_text())
    if len(manifest["copies"]) != 5 or any(not c.get("source_verified") for c in manifest["copies"]):
        raise RuntimeError("All five QA copies must pass source verification before model analysis")
    for record in manifest["copies"]:
        if record.get("task_id"):
            continue
        result = api(f"/api/analysis/novels/{record['story_id']}/analyze", "POST", {"force": False})
        record.update(task_id=result["task_id"], status="running")
        write(path, manifest)
        print("QA_ANALYSIS_STARTED", record["story_id"], result["task_id"], flush=True)


def snapshot(output: Path):
    path = output / "full-chain-manifest.json"
    manifest = json.loads(path.read_text())
    folder = output / "full-chain-results"
    folder.mkdir(exist_ok=True)
    for record in manifest["copies"]:
        if not record.get("task_id"):
            continue
        task = api(f"/api/analysis/tasks/{record['task_id']}")
        record["status"] = task.get("status")
        write(folder / f"{record['story_id']}-task.json", task)
        for chapter in record.get("chapters", []):
            context = api(f"/api/chapters/{chapter['id']}/writing-context")
            write(folder / f"{record['story_id']}-{chapter['number']}-memory.json", context)
        print("QA_STATUS", record["story_id"], task.get("status"), task.get("completed_chapters"), flush=True)
    write(path, manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["setup", "start", "snapshot"])
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    {"setup": setup, "start": start, "snapshot": snapshot}[args.mode](args.output)
