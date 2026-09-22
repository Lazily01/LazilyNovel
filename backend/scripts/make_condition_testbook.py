"""状态通道 A/B 的一次性沙盒书（2026-09-21）。

背景：人物状态通道重构（commit 2fc19e0）后，生产锚点不再注入蓝图终局快照，
改注入 chapter_facts 按章派生的处境状态。真书 69 的历史事实没有处境数据
（旧提示词只抽外貌），没法直接验证「章号状态行是否压降违规」——需要一本
带状态数据的沙盒书，走**完全相同的生产锚点路径**做对照。

三个子命令（顺序执行，中间夹 A/B 生成）：
  clone   —— 克隆书 69 的写作侧数据为沙盒书：story/chapters/volumes/资产组/
             analysis_results（书级）/ analyzer 三表；fact_json 里的 appearance
             全部清空 → 此时的生产锚点**没有状态行**（B 臂基线）
  inject  —— 用引擎抽取提示词（含新 appearance 指令）离线派生每章末处境状态，
             写回沙盒书 fact_json → 生产锚点出现「截至第N章」状态行（T 臂）
  ledger  —— 只导出派生账本 JSON（对真书只读），供盲判脚本用

LLM 调用走写作槽位配置（用户已授权测试用量）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

SOURCE_STORY_ID = 69
COPY_CHAPTERS_UPTO = 24          # 生成 13/17/21/25 只需要 ≤24 的正文与事实
LEDGER_DIR = Path(__file__).resolve().parents[1] / "analysis_engine/data/review/eval_results"


# ── clone ────────────────────────────────────────────────────────────────────

def _copy_row(src, dst_cls, *, overrides: dict):
    dst = dst_cls()
    for col in dst_cls.__table__.columns:
        if col.name in overrides or col.primary_key:
            continue
        try:
            setattr(dst, col.name, getattr(src, col.name))
        except Exception:
            pass
    for k, v in overrides.items():
        setattr(dst, k, v)
    return dst


def cmd_clone() -> int:
    from app.core.database import SessionLocal
    from shared.models.analyzer import (
        AnalyzerChapter,
        AnalyzerChapterFact,
        AnalyzerNovel,
    )
    from shared.models.chapter import Chapter
    from shared.models.story import Story, Volume

    from app.models.analysis_result import AnalysisResult
    from shared.models.story import StoryAssetGroup

    with SessionLocal() as db:
        src_story = db.get(Story, SOURCE_STORY_ID)
        assert src_story, f"源书 {SOURCE_STORY_ID} 不存在"
        next_id = (db.query(Story.id).order_by(Story.id.desc()).first()[0]) + 1

        story = _copy_row(
            src_story, Story,
            overrides={"id": next_id, "title": f"【测试-状态通道】{src_story.title}"},
        )
        db.add(story)
        db.flush()

        vol_map: dict[int, int] = {}
        for v in db.query(Volume).filter(Volume.story_id == SOURCE_STORY_ID).all():
            nv = _copy_row(v, Volume, overrides={"story_id": story.id})
            db.add(nv)
            db.flush()
            vol_map[v.id] = nv.id

        grp_map: dict[int, int] = {}
        for g in db.query(StoryAssetGroup).filter(StoryAssetGroup.story_id == SOURCE_STORY_ID).all():
            ng = _copy_row(g, StoryAssetGroup, overrides={"story_id": story.id})
            db.add(ng)
            db.flush()
            grp_map[g.id] = ng.id

        ch_map: dict[int, int] = {}
        n_ch = 0
        for c in (
            db.query(Chapter)
            .filter(Chapter.story_id == SOURCE_STORY_ID, Chapter.chapter_number <= COPY_CHAPTERS_UPTO)
            .order_by(Chapter.chapter_number)
            .all()
        ):
            nc = _copy_row(
                c, Chapter,
                overrides={
                    "story_id": story.id,
                    "volume_id": vol_map.get(c.volume_id),
                    "asset_group_id": grp_map.get(c.asset_group_id),
                },
            )
            db.add(nc)
            db.flush()
            ch_map[c.id] = nc.id
            n_ch += 1

        n_ar = 0
        for ar in (
            db.query(AnalysisResult)
            .filter(AnalysisResult.story_id == SOURCE_STORY_ID, AnalysisResult.chapter_id.is_(None))
            .all()
        ):
            db.add(_copy_row(ar, AnalysisResult, overrides={"story_id": story.id}))
            n_ar += 1

        new_novel_id = str(story.id)
        src_novel = db.get(AnalyzerNovel, str(SOURCE_STORY_ID))
        if src_novel is not None:
            db.add(_copy_row(
                src_novel, AnalyzerNovel,
                overrides={"id": new_novel_id, "story_id": story.id,
                           "title": f"【测试-状态通道】{src_novel.title}"},
            ))
            db.flush()          # 先落 novel 行，再插 chapters（FK 顺序）

        ac_map: dict[int, int] = {}
        n_ac = 0
        for ac in (
            db.query(AnalyzerChapter)
            .filter(AnalyzerChapter.novel_id == str(SOURCE_STORY_ID),
                    AnalyzerChapter.chapter_num <= COPY_CHAPTERS_UPTO)
            .order_by(AnalyzerChapter.chapter_num)
            .all()
        ):
            nac = _copy_row(ac, AnalyzerChapter, overrides={"novel_id": new_novel_id})
            db.add(nac)
            db.flush()
            ac_map[ac.id] = nac.id
            n_ac += 1

        n_fact = 0
        for f in (
            db.query(AnalyzerChapterFact)
            .filter(AnalyzerChapterFact.novel_id == str(SOURCE_STORY_ID),
                    AnalyzerChapterFact.chapter_id.in_(list(ac_map)))
            .all()
        ):
            fj = dict(f.fact_json or {})
            for ch in fj.get("characters") or []:
                if isinstance(ch, dict):
                    ch["appearance"] = None      # 清空 → B 臂锚点无状态行
            db.add(AnalyzerChapterFact(
                novel_id=new_novel_id, chapter_id=ac_map[f.chapter_id], fact_json=fj,
            ))
            n_fact += 1

        # 显式 id 插入不会推进 PostgreSQL 序列 → 下一次自动分配会撞已存在的 id
        # （2026-09-22 实际事故：沙盒书 100 占了 id=100，此后建书 409 duplicate key）。
        from sqlalchemy import text as _sql

        for _t, _seq in (("stories", "stories_id_seq"),):
            _mx = db.execute(_sql(f"SELECT MAX(id) FROM {_t}")).scalar() or 1
            db.execute(_sql(f"SELECT setval('{_seq}', :m)"), {"m": _mx})
        db.commit()
        print(f"[i] 沙盒书 story_id={story.id} novel_id={new_novel_id}")
        print(f"    章节 {n_ch} / 书级分析结果 {n_ar} / analyzer章 {n_ac} / 事实 {n_fact}（appearance 已清空）")
        print(f"    → 先跑 B 臂：ab_memory_chapter.py --story-id {story.id} --chapter 13/17/21/25 --run")
    return 0


# ── 派生（inject / ledger 共用）──────────────────────────────────────────────

async def _derive_conditions(novel_id: str, upto: int) -> dict[int, list[dict]]:
    """逐章派生处境状态：引擎抽取提示词（含新 appearance 指令）+ 写作槽位模型。

    生产抽取管线（分块/校验/合并）太重，这里镜像 _call_and_parse 的提示词
    组装 —— 对本实验而言，要紧的是「appearance 被按新指令抽取」，不是分块。
    """
    from app.core.database import SessionLocal
    from app.deps import get_text_config_for_task
    from app.models.task_model import TASK_WRITE
    from shared.models.analyzer import AnalyzerChapter
    from shared.models.user import User
    from src.extraction.chapter_fact_extractor import (
        _build_extraction_schema,
        _load_examples,
        _load_system_prompt,
    )
    from app.services.text_model import stream_with_system

    with SessionLocal() as db:
        user = db.get(User, 1)
        cfg = get_text_config_for_task(user, db, TASK_WRITE)
        # 章节正文在应用侧 chapters.novel_content（analyzer_chapters.content 为空）
        from shared.models.chapter import Chapter

        chapters = [
            (int(ch.chapter_number), (ch.novel_content or "").strip())
            for ch in db.query(Chapter)
            .filter(Chapter.story_id == int(novel_id), Chapter.chapter_number <= upto)
            .order_by(Chapter.chapter_number)
            .all()
        ]

    system_head = _load_system_prompt().replace("{context}", "（无前序上下文）")
    schema_text = json.dumps(_build_extraction_schema(), ensure_ascii=False, indent=2)
    examples = _load_examples()
    example_text = ""
    if examples:
        example_text = "## 参考示例\n```json\n" + json.dumps([examples[0]], ensure_ascii=False) + "\n```\n\n"

    ledger: dict[int, list[dict]] = {}
    for ch_num, text in chapters:
        if not text:
            continue
        system = (
            system_head
            + "\n\n## 输出 JSON Schema\n你必须严格按照以下 JSON Schema 输出，不要输出多余字段或文本：\n```json\n"
            + schema_text + "\n```"
        )
        user_prompt = (
            f"{example_text}## 第 {ch_num} 章\n\n{text}\n\n"
            "【关键要求】\n1. characters：宁多勿漏\n"
            "2. appearance：本章末该人物的处境状态（卧床/被羁押/已判刑/重伤未愈等），优先处境\n"
            '只输出 JSON。'
        )
        raw = ""
        for attempt in (1, 2):        # 上游偶发断连：失败重试一次，再失败跳过该章
            try:
                chunks = [c async for c in stream_with_system(
                    [{"role": "user", "content": user_prompt}], cfg,
                    system_prompt=system, max_tokens=4000,
                    disable_reasoning=True,   # 工具类抽取：开思考只会烧光输出预算（P0 空响应同类）
                )]
                raw = "".join(chunks).strip()
                break
            except Exception as exc:
                print(f"[!] 第 {ch_num} 章第 {attempt} 次调用失败：{exc}")
        if not raw:
            continue
        try:
            data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        except Exception as exc:
            print(f"[x] 第 {ch_num} 章 JSON 解析失败：{exc}; 前120字: {raw[:120]}")
            continue
        conds = []
        for c in data.get("characters") or []:
            nm = str(c.get("name") or "").strip()
            ap = str(c.get("appearance") or "").strip()
            if nm and ap:
                conds.append({"name": nm, "condition": ap})
        ledger[ch_num] = conds
        print(f"[i] 第 {ch_num} 章：{len(conds)} 条状态")
        await asyncio.sleep(0.5)
    return ledger


async def _write_back_conditions(novel_id: str, ledger: dict[int, list[dict]]) -> int:
    from app.core.database import SessionLocal
    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact

    n = 0
    with SessionLocal() as db:
        acs = {
            ac.chapter_num: ac.id
            for ac in db.query(AnalyzerChapter).filter(AnalyzerChapter.novel_id == novel_id).all()
        }
        for ch_num, conds in ledger.items():
            ac_id = acs.get(ch_num)
            if not ac_id:
                continue
            row = (
                db.query(AnalyzerChapterFact)
                .filter(AnalyzerChapterFact.novel_id == novel_id, AnalyzerChapterFact.chapter_id == ac_id)
                .first()
            )
            # 深拷贝后再改：浅拷贝的嵌套对象与原值共享，SQLAlchemy 对 JSON 列
            # 按「内容相等」判定历史 —— 浅改浅赋会被判定无变化，UPDATE 不发。
            fj = (
                json.loads(json.dumps(row.fact_json))
                if row and row.fact_json else {"characters": []}
            )
            chars = fj.setdefault("characters", [])
            by_name = {str(c.get("name") or "").strip(): c for c in chars if isinstance(c, dict)}
            for c in conds:
                if c["name"] in by_name:
                    by_name[c["name"]]["appearance"] = c["condition"]
                else:
                    chars.append({"name": c["name"], "appearance": c["condition"]})
            if row:
                row.fact_json = fj
            else:
                db.add(AnalyzerChapterFact(novel_id=novel_id, chapter_id=ac_id, fact_json=fj))
            n += len(conds)
        db.commit()
    return n


def cmd_inject(novel_id: str) -> int:
    t0 = time.time()
    ledger = asyncio.run(_derive_conditions(novel_id, COPY_CHAPTERS_UPTO))
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    out = LEDGER_DIR / f"condition_ledger_{novel_id}.json"
    out.write_text(json.dumps(ledger, ensure_ascii=False, indent=1), encoding="utf-8")
    n = asyncio.run(_write_back_conditions(novel_id, ledger))
    print(f"[i] 账本 {sum(len(v) for v in ledger.values())} 条 → {out}")
    print(f"[i] 已写回沙盒书事实库 {n} 条；耗时 {time.time()-t0:.0f}s")
    print("    → 再跑 T 臂：ab_memory_chapter.py --story-id … --chapter 13/17/21/25 --run")
    return 0


def cmd_ledger(source_novel_id: str) -> int:
    """真书只读导出（判 baseline-A 用），不写库。"""
    t0 = time.time()
    ledger = asyncio.run(_derive_conditions(source_novel_id, COPY_CHAPTERS_UPTO))
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    out = LEDGER_DIR / f"condition_ledger_{source_novel_id}.json"
    out.write_text(json.dumps(ledger, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[i] 真书 {source_novel_id} 账本 {sum(len(v) for v in ledger.values())} 条 → {out}（{time.time()-t0:.0f}s，未写库）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["clone", "inject", "ledger"])
    ap.add_argument("--novel-id", default="", help="inject：沙盒书 novel_id（clone 输出）")
    ap.add_argument("--source-novel-id", default=str(SOURCE_STORY_ID), help="ledger：真书 novel_id")
    args = ap.parse_args()
    if args.cmd == "clone":
        return cmd_clone()
    if args.cmd == "inject":
        assert args.novel_id, "inject 需要 --novel-id"
        return cmd_inject(args.novel_id)
    return cmd_ledger(args.source_novel_id)


if __name__ == "__main__":
    raise SystemExit(main())
