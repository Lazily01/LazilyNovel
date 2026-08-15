"""审计 analyzer_chapter_facts 真实抽取数据的质量（一次性审计工具）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collections import Counter
from sqlalchemy import text

from app.core.database import SessionLocal

NOVEL_ID = "19"


def level(name: str) -> int:
    hier = {"洲": 0, "洋": 0, "国": 1, "府": 1, "海": 2, "山": 2, "江": 2, "湖": 2,
            "县": 2, "城": 3, "镇": 3, "村": 4, "洞": 4, "寺": 4, "宫": 4, "园": 4,
            "殿": 5, "楼": 5, "房": 5, "院": 5, "台": 5}
    return hier.get(name[-1], 9) if name else 9


def main() -> None:
    with SessionLocal() as db:
        rows = db.execute(text(
            "SELECT chapter_id, fact_json FROM analyzer_chapter_facts WHERE novel_id=:n"
        ), {"n": NOVEL_ID}).fetchall()

    print(f"共 {len(rows)} 章已抽取\n")
    all_chars, all_rels, all_locs, all_evs, all_sp, all_fs = [], [], [], [], [], []
    for _cid, fact in rows:
        all_chars += fact.get("characters", [])
        all_rels += fact.get("relationships", [])
        all_locs += fact.get("locations", [])
        all_evs += fact.get("events", [])
        all_sp += fact.get("spatial_relationships", [])
        all_fs += fact.get("foreshadowing", [])

    print("【维度统计】")
    print(f"人物: {len(all_chars)}  关系: {len(all_rels)}  地点: {len(all_locs)}  "
          f"事件: {len(all_evs)}  空间关系: {len(all_sp)}  伏笔: {len(all_fs)}")

    rel_types = Counter(r.get("relation_type", "") for r in all_rels)
    print(f"\n【关系类型分布】{dict(rel_types)}")

    empty_p = [e for e in all_evs if not e.get("participants")]
    print(f"\n【事件缺participants】{len(empty_p)}/{len(all_evs)}")

    char_names = {c.get("name") for c in all_chars}
    bad_p = []
    for e in all_evs:
        for p in e.get("participants", []):
            if p not in char_names:
                bad_p.append((e.get("summary", "")[:20], p))
    print(f"【事件participants不在人物表】{len(bad_p)} 例: {bad_p[:3]}")

    bad_r = [(r.get("person_a"), r.get("person_b")) for r in all_rels
             if r.get("person_a") not in char_names or r.get("person_b") not in char_names]
    print(f"【关系端点不在人物表】{len(bad_r)} 例: {bad_r[:5]}")

    alias_conflicts = []
    for c in all_chars:
        for a in c.get("new_aliases", []):
            if a in char_names and a != c.get("name"):
                alias_conflicts.append((c.get("name"), a))
    print(f"【别名=他人名字冲突】{len(alias_conflicts)} 例: {alias_conflicts[:5]}")

    loc_names = {l.get("name") for l in all_locs}
    bad_sp = [(s.get("source"), s.get("target")) for s in all_sp
              if s.get("source") not in loc_names or s.get("target") not in loc_names]
    print(f"【空间关系端点不在地点表】{len(bad_sp)} 例: {bad_sp[:5]}")

    bad_contains = []
    for s in all_sp:
        if s.get("relation_type") == "contains":
            src, tgt = s["source"], s["target"]
            if level(src) > level(tgt):
                bad_contains.append((src, tgt))
    print(f"【contains方向疑似反】{len(bad_contains)} 例: {bad_contains[:5]}")

    # 人物抽样展示
    print("\n【人物抽样】（前8个，含别名）")
    seen = set()
    for c in all_chars:
        name = c.get("name")
        if name in seen:
            continue
        seen.add(name)
        aliases = ",".join(c.get("new_aliases", [])[:3])
        print(f"  {name}" + (f"  [别名: {aliases}]" if aliases else ""))
        if len(seen) >= 8:
            break

    # 地点+空间抽样
    print("\n【地点抽样】（前8个，含parent）")
    for l in all_locs[:8]:
        print(f"  {l.get('name')} (type={l.get('type')}, parent={l.get('parent')}, role={l.get('role')})")

    print("\n【空间关系抽样】（前8个）")
    for s in all_sp[:8]:
        print(f"  {s.get('source')} --{s.get('relation_type')}-- {s.get('target')}  value={s.get('value','')}  conf={s.get('confidence')}")

    print("\n【事件抽样】（前8个）")
    for e in all_evs[:8]:
        print(f"  [{e.get('type')}/{e.get('importance')}] {e.get('summary','')[:40]}  participants={e.get('participants')}  loc={e.get('location')}")


if __name__ == "__main__":
    main()
