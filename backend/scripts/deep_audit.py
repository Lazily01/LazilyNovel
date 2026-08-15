"""最终版质量深审计（黄金时代41章）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collections import Counter
from sqlalchemy import text

from app.core.database import SessionLocal

NOVEL = "21"


def main() -> None:
    with SessionLocal() as db:
        rows = db.execute(text(
            "SELECT chapter_id, fact_json FROM analyzer_chapter_facts "
            "WHERE novel_id=:n AND extracted_at > '2026-08-15 11:57'"
        ), {"n": NOVEL}).fetchall()

    all_c, all_r, all_l, all_e, all_sp, all_fs = [], [], [], [], [], []
    for cid, f in rows:
        all_c += f.get("characters", [])
        all_r += f.get("relationships", [])
        all_l += f.get("locations", [])
        all_e += f.get("events", [])
        all_sp += f.get("spatial_relationships", [])
        all_fs += f.get("foreshadowing", [])

    print("=" * 50)
    print("1. 关系类型审计（是否100%在标准词表）")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))
    from src.extraction.post_validate import _STANDARD_RELATION_TYPES as STD

    off_vocab = Counter(r["relation_type"] for r in all_r
                        if r["relation_type"] not in STD)
    print(f"   词表外类型: {dict(off_vocab)}" if off_vocab else "   全部在词表内 ✅")

    print("=" * 50)
    print("2. 伏笔 paid_off 跨章验证（埋→收对应）")
    fs_by_name = {}
    for cid, f in rows:
        for fs in f.get("foreshadowing", []):
            name = fs["name"].strip()
            fs_by_name.setdefault(name, []).append((cid, fs["status"]))
    paid = [(n, chs) for n, chs in fs_by_name.items() if any(s == "paid_off" for _, s in chs)]
    for n, chs in paid[:8]:
        chs_sorted = sorted(chs)
        print(f"   {n}: 埋于{chs_sorted[0][0]}章 → 收于{[c for c,s in chs_sorted if s=='paid_off']}章")

    print("=" * 50)
    print("3. 别名冲突检查（一个别名属于两个角色）")
    alias_owner = {}
    conflicts = []
    for c in all_c:
        for a in c.get("new_aliases", []):
            if a in alias_owner and alias_owner[a] != c["name"]:
                conflicts.append((a, alias_owner[a], c["name"]))
            else:
                alias_owner[a] = c["name"]
    print(f"   冲突: {conflicts}" if conflicts else "   无冲突 ✅")

    print("=" * 50)
    print("4. 事件参与者完整性")
    missing = [e["summary"][:25] for e in all_e if not e.get("participants") or not e.get("location")]
    print(f"   缺participants或location: {len(missing)}/235" + (f" 例:{missing[:3]}" if missing else " ✅"))

    print("=" * 50)
    print("5. 人物别名抽样（前15个有别名的人物）")
    shown = 0
    for c in all_c:
        if c.get("new_aliases") and shown < 15:
            print(f"   {c['name']} = {c['new_aliases'][:4]}")
            shown += 1


if __name__ == "__main__":
    main()
