"""V5 · 采集地点档案的层级字段（parent / children / siblings），用于改动前后逐字对比。

走真实 HTTP 端点 `GET /api/analysis/novels/{id}/entities/{name}?type=location`，
所以它验证的是**用户实际看到的百科内容**，而不是内部函数。

用法：
    python scripts/geo_archive/probe_api_locations.py 归档前
    # ... 做完改动并重启后端 ...
    python scripts/geo_archive/probe_api_locations.py 归档后
    diff <(python ... 归档前) <(python ... 归档后)      # 期望：无差异

⚠️ 改 `analysis_engine/` 后必须**重启后端**：`app/main.py:21` 的
   `reload_dirs=["app"]` 只监听主应用，引擎改动不会触发 watchfiles 热重载。
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8000/api/analysis"
# 默认样本：书 96《许三观卖血记》有 ws 数据；书 69 的 ws 更稠密（76 条）
SAMPLES = ((96, "城里"), (96, "胜利饭店"), (69, "别院"))


def fetch(novel, name: str) -> dict:
    url = f"{BASE}/novels/{novel}/entities/{urllib.parse.quote(name)}?type=location"
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read().decode())


def main() -> int:
    tag = sys.argv[1] if len(sys.argv) > 1 else "snapshot"
    for novel, loc in SAMPLES:
        try:
            d = fetch(novel, loc)
        except Exception as exc:  # noqa: BLE001 — 探针脚本，失败要看得见
            print(f"[{tag}] story {novel}《{loc}》读取失败: {type(exc).__name__}: {exc}\n")
            continue
        children = d.get("children") or []
        siblings = d.get("siblings") or []
        print(f"[{tag}] story {novel}《{loc}》")
        print(f"    parent   = {d.get('parent')!r}")
        print(f"    children = {children[:6]}  (共 {len(children)})")
        print(f"    siblings = {siblings[:6]}  (共 {len(siblings)})")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
