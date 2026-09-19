"""V4 · 抓取 `/api/analysis/**` 端点清单快照，用于归档前后对比"删掉的路由数 == 预期数"。

用法：
    python scripts/geo_archive/snapshot_endpoints.py before
    # ... 归档 + 重启 ...
    python scripts/geo_archive/snapshot_endpoints.py after
    python scripts/geo_archive/snapshot_endpoints.py --diff before after

预期（A 档）：`after` 比 `before` 少 6 个端点 ——
    /novels/{novel_id}/world-structure/{apply-hierarchy-changes, spatial-completion,
                                        topology-metrics, rebuild-hierarchy,
                                        rebuild-hierarchy-v2, hierarchy-versions, hierarchy-rollback}
  注：A 档下 /overrides 的去留取决于 §11-Q1，故数量以本脚本实测为准。
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

# 注意：schema 挂在 /api/openapi.json（见 app/main.py:142，非 prod 才开）。
# 根路径 /openapi.json 是 404，别踩。
SCHEMA_URL = "http://127.0.0.1:8000/api/openapi.json"
OUT_DIR = Path(__file__).with_name("snapshots")
PREFIX = "/api/analysis"


def fetch_paths() -> list[str]:
    with urllib.request.urlopen(SCHEMA_URL, timeout=30) as r:
        spec = json.loads(r.read().decode())
    paths = [p for p in spec.get("paths", {}) if p.startswith(PREFIX)]
    return sorted(paths)


def snapshot(tag: str) -> Path:
    OUT_DIR.mkdir(exist_ok=True)
    paths = fetch_paths()
    out = OUT_DIR / f"endpoints-{tag}.json"
    out.write_text(json.dumps(paths, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{tag}] {len(paths)} 个端点 → {out}")
    return out


def diff(a: str, b: str) -> None:
    pa = json.loads((OUT_DIR / f"endpoints-{a}.json").read_text(encoding="utf-8"))
    pb = json.loads((OUT_DIR / f"endpoints-{b}.json").read_text(encoding="utf-8"))
    removed, added = sorted(set(pa) - set(pb)), sorted(set(pb) - set(pa))
    print(f"删除 {len(removed)} 个：")
    for p in removed:
        print(f"  -  {p}")
    print(f"新增 {len(added)} 个：")
    for p in added:
        print(f"  +  {p}")
    print(f"净变化：{len(pb) - len(pa):+d}")


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] == "--diff":
        if len(args) != 3:
            print("用法: snapshot_endpoints.py --diff <tagA> <tagB>")
            return 2
        diff(args[1], args[2])
        return 0
    if not args:
        print(__doc__)
        return 2
    snapshot(args[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
