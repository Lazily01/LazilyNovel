# ─── 缺失章纲补全（增量 AI） ─────────────────────────
# 蓝图卷级只有卷名+范围、没有卷纲（goal/climax），或卷内章级为空/空占位——
# 手动触发补全：为缺失卷生成「卷纲 + 章纲」，已写章（有正文）不覆盖。
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.exceptions import UpstreamError
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import parse_llm_json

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
    missing: list[dict] = []
    for act in bp.get("acts") or []:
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
                    for c in chs:
                        if not isinstance(c, dict) or not c.get("number"):
                            continue
                        n = int(c["number"])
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
                for c in chs:
                    if not isinstance(c, dict) or not c.get("number"):
                        continue
                    n = int(c["number"])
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
                            "name": str(c.get("name") or ""),
                            "summary": str(c.get("summary") or ""),
                        }
                act["chapters"] = [existing[k] for k in sorted(existing)]
                filled += 1

    # 模型等待期间作者可能已修改蓝图；旧结果不得整行盖回去。
    if (get_story_bible(db, story_id) or {}) != bible:
        from app.exceptions import Conflict

        raise Conflict("故事圣经已更新，过期的自动章纲已跳过")
    save_story_blueprint(db, story_id, bp, base_version=base_version)
    db.commit()
    bp["_debug"] = {"filled": filled, "missing": [m["name"] for m in missing]}
    return bp
