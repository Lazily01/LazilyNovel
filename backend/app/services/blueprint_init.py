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


def _as_int(v) -> int | None:
    """图谱侧章号可能是 None / "" / "12"，统一成 int 或 None。"""
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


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
            # 键名必须是 state —— 它是蓝图契约（见 _generate._BLUEPRINT_SYSTEM /
            # _materials / 前端 BlueprintModal）里唯一的读法。此前写的是
            # current_state，导致写作注入（anchors._build_blueprint_anchor 读
            # c["state"]）与前端蓝图弹窗对导入书**恒为空**：实测某导入书 16 条
            # 人物状态，有 state 的 0 条。
            chars.append({"name": name[:40], "state": summary[:300]})

    foreshadowing = []
    for f in world.get("foreshadowing") or []:
        seed = str(f.get("summary") or f.get("name") or "").strip()
        if not seed:
            continue
        # 状态取值是图谱侧枚举：pending / paid_off / dropped
        # （见 foreshadowing_service.get_foreshadowing_list 文档）。
        # 此前判的是 resolved/completed —— 与图谱实际取值不交集，于是已回收的
        # 伏笔在蓝图里仍算未回收，写作注入会反复提示「本章要回收」。
        raw = str(f.get("status") or f.get("latest_status") or "").strip().lower()
        if raw in ("paid_off", "resolved", "completed"):
            status = "resolved"
        elif raw == "dropped":
            continue  # 作者已废弃：不再进蓝图，免得反复提醒回收
        else:
            status = "live"
        # 埋设章取 first_chapter（图谱按章存事实，它就是该伏笔首次出现的章）。
        # 此前读 props["setup_chapter"] / props["setup"] —— 那是「作者规划」的键，
        # 图谱事实里根本没有（事实形状只有 name/status/content/related），于是恒为
        # None：伏笔埋收自检（_consistency）与「即将回收」预警对导入书全不触发。
        foreshadowing.append({
            "seed": seed[:120],
            "setup_chapter": _as_int(f.get("first_chapter")),
            "payoff": "",
            # 导入书没有「计划回收章」这一信息，留给作者/后续规划补 ——
            # 不猜，猜错会让注入误导作者。
            "payoff_chapter": None,
            "status": status,
        })

    mysteries = [f["seed"] for f in foreshadowing if f["status"] != "resolved"]
    for c in world.get("conflicts") or []:
        fact = str(c.get("fact") or "").strip()
        if fact:
            mysteries.append(fact[:120])
    mysteries = mysteries[:30]

    # 增量刷新：已初始化过 → 补缺失人物状态 / 图谱伏笔有实质改善时刷新
    if was_initialized:
        changed = False
        cur_chars = current.get("characters_state") or []
        # 旧格式（键写成了 current_state）一并重写为契约键，让库里的数据自愈
        if chars and (not cur_chars or any(c.get("current_state") for c in cur_chars)):
            current["characters_state"] = chars
            changed = True
        # 伏笔刷新判据：条数增加 **或** 缺失字段被补齐。
        # 只看条数会漏掉「内容修正」—— 图谱补齐了 setup_chapter、或状态枚举修正后，
        # 条数不变但旧数据仍是坏的（实测某导入书 50 条 setup_chapter 全为 None，
        # 而图谱侧 50 条全有 first_chapter，因条数相等而永远刷不到）。
        old_fw = current.get("foreshadowing") or []
        if (len(foreshadowing) > len(old_fw)
                or sum(1 for f in foreshadowing if f.get("setup_chapter"))
                > sum(1 for f in old_fw if f.get("setup_chapter"))):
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
