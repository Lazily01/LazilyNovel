"""伏笔链路验证脚本。

检查指定小说的图谱中 Foreshadowing 实体：
1. Cypher 直接计数 + 各实体属性（name/summary/status/first_chapter）
2. 与 graph_search.get_foreshadowing 的检索返回对比（两者应一致）

用法：
  cd backend && .venv/bin/python scripts/verify_foreshadowing.py [story_id]

注意：故事未重新同步前，Foreshadowing 计数为 0 是预期（旧数据不含伏笔实体）。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# 脚本在 backend/scripts/ 下运行，把 backend/ 加入 sys.path 以导入 app 包
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

STORY_ID = int(sys.argv[1]) if len(sys.argv) > 1 else 21


async def main() -> None:
    from app.services.graphiti_client import get_graphiti

    g = await get_graphiti()
    if g is None:
        print("graphiti 不可用（Neo4j 未启动）")
        return

    gid = f"story_{STORY_ID}"

    # 1) Cypher 精确计数 + 属性（属性存顶层或 attributes JSON 均可展示）
    rec = await g.driver.execute_query(
        """
        MATCH (n:Foreshadowing) WHERE n.group_id = $gid
        RETURN n.uuid AS uuid, n.name AS name, n.summary AS summary,
               n.status AS status, n.first_chapter AS first_chapter,
               keys(n) AS keys
        ORDER BY n.name
        """,
        params={"gid": gid},
    )
    cypher_rows = [r for r in rec.records]
    print(f"[Cypher] Foreshadowing 实体数: {len(cypher_rows)}")
    if cypher_rows:
        print(f"  属性 keys 样例: {sorted(cypher_rows[0].get('keys') or [])}")
    for r in cypher_rows[:10]:
        print(
            f"  - {r.get('name')} | status={r.get('status')} | "
            f"first_chapter={r.get('first_chapter')} | {str(r.get('summary'))[:40]}"
        )

    # 2) 检索层返回对比
    from app.services.graph_search import get_foreshadowing

    fetched = await get_foreshadowing(STORY_ID)
    print(f"[get_foreshadowing] 返回 {len(fetched)} 个")
    for f in fetched[:10]:
        print(
            f"  - {f.get('name')} | status={f.get('latest_status') or f.get('status')} "
            f"| summary={str(f.get('summary'))[:40]}"
        )

    match = len(cypher_rows) == len(fetched)
    print(f"\n一致性: Cypher={len(cypher_rows)} vs 检索={len(fetched)} -> {'✓ 一致' if match else '✗ 不一致'}")


if __name__ == "__main__":
    asyncio.run(main())
