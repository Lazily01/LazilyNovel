# ─── 缺失章纲补全（增量 AI） ─────────────────────────
# 蓝图卷级只有卷名+范围、没有卷纲（goal/climax），或卷内章级为空/空占位——
# 手动触发补全：为缺失卷生成「卷纲 + 章纲」，已写章（有正文）不覆盖。
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.exceptions import UpstreamError
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import parse_llm_json
from app.services.creation_contract import new_contract_id

# 自动补章一次只推进一个小批次。长篇的 total_chapters 是全书目标，
# 不是「本次必须一次生成完」的数量；否则 1000 章目标会直接卡死建书后台。
AUTO_CHAPTER_BATCH = 12

_COMPLETE_CHAPTERS_SYSTEM = """你是网文卷纲/章纲补全专家。给定作品的已有蓝图与缺失卷清单，为每个缺失卷生成「卷纲+章纲」JSON。

只输出 JSON：
{"卷名": {
   "goal": "本卷目标（40-80字，网文口语化，写清本卷主冲突与爽点走向）",
   "climax": "卷末高潮（30-60字，写清卷末爆点/大反转）",
   "chapters": [
     {"number": 章号, "name": "章名（网文标题风格）", "summary": "本章概要（20-40字：本章发生什么、埋什么钩子）"}
   ]
}}

规则：
- 只处理【缺失卷清单】中的卷；chapters 从卷 range 起止完整覆盖
- 严格贴合已有蓝图：全书主线、规则、已写章节事实、同书已有卷纲风格；不编造素材外设定
- 口语化、有网文味道（对仗/华丽辞藻尽量避免）
- 只输出 JSON，不要 markdown、不要解释"""


def _plain(chs: list | None, written: int) -> bool:
    """卷是否缺内容：无章级、或存在「未写且无概要」的章（已写章不算缺失）。"""
    if not chs:
        return True
    return any(
        not (c.get("summary") or "")
        for c in chs
        if isinstance(c, dict) and c.get("number") and (c.get("number") or 0) > written
    )


