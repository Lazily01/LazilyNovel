"""清理「建书成功但状态没回写」的僵尸创作快照。

## 背景

`apply-outline` 建书成功后，原本由**前端**再发一次 `PATCH /api/story-drafts/{id}`
把快照标记为 `created`。那条路依赖 localStorage 记住 draftId，一旦丢失
（清缓存 / 换标签页 / 中途刷新），建书照常成功但快照**永远卡在 pending**。

后果：首页「创作动态」持续堆积"未完成"记录，用户以为什么都没建成。

代码侧已修（`apply-outline` 现在接受 `draft_id` 并同事务标记），本脚本负责
**清理修复前遗留的存量数据**。

## 策略（保守）

只处理满足**全部**条件的快照：
1. `status == 'pending'`
2. `kind` 属于会真正建书的类型（`gen_wizard` / `market_candidates`）
3. `title` 能**精确且唯一**匹配到一部现存作品的标题

任何匹配不唯一 / 匹配不到的，**一律不动**并打印出来供人工判断。

## 用法

    # 只看不改（默认）
    .venv/bin/python scripts/cleanup_pending_drafts.py

    # 确认无误后执行
    .venv/bin/python scripts/cleanup_pending_drafts.py --apply

    # 删除所有无法关联现存作品的 pending 快照（含市场拆解中间稿）
    .venv/bin/python scripts/cleanup_pending_drafts.py --apply --delete-unmatched
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.models.story_draft import StoryDraft  # noqa: E402
from shared.models.story import Story  # noqa: E402

# 只有这两类快照才是"拍板建书"的来源；market_dissect 是中间产物，不该标记 created
BUILDABLE_KINDS = ("gen_wizard", "market_candidates")


def _db_url() -> str:
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    return "postgresql://postgres:postgres@localhost:5432/lazilynovel"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="真正写入（默认只 dry-run）")
    parser.add_argument(
        "--delete-unmatched",
        action="store_true",
        help="删除无法关联现存作品的 pending 快照；必须与 --apply 同时使用",
    )
    args = parser.parse_args()

    engine = create_engine(_db_url())
    with Session(engine) as db:
        drafts = db.execute(
            select(StoryDraft).where(StoryDraft.status == "pending")
        ).scalars().all()
        stories = db.execute(select(Story)).scalars().all()

        # 标题 → 作品列表（检测是否唯一）
        by_title: dict[str, list[Story]] = defaultdict(list)
        for s in stories:
            if s.title:
                by_title[s.title.strip()].append(s)

        matched: list[tuple[StoryDraft, Story]] = []
        ambiguous: list[StoryDraft] = []
        unmatched: list[StoryDraft] = []

        for d in drafts:
            if d.kind not in BUILDABLE_KINDS:
                unmatched.append(d)
                continue
            candidates = by_title.get((d.title or "").strip(), [])
            if len(candidates) == 1:
                matched.append((d, candidates[0]))
            elif len(candidates) > 1:
                ambiguous.append(d)
            else:
                unmatched.append(d)

        print(f"pending 快照总数：{len(drafts)}")
        print(f"  可唯一匹配并标记 created：{len(matched)}")
        print(f"  标题匹配到多部作品（跳过）：{len(ambiguous)}")
        print(f"  匹配不到作品（跳过）：{len(unmatched)}")
        print()

        if matched:
            print("── 将被标记 created ──")
            for d, s in matched:
                print(f"  draft#{d.id:<4} {d.kind:<18} 《{d.title}》 → story#{s.id}")
        if ambiguous:
            print("\n── 标题歧义（人工判断）──")
            for d in ambiguous:
                print(f"  draft#{d.id:<4} 《{d.title}》 匹配到 {len(by_title[d.title.strip()])} 部作品")
        if unmatched:
            print("\n── 匹配不到（可能是已删除的书）──")
            for d in unmatched:
                print(f"  draft#{d.id:<4} {d.kind:<18} 《{d.title}》")

        if not args.apply:
            print("\n[DRY-RUN] 未写入任何改动。确认无误后加 --apply 执行。")
            return 0

        for d, s in matched:
            d.status = "created"
            d.story_id = s.id
        deleted = 0
        if args.delete_unmatched:
            for d in unmatched:
                db.delete(d)
                deleted += 1
        db.commit()
        print(f"\n✅ 已标记 {len(matched)} 条快照为 created，删除 {deleted} 条无匹配 pending 快照")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
