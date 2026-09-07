"""导入书/老书图谱完成后 → 创作蓝图初始化（零 LLM、幂等）。

背景（2026-09-07）：蓝图只在「一句话建书」时由 LLM 生成；导入的现成书
拿到的是空壳蓝图（acts 无章级规划、foreshadowing/mysteries 为空），
导致写作锚点缺伏笔埋收/纪律注入、卷末续卷缺承接上下文。

做法：图谱（事实抽取）产物本身已是结构化 JSON——人物摘要/能力、伏笔
（含状态）、冲突、最近事件——把与蓝图同构的字段组装进蓝图：
- spec：题材/总章数/每章目标字数（已有字段保留）
- acts：从大纲树（Story.plots）卷节点+章节点补章级规划（无则不动）
- foreshadowing：图谱伏笔（status 归一，setup/payoff 尽量带）
- mysteries：未回收伏笔 + 冲突事实
- characters_state：人物名 + 最新状态摘要（写作锚点用）
纯组装、不调 LLM；失败静默降级，不影响图谱与写作。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger("services.blueprint_init")


async def initialize_blueprint_from_analysis(db: Session, story) -> bool:
    """图谱完成且蓝图缺关键字段时，把分析产物组装进蓝图。返回是否执行。"""
    from app.services.blueprint_service import empty_blueprint, get_story_blueprint, save_story_blueprint
    from app.services import memory_facts, story_service
    from app.services.outline_service import parse_outline

    bp = get_story_blueprint(db, story.id)
    was_initialized = bool(bp and bp.get("initialized_from_analysis"))
    if bp and not was_initialized and (bp.get("foreshadowing") or bp.get("characters_state")):
        return False  # 非本功能写入的完整蓝图（建书生成），不动
    current = bp or empty_blueprint(story.length_type or "long")

    # 图谱侧组装（异步读分析引擎）
    try:
        world = await memory_facts.get_story_world_state(story.id)
    except Exception as exc:
        logger.warning("blueprint_init 读世界状态失败: %s", exc)
        world = {}

    chars = []
    for c in world.get("characters") or []:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        summary = (c.get("summary") or "").strip()
        if summary:
            chars.append({"name": name[:40], "current_state": summary[:300]})

    foreshadowing = []
    for f in world.get("foreshadowing") or []:
        props = f.get("properties") or f.get("attributes") or {}
        status = ("resolved" if (f.get("latest_status") or "").lower() in ("resolved", "completed")
                  else "live" if f.get("latest_status") else "unset")
        seed = str(f.get("summary") or f.get("name") or "").strip()
        if not seed:
            continue
        foreshadowing.append({
            "seed": seed[:120],
            "setup_chapter": props.get("setup_chapter") or props.get("setup"),
            "payoff_chapter": props.get("payoff_chapter") or props.get("payoff"),
            "status": status,
        })

    mysteries = [f["seed"] for f in foreshadowing if f["status"] != "resolved"]
    for c in world.get("conflicts") or []:
        fact = str(c.get("fact") or "").strip()
        if fact:
            mysteries.append(fact[:120])
    mysteries = mysteries[:30]

    # 增量刷新：已初始化过 → 补缺失人物状态 / 图谱伏笔更多时刷新伏笔与谜团
    if was_initialized:
        changed = False
        if chars and not (current.get("characters_state") or []):
            current["characters_state"] = chars
            changed = True
        if len(foreshadowing) > len(current.get("foreshadowing") or []):
            current["foreshadowing"] = foreshadowing
            current["mysteries"] = mysteries
            changed = True
        if not changed:
            return False
        current["version"] = int(current.get("version") or 0)
        save_story_blueprint(db, story.id, current)
        db.commit()
        logger.info("《%s》蓝图增量刷新（%d 人物 / %d 伏笔）", story.title, len(chars), len(foreshadowing))
        return True

    # 图谱还没跑/无产物：不写入不标记，等完成后下次读蓝图自动初始化
    if not (world.get("characters") or world.get("foreshadowing")):
        return False

    chapters = story.chapters or []
    total_chapters = len(chapters)

    # spec：题材/总章数/每章目标字数（不动已有 pov/核心体验）
    spec = dict(current.get("spec") or {})
    spec.setdefault("genre", story.genre or "")
    spec.setdefault("total_chapters", total_chapters)
    spec.setdefault("target_words", story_service.get_bible_word_count(db, story.id) or 0)
    current["spec"] = spec

    # acts 章级规划：从大纲树补（仅有卷名/已有章规划则跳过写入）
    nodes = parse_outline(story.plots)
    vol_roots = [n for n in nodes if not n.get("parentId")]
    if vol_roots and not any((a.get("chapters") or []) for a in (current.get("acts") or [])):
        acts = []
        for v in vol_roots:
            chs = []
            for n in nodes:
                if n.get("parentId") == v.get("id"):
                    text = str(n.get("text") or "")
                    name, _, summary = text.partition("：")
                    chs.append({
                        "number": len(chs) + 1,
                        "name": name.strip()[:80],
                        "summary": summary.strip()[:200],
                        "story": "",
                    })
            acts.append({"name": str(v.get("text") or "").strip()[:60], "chapters": chs})
        if acts:
            current["acts"] = acts

    current["foreshadowing"] = foreshadowing
    current["mysteries"] = mysteries

    current["characters_state"] = chars
    current["initialized_from_analysis"] = True

    save_story_blueprint(db, story.id, current)
    db.commit()
    logger.info("已为《%s》初始化蓝图（%d 伏笔 / %d 谜团 / %d 人物状态）",
                story.title, len(foreshadowing), len(mysteries), len(chars))
    return True