async def complete_missing_chapters(
    db: Session,
    story_id: int,
    cfg: TextModelConfig,
    *,
    expected_version: int | None = None,
) -> dict:
    """补全缺失卷纲+章纲（LLM，只补缺失卷；已写章不覆盖）。返回更新后的蓝图。"""

    from app.services.blueprint_service import (
        _collect_chapter_facts,
        get_story_blueprint,
        save_story_blueprint,
    )
    from app.services.story_service import get_story_bible

    bp = get_story_blueprint(db, story_id)
    if not bp:
        raise UpstreamError("蓝图不存在，请先生成创作蓝图")
    base_version = int(bp.get("version") or 0)
    if expected_version is not None and base_version != expected_version:
        from app.exceptions import Conflict

        raise Conflict("蓝图已被作者更新，过期的自动章纲已跳过")

    progress = bp.get("progress") or {}
    written = int(progress.get("written_chapters") or 0)

    # 收集缺失卷：只把「章纲缺失」当作需要 LLM 补全的信号。
    #
    # 2026-09 真实链路回归：蓝图 LLM 常不输出卷级 goal/climax（模型不严格遵循
    # schema），但 100 章章纲是齐的。旧判定把 goal 缺失也算作缺失，于是每次
    # 建书都白跑一次 10k token 的补全调用（实测 20 分钟以上才结束）。
    # 卷级 goal 只用于写章锚点的一行「本卷目标」，缺失不阻断写作，不值得为此
    # 触发重调用。需要补章纲时，那一次调用会顺带把 goal/climax 一起补上。
    # 首批只有 6 章、目标 12 章时，蓝图里没有「缺失卷」——下面的扫描会认为
    # 章纲完整而直接返回，建书后永远只有 6 章。先算出尾部占位卷名，扫描时
    # 跳过它，避免同一个占位卷被当成「已有缺失卷」再报一次。
    planned = 0
    for act in bp.get("acts") or []:
        volumes = act.get("volumes") or [act]
        planned += sum(
            len(vol.get("chapters") or [])
            for vol in volumes
            if isinstance(vol, dict)
        )
    total = int((bp.get("spec") or {}).get("total_chapters") or 0)
    tail_end = min(total, planned + AUTO_CHAPTER_BATCH) if total > planned else planned
    tail_name = f"第{planned + 1}~{tail_end}章 后续卷" if total > planned else ""

    missing: list[dict] = []
    for act in bp.get("acts") or []:
        if tail_name and act.get("name") == tail_name:
            continue
        vols = act.get("volumes") or []
        if vols:
            for vol in vols:
                if _plain(vol.get("chapters"), written):
                    rng = vol.get("range") or [0, 0]
                    missing.append({
                        "name": str(vol.get("name") or act.get("name") or ""),
                        "range": rng,
                        "has_chapters": bool(vol.get("chapters")),
                    })
        else:
            rng = act.get("range") or [0, 0]
            if _plain(act.get("chapters"), written):
                missing.append({
                    "name": str(act.get("name") or ""),
                    "range": rng,
                    "has_chapters": bool(act.get("chapters")),
                })

    if total > planned:
        start = planned + 1
        existing_tail = next(
            (
                act for act in bp.get("acts") or []
                if act.get("name") == tail_name
                and not act.get("chapters")
                and not act.get("volumes")
            ),
            None,
        )
        if existing_tail is None:
            bp.setdefault("acts", []).append({
                "name": tail_name,
                "volume_id": new_contract_id("vol"),
                "range": [start, tail_end],
                "goal": "",
                "climax": "",
                "chapters": [],
            })
        missing.append({"name": tail_name, "range": [start, tail_end], "has_chapters": False})
    if not missing:
        bp["_debug"] = {"missing": [], "hint": "no-missing"}
        return bp

    bible = get_story_bible(db, story_id) or {}
    premise = str(bp.get("premise") or "" or (bible.get("core_conflict") or "") if bible else "")
    rules = "；".join(str(r) for r in (bp.get("rules") or [])[:8])
    facts = _collect_chapter_facts(db, story_id, str(bp.get("length_type") or "long"))

    user_prompt = (
        f"【全书主线】{premise or '（无）'}\n"
        f"【规则】{rules or '（无）'}\n"
        f"【缺失卷清单】\n"
        + "\n".join(
            f"- {m['name']}（第{m['range'][0]}~{m['range'][1]}章）" for m in missing
        )
        + f"\n\n【已写章节事实】\n{facts[:4000]}"
    )

    raw = await complete_chat(
        [
            {"role": "system", "content": _COMPLETE_CHAPTERS_SYSTEM},
            {"role": "user", "content": user_prompt[:20_000]},
        ],
        cfg,
        timeout=180,
        max_tokens=10_000,
    )
    if not raw:
        raise UpstreamError("章纲补全返回空内容，请重试")

    data = parse_llm_json(raw, expect=dict)

    def _norm(s: str) -> str:
        return re.sub(r"[（(].*?[)）]|[\s·—]", "", str(s))

    # 卷名模糊匹配
    def _pick(key: str) -> dict:
        norm = _norm(key)
        for k, v in (data.items() if isinstance(data, dict) else []):
            kn = _norm(k)
            if norm and (norm in kn or kn in norm):
                return v if isinstance(v, dict) else {}
        # 模型常给后续卷换一个更文学的名字（「暗流卷」），与缺失清单里的
        # 「第7~12章 后续卷」对不上。只补一卷时，返回结果也只可能有一项，
        # 直接用它，避免补齐了却在合并时被丢掉。
        if len(missing) == 1 and isinstance(data, dict) and len(data) == 1:
            only = next(iter(data.values()))
            return only if isinstance(only, dict) else {}
        return {}

    filled = 0
    for act in bp.get("acts") or []:
        vols = act.get("volumes") or []
        if vols:
            for vol in vols:
                if not vol.get("goal") or not vol.get("climax") or _plain(vol.get("chapters"), written):
                    entry = _pick(str(vol.get("name") or act.get("name") or ""))
                    if not entry:
                        continue
                    if not vol.get("goal") and entry.get("goal"):
                        vol["goal"] = str(entry["goal"])[:300]
                    if not vol.get("climax") and entry.get("climax"):
                        vol["climax"] = str(entry["climax"])[:300]
                    # 章级合并：已写章（number<=written）不覆盖；未写空章补 name/summary
                    chs = entry.get("chapters") or []
                    existing = {
                        int(c["number"]): c
                        for c in (vol.get("chapters") or [])
                        if isinstance(c, dict) and c.get("number")
                    }
                    lo, hi = (vol.get("range") or [0, 0])[:2]
                    for c in chs:
                        if not isinstance(c, dict) or not c.get("number"):
                            continue
                        n = int(c["number"])
                        if lo and hi and not (int(lo) <= n <= int(hi)):
                            # 模型必须只补当前缺失卷的范围；越过 range 的章节
                            # 会让后续卷重复/虚增，直接丢掉。
                            continue
                        e = existing.get(n) or {}
                        if n <= written:
                            existing.setdefault(n, {
                                "number": n,
                                "name": str(e.get("name") or ""),
                                "summary": str(e.get("summary") or ""),
                            })
                            continue
                        if not (e.get("name") or e.get("summary")):
                            existing[n] = {
                                "number": n,
                                "chapter_id": new_contract_id("ch"),
                                "name": str(c.get("name") or ""),
                                "summary": str(c.get("summary") or ""),
                            }
                    vol["chapters"] = [existing[k] for k in sorted(existing)]
                    filled += 1
        else:
            if not act.get("goal") or not act.get("climax") or _plain(act.get("chapters"), written):
                entry = _pick(str(act.get("name") or ""))
                if not entry:
                    continue
                if not act.get("goal") and entry.get("goal"):
                    act["goal"] = str(entry["goal"])[:300]
                if not act.get("climax") and entry.get("climax"):
                    act["climax"] = str(entry["climax"])[:300]
                chs = entry.get("chapters") or []
                existing = {
                    int(c["number"]): c
                    for c in (act.get("chapters") or [])
                    if isinstance(c, dict) and c.get("number")
                }
                lo, hi = (act.get("range") or [0, 0])[:2]
                for c in chs:
                    if not isinstance(c, dict) or not c.get("number"):
                        continue
                    n = int(c["number"])
                    if lo and hi and not (int(lo) <= n <= int(hi)):
                        continue
                    e = existing.get(n) or {}
                    if n <= written:
                        existing.setdefault(n, {
                            "number": n,
                            "name": str(e.get("name") or ""),
                            "summary": str(e.get("summary") or ""),
                        })
                        continue
                    if not (e.get("name") or e.get("summary")):
                        existing[n] = {
                            "number": n,
                            "chapter_id": new_contract_id("ch"),
                            "name": str(c.get("name") or ""),
                            "summary": str(c.get("summary") or ""),
                        }
                act["chapters"] = [existing[k] for k in sorted(existing)]
                filled += 1

    planned_after = 0
    for act in bp.get("acts") or []:
        for vol in (act.get("volumes") or [act]):
            if isinstance(vol, dict):
                planned_after += len(vol.get("chapters") or [])
    bp.setdefault("spec", {})["planned_chapters"] = planned_after

    # 模型没给出可用章纲时，不要把占位后续卷留在蓝图里（否则大纲页会多一个空卷）。
    if tail_name:
        bp["acts"] = [
            act for act in (bp.get("acts") or [])
            if not (
                act.get("name") == tail_name
                and not act.get("chapters")
                and not act.get("volumes")
            )
        ]

    # 模型等待期间作者可能已修改蓝图；旧结果不得整行盖回去。
    if (get_story_bible(db, story_id) or {}) != bible:
        from app.exceptions import Conflict

        raise Conflict("故事圣经已更新，过期的自动章纲已跳过")
    save_story_blueprint(db, story_id, bp, base_version=base_version)
    _sync_contract_from_blueprint(db, story_id, bp)
    db.commit()
    try:
        _append_tail_to_outline(db, story_id, bp, tail_name)
    except Exception:  # noqa: BLE001 大纲树补齐失败不影响蓝图本体
        import logging

        logging.getLogger(__name__).warning("后续卷章同步大纲树失败 story=%s", story_id, exc_info=True)
    bp["_debug"] = {"filled": filled, "missing": [m["name"] for m in missing]}
    return bp


