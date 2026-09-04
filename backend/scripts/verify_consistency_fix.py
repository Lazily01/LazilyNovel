"""重启后端后一键验证 check_chapter 修复（Anthropic thinking 块解析）。

用法（backend 目录下）：
    ./.venv/bin/python scripts/verify_consistency_fix.py [story_id]

原理：修复前 analysis_engine 的 anthropic_client 只取 content_blocks[0]，
thinking 模式下首块是思考块（无 text 字段）→ 恒抛 "Empty text"。
修复后拼接全部 type=text 块。本脚本直接在当前进程（加载的是磁盘上的
新代码）跑通 load_world_state + check_chapter_consistency 即证明修复有效；
后端服务重启后其进程内同样加载新代码，check_chapter 工具即恢复。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main(story_id: int) -> None:
    import app.routers  # noqa: F401  加载完整 ORM 注册表（MangaImage 等关系解析）

    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from shared.models.chapter import Chapter

    from app.core.database import SessionLocal
    from src.services.consistency_service import (
        check_chapter_consistency,
        load_world_state,
    )

    with SessionLocal() as db:
        ch = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number == 1)
            .first()
        )
        if not ch or not (ch.novel_content or "").strip():
            print(f"story {story_id} 没有 第1章 正文，先写一章再验证")
            return
        text = ch.novel_content
        print(f"第1章《{ch.title}》正文 {len(text)} 字符")

    ws = await load_world_state(str(story_id))
    print(f"世界状态加载 OK（{len(ws)} 字）")
    findings = await check_chapter_consistency(text, ws)
    print(f"一致性检查 OK：{len(findings)} 条发现")
    for f in findings[:6]:
        print(f"  - [{f.get('severity')}] {str(f.get('sentence') or '')[:40]} | {str(f.get('issue') or '')[:60]}")
    print("\n✅ 修复生效：check_chapter 不再抛 'Empty text'。")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 94))