def _sync_contract_from_blueprint(db: Session, story_id: int, bp: dict) -> None:
    """补章后把新增章的身份写回故事圣经契约。"""
    from app.services.creation_contract import attach_creation_contract, volumes_from_blueprint
    from app.services.creation_profiles import PROFILES
    from app.services.story_service import get_story_bible, save_story_bible
    from shared.models.story import Story

    bible = get_story_bible(db, story_id)
    if not isinstance(bible, dict):
        return
    story = db.get(Story, story_id)
    profile = PROFILES.get((story.length_type if story else None) or "long") or PROFILES["long"]
    updated = attach_creation_contract(
        bible,
        volumes_from_blueprint(bp),
        profile=profile,
    )
    save_story_bible(db, story_id, updated)


def _append_tail_to_outline(db: Session, story_id: int, bp: dict, tail_name: str) -> None:
    """把后台补出来的后续卷追加到 story.plots（只追加，不覆盖作者已有节点）。"""
    if not tail_name:
        return
    from app.services.outline_service import parse_outline, serialize_outline
    from shared.models.story import Story

    story = db.get(Story, story_id)
    if story is None:
        return
    existing = parse_outline(story.plots)
    if not existing:
        # 空 plots 由 sync_outline_from_blueprint 全量补，避免这里造两份。
        return
    tail_act = next(
        (act for act in bp.get("acts") or [] if act.get("name") == tail_name),
        None,
    )
    if not tail_act or not tail_act.get("chapters"):
        return
    existing_numbers = {
        int(m.group(1))
        for node in existing
        if (m := re.search(r"第\s*(\d+)\s*章", str(node.get("text") or "")))
    }
    vol_id = next(
        (str(node.get("id")) for node in existing if str(node.get("text") or "").strip() == tail_name),
        str(tail_act.get("volume_id") or f"bp_tail_{len(existing)}"),
    )
    new_nodes: list[dict] = []
    if not any(str(node.get("text") or "").strip() == tail_name for node in existing):
        new_nodes.append({
            "id": vol_id, "text": tail_name, "order": len(existing), "parentId": None,
        })
    for chapter in tail_act.get("chapters") or []:
        try:
            number = int(chapter.get("number") or 0)
        except (TypeError, ValueError):
            continue
        if not number or number in existing_numbers:
            continue
        name = str(chapter.get("name") or "").strip()
        summary = str(chapter.get("summary") or "").strip()
        text = f"{name}：{summary}" if summary else name
        if not text:
            continue
        new_nodes.append({
            "id": str(chapter.get("chapter_id") or f"bp_tail_c{number}"),
            "text": text,
            "order": len(existing) + len(new_nodes),
            "parentId": vol_id,
        })
    if new_nodes:
        story.plots = serialize_outline([*existing, *new_nodes])
        db.commit()
