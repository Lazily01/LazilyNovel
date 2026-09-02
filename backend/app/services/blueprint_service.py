"""
创作蓝图生成服务。

蓝图 = 作品级「写作操作系统」：作者意图 + 写作状态的结构化对象。
生成输入三源合一：故事圣经（设定）+ 大纲树（规划）+ 已写章节事实（现实）。
三形态适配：
- 长篇 long：acts 三层（篇 → 卷 → 章），卷级有目标/高潮/入口
- 短剧 script：acts 一层（阶段 → 集），桥接骨架五件套的集梗概
- 短篇 short：无 acts，progress 直接锚章节
一次 LLM 调用产出完整蓝图 JSON，失败不阻塞写作（写作链路有既有锚点兜底）。
"""
from __future__ import annotations

import json
import re

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services.story_service import empty_blueprint, get_story_bible
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

logger = get_logger("services.blueprint")

_BLUEPRINT_SYSTEM = """你是长篇小说创作蓝图整理专家。根据给定的素材，输出一份完整的创作蓝图 JSON。

蓝图 JSON 结构（字段全部输出，没有素材的用空值）：
{
  "version": 1,
  "length_type": "long|short|script",
  "spec": {"genre": "题材", "total_chapters": 0, "target_words": 0, "pov": "视角", "core_experience": "核心体验一句话"},
  "premise": "一句话主线",
  "mysteries": ["长线谜团，逐条"],
  "rules": ["世界观铁律/能力规则/禁忌，逐条"],
  "acts": [
    {"name": "篇名", "range": [起,止], "line": "本篇主线", "opponents": "主要对手",
     "cost": "主角代价", "climax": "篇末爆点",
     "volumes": [
       {"name": "卷名", "range": [起,止], "goal": "卷目标", "climax": "卷末高潮", "next_entry": "下一卷入品",
        "chapters": [{"number": 1, "name": "章名", "summary": "一章一句话概要"}]}
     ]}
  ],
  "foreshadowing": [{"seed": "伏笔", "setup_chapter": 埋设章或null, "payoff": "回收方式", "payoff_chapter": 回收章或null, "status": "pending"}],
  "beats": [
    {"volume": "卷名", "segments": [{"range": "1-5", "start": 8, "end": 8, "emotion": "主情绪", "turn": "价值转折", "cost": "代价与信息变化"}]}
  ],
  "characters_state": [{"name": "角色", "state": "当前状态"}],
  "ability_state": [{"ability": "能力", "limit": "限制", "cost": "代价"}],
  "progress": {
    "written_chapters": 已写章节数, "current_act": "当前篇", "current_volume": "当前卷",
    "next_entry": "下一章方向", "next_goals": ["近期目标"], "forbidden": ["禁止提前事项"]
  },
  "discipline": ["创作纪律，逐条"]
}

结构规则：
- long 长篇：acts 用「篇→卷→章」三层；range 为章节区间
- script 短剧：acts 用「阶段→集」两层（chapters 即集），volumes 字段留空数组或省去
- short 短篇：acts 空数组，progress 直接锚章节
- 已写的章节在 progress.written_chapters 与 characters_state 中体现
- 严格忠实于素材，不编造素材里没有的设定；素材缺失的字段用空值

只输出 JSON 对象本身，不要 markdown 代码块、不要任何解释。"""


def _collect_chapter_facts(db: Session, story_id: int, length_type: str) -> str:
    """已写章节事实：标题+字数清单 + 最后几章正文摘要（当前状态）。"""
    from app.models.chapter import Chapter

    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    if not chapters:
        return "（暂无已写章节）"

    lines: list[str] = []
    for ch in chapters:
        content = re.sub(r"<[^>]+>", "", ch.novel_content or "")
        title = ch.title or ""
        lines.append(f"第{ch.chapter_number}章 {title}（{len(content)}字）")
    facts = "\n".join(lines)

    # 最后 3 章正文摘要：给蓝图提供「现在写到哪了」的实际状态
    tail: list[str] = []
    for ch in chapters[-3:]:
        content = re.sub(r"<[^>]+>", "", ch.novel_content or "")
        if content.strip():
            tail.append(f"【第{ch.chapter_number}章 {ch.title or ''} 结尾摘录】\n{content[-400:]}")
    if tail:
        facts += "\n\n" + "\n\n".join(tail)
    return facts


def _collect_outline_text(story_id: int, db: Session) -> str:
    from app.models.story import Story
    from app.services.outline_service import parse_outline

    story = db.get(Story, story_id)
    nodes = parse_outline(story.plots) if story else []
    if not nodes:
        return "（无大纲素材）"
    lines: list[str] = []
    for n in nodes:
        prefix = "" if n.get("parentId") is None else "  - "
        lines.append(f"{prefix}{n.get('text', '')}")
    return "\n".join(lines)


def blueprint_from_materials(
    bible: dict | None,
    volumes: list[dict],
    chapter_lengths: list[int],
    length_type: str = "long",
    target_words: int | None = None,
) -> dict:
    """零 LLM 的确定性同步：把已有素材（圣经/大纲卷章/章节字数）填进蓝图骨架。

    导入书时调用——作者粘贴的规划立即可用；AI 生成（generate_blueprint）作为后续增强。
    三形态：long 篇→卷→章；short/script 单 act 平铺章（短剧的章=集）。
    """
    blueprint = empty_blueprint(length_type)

    if bible:
        protagonist = bible.get("protagonist") or {}
        blueprint["premise"] = str(bible.get("core_conflict") or "")[:300]
        blueprint["rules"] = [str(r)[:300] for r in (bible.get("world_rules") or [])][:30]
        blueprint["spec"]["genre"] = str(bible.get("platform") or "")[:40]
        if protagonist.get("name"):
            blueprint["characters_state"].append(
                {"name": str(protagonist["name"])[:40], "state": str(protagonist.get("starting_state") or "")[:200]}
            )
        for c in (bible.get("supporting_cast") or []):
            if isinstance(c, dict) and c.get("name"):
                blueprint["characters_state"].append(
                    {"name": str(c["name"])[:40], "state": str(c.get("role") or "")[:200]}
                )
        for f in (bible.get("foreshadowing_plan") or []):
            if isinstance(f, dict) and f.get("seed"):
                blueprint["foreshadowing"].append({
                    "seed": str(f["seed"])[:200],
                    "setup_chapter": f.get("setup_chapter"),
                    "payoff": str(f.get("payoff") or "")[:200],
                    "payoff_chapter": f.get("payoff_chapter"),
                    "status": "pending",
                })
        if bible.get("style_notes"):
            blueprint["discipline"].append(str(bible["style_notes"])[:500])

    # 卷章 → acts（长篇：卷即 act；短篇：章节平铺进一个 act）
    chapters_flat: list[dict] = []
    acts: list[dict] = []
    for vi, vol in enumerate(volumes, 1):
        if not isinstance(vol, dict):
            continue
        vol_chapters = [
            {
                "number": int(ch.get("number") or 0),
                "name": str(ch.get("name") or ""),
                "summary": str(ch.get("summary") or ""),
                "story": str(ch.get("summary") or ""),
            }
            for ch in (vol.get("chapters") or [])
            if isinstance(ch, dict)
        ]
        chapters_flat.extend(vol_chapters)
        if length_type == "long":
            acts.append({
                "name": str(vol.get("volume") or f"第{vi}卷"),
                "range": [vol_chapters[0]["number"], vol_chapters[-1]["number"]] if vol_chapters else [0, 0],
                "line": "",
                "opponents": "",
                "cost": "",
                "climax": str(vol.get("climax") or ""),
                "volumes": [{
                    "name": str(vol.get("volume") or f"第{vi}卷"),
                    "range": [vol_chapters[0]["number"], vol_chapters[-1]["number"]] if vol_chapters else [0, 0],
                    "goal": "",
                    "climax": str(vol.get("climax") or ""),
                    "next_entry": "",
                    "chapters": vol_chapters,
                }],
            })
    if length_type != "long" and chapters_flat:
        acts.append({
            "name": "全集" if length_type == "script" else "正文",
            "range": [chapters_flat[0]["number"], chapters_flat[-1]["number"]],
            "line": "",
            "opponents": "",
            "cost": "",
            "climax": "",
            "volumes": [],
            "chapters": chapters_flat,
        })
    blueprint["acts"] = acts

    if chapter_lengths:
        blueprint["spec"]["total_chapters"] = len(chapter_lengths)
        if target_words is None:
            from app.services.story_service import estimate_chapter_word_target

            target_words = estimate_chapter_word_target(chapter_lengths)
    blueprint["spec"]["target_words"] = target_words or 0
    blueprint["progress"]["written_chapters"] = len(chapter_lengths)
    return blueprint


async def generate_blueprint(
    db: Session,
    story_id: int,
    cfg: TextModelConfig,
    length_type: str = "long",
) -> dict:
    """三源合一生成创作蓝图（圣经 + 大纲 + 已写事实）。"""
    import json

    bible = get_story_bible(db, story_id)
    outline_text = _collect_outline_text(story_id, db)
    facts_text = _collect_chapter_facts(db, story_id, length_type)

    bible_text = json.dumps(bible, ensure_ascii=False) if bible else "（无设定素材）"
    user_prompt = (
        f"【作品形态】{length_type}\n\n"
        f"【故事圣经】\n{bible_text}\n\n"
        f"【大纲】\n{outline_text}\n\n"
        f"【已写章节事实】\n{facts_text}"
    )

    raw = await complete_chat(
        [
            {"role": "system", "content": _BLUEPRINT_SYSTEM},
            {"role": "user", "content": user_prompt[:60_000]},
        ],
        cfg,
        timeout=240,
        max_tokens=12_000,
    )
    if not raw:
        raise UpstreamError("蓝图生成返回空内容，请稍后重试")

    try:
        data = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        raise UpstreamError("蓝图生成返回的不是有效 JSON，请重试") from exc

    # 归一化：深合并（progress 逐字段保底），length_type 以作品为准
    blueprint = empty_blueprint(length_type)
    _merge_blueprint(blueprint, data)
    blueprint["version"] = 1
    blueprint["length_type"] = length_type
    return normalize_blueprint(blueprint)


def normalize_blueprint(blueprint: dict) -> dict:
    """契约形态归一：long 的旧数据 acts[].chapters 迁移为 acts[].volumes[].chapters。

    读取时调用（不落库）：唯一形态 long → 篇→卷→章；short/script → 单 act 平铺。
    已有 volumes 时旧 chapters 按章号去重并入首个卷，不丢数据。
    """
    if blueprint.get("length_type") != "long":
        return blueprint
    for act in blueprint.get("acts") or []:
        flat = act.get("chapters") or []
        if not flat:
            continue
        volumes = act.get("volumes") or []
        if not volumes:
            act["volumes"] = [{
                "name": act.get("name") or "",
                "range": act.get("range") or [0, 0],
                "goal": "",
                "climax": act.get("climax") or "",
                "next_entry": "",
                "chapters": flat,
            }]
        else:
            first = volumes[0]
            current = first.get("chapters") or []
            existing = {c.get("number") for c in current}
            first["chapters"] = current + [c for c in flat if c.get("number") not in existing]
        del act["chapters"]
    return blueprint


def _contract_chapters(act: dict, length_type: str) -> list[dict]:
    """契约形态的章级大纲：long 取 acts[].volumes[].chapters，其余取 acts[].chapters。"""
    if length_type == "long":
        chapters: list[dict] = []
        for vol in act.get("volumes") or []:
            chapters.extend(vol.get("chapters") or [])
        return chapters
    return act.get("chapters") or []


# ─── 章故事批量补齐：为每章生成「这章要讲什么故事」（防跑偏核心） ─────────
_STORY_SYSTEM = """你是网文写作助手，为作者把规划拆解成「每一章要讲什么故事」。

任务：给定一卷的章节规划（每章：章名 + 概要 + 所在卷目标/对手/高潮），为其中每一章写 2~4 句「这一章要讲什么」。

要求：
- 逐一输出，每章一段，段首用「第X章：」开头（X 是章号），如：第1章：……（本章故事）
- 直接描述本章剧情：主角在做什么、发生什么、情绪走向、结尾钩子
- 口语化、可读；不要出现「节拍/伏笔/锚点/章节概览」等系统词
- 严格基于给定信息；该章信息太少时，根据卷目标合理补一句方向，不要编造
- 不要 markdown、不要代码块、不要任何解释"""


def _parse_story_block(raw: str, order: list[int] | None = None) -> dict[str, str]:
    """解析「第X章：……」分块文本 → {章号: 故事}。

    兼容三种输出：JSON；带「第X章：」前缀；纯段落顺序对应（LLM不稳定时兜底）。
    """
    import re as _re

    text = raw.strip()
    # 1) JSON
    if text.startswith("{") or text.startswith("```"):
        cleaned = text
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`").removeprefix("json").strip()
        try:
            data = json.loads(cleaned)
            if isinstance(data, dict):
                return {str(k): str(v).strip() for k, v in data.items() if str(v).strip()}
        except (json.JSONDecodeError, TypeError):
            pass
    # 2) 带「第X章：」前缀
    out: dict[str, str] = {}
    for m in _re.finditer(r"第\s*(\d+)\s*章[：:]\s*([\s\S]*?)(?=第\s*\d+\s*章[：:]|$)", text):
        num = m.group(1)
        body = m.group(2).strip()
        if body:
            out.setdefault(num, body)
    if out:
        return out
    # 3) 纯段落顺序对应（按空行/换行分组）
    if order:
        paras = [p.strip() for p in _re.split(r"\n\s*\n", text) if p.strip()]
        if len(paras) >= 1:
            return {str(order[i]): paras[i] for i in range(min(len(paras), len(order)))}
    return out


async def backfill_chapter_stories(
    db: Session,
    story_id: int,
    cfg: TextModelConfig,
) -> int:
    """为蓝图中所有缺 story 的章节批量生成故事（按卷分组一次 LLM 调用），返回补齐章数。

    建书/生成蓝图后调用：让「每章要讲什么」成为规划的固有部分；
    写章锚点会注入本章 story，作者在进度图点击也只是查看（零 LLM）。
    """
    import json as _json

    from app.services.story_service import get_story_blueprint, save_story_blueprint

    bp = get_story_blueprint(db, story_id)
    if not bp:
        return 0

    acts = bp.get("acts") or []
    if not acts:
        return 0

    # 收集缺 story 的章（契约形态：long 读 act.volumes[].chapters，其余读 act.chapters）
    length_type = bp.get("length_type") or "long"
    missing: list[dict] = []  # {act, vi, i, number, name, summary}（vi 仅 long 存在）
    for ai, act in enumerate(acts):
        if length_type == "long":
            for vi, vol in enumerate(act.get("volumes") or []):
                for ci, c in enumerate(vol.get("chapters") or []):
                    if not c.get("story") and c.get("number") is not None:
                        missing.append({"act": ai, "vi": vi, "i": ci, **c})
        else:
            for ci, c in enumerate(act.get("chapters") or []):
                if not c.get("story") and c.get("number") is not None:
                    missing.append({"act": ai, "i": ci, **c})
    if not missing:
        return 0

    # 按卷分组（每卷一次 LLM，控制输出规模）
    groups: dict[str, list[dict]] = {}
    for m in missing:
        act = acts[m["act"]]
        vol_name = str(act.get("name") or "")
        if "vi" in m:
            vol_name = str((act.get("volumes") or [])[m["vi"]].get("name") or "")
        key = f"{m['act']}|{vol_name}"
        groups.setdefault(key, []).append(m)

    done = 0
    for key, items in groups.items():
        ai, vol_name = key.split("|", 1)
        act = acts[int(ai)]
        payload = {
            "vol": vol_name,
            "act": {
                "name": act.get("name"),
                "theme": act.get("theme") or act.get("line"),
                "opponents": act.get("opponents"),
                "cost": act.get("cost"),
                "climax": act.get("climax"),
            },
            "chapters": [
                {"number": m.get("number"), "name": m.get("name"), "summary": m.get("summary") or ""}
                for m in sorted(items, key=lambda x: x.get("number") or 0)
            ],
        }
        raw = await complete_chat(
            [
                {"role": "system", "content": _STORY_SYSTEM},
                {"role": "user", "content": _json.dumps(payload, ensure_ascii=False)[:12_000]},
            ],
            cfg,
            timeout=120,
            max_tokens=4_000,
        )
        if not raw:
            continue
        order = [int(m.get("number") or 0) for m in sorted(items, key=lambda x: x.get("number") or 0)]
        data = _parse_story_block(raw, order)
        if not data:
            continue

        for m in items:
            story = str(data.get(str(m.get("number"))) or "").strip()
            if not story:
                continue
            if "vi" in m:
                ((acts[m["act"]].get("volumes") or [])[m["vi"]].get("chapters") or [])[m["i"]]["story"] = story[:600]
            else:
                (acts[m["act"]].get("chapters") or [])[m["i"]]["story"] = story[:600]
            done += 1

    if done:
        save_story_blueprint(db, story_id, bp)
    return done


# ─── 章故事：第N章「要讲什么故事」（LLM 2~4句，缓存进蓝图） ─────────
_STORY_SYSTEM = """你是网文写作助手。基于作者提供的创作蓝图与大纲，用中文写「第N章要讲什么故事」。

要求：
- 2~4句，直接描述本章剧情：主角在做什么、发生什么、情绪走向、结尾钩子
- 口语化、可读，不是大纲术语；不要出现「节拍/伏笔/锚点」等系统词
- 严格基于提供的信息，缺失就点明「本章尚未在规划中详细展开」并给合理方向
- 只输出故事本身，不要标题、不要序号、不要 markdown"""


async def generate_chapter_story(
    db: Session,
    story_id: int,
    chapter: int,
    cfg: TextModelConfig,
    length_type: str = "long",
    force: bool = False,
) -> str:
    """生成并缓存第N章的故事概要（契约形态：long 写入 acts[].volumes[].chapters[].story）。

    force=True 跳过缓存直接重新生成（「重新生成」按钮用）。
    """
    import json

    # 已缓存直接返回
    from app.services.story_service import get_story_blueprint, save_story_blueprint

    bp = get_story_blueprint(db, story_id) or {}
    length_type = bp.get("length_type") or length_type
    if not force:
        for act in bp.get("acts") or []:
            for c in _contract_chapters(act, length_type):
                if c.get("number") == chapter and c.get("story"):
                    return str(c["story"])

    outline_text = _collect_outline_text(story_id, db)
    # 该章所在卷的上下文：卷名/目标/高潮 + 相邻章名 让故事更连贯
    ctx: dict = {"chapter": chapter, "outline": outline_text}
    for act in bp.get("acts") or []:
        rng = act.get("range") or [0, 0]
        if rng[0] <= chapter <= rng[1]:
            ctx["act"] = {
                "name": act.get("name"),
                "theme": act.get("theme") or act.get("line"),
                "opponents": act.get("opponents"),
                "cost": act.get("cost"),
                "climax": act.get("climax"),
            }
            chs = _contract_chapters(act, length_type)
            same = [c for c in chs if abs((c.get("number") or 0) - chapter) <= 1]
            ctx["nearby"] = [{"number": c.get("number"), "name": c.get("name"), "summary": c.get("summary")} for c in same]
            break
    ctx["beats"] = [
        {"volume": b.get("volume"), "segments": b.get("segments")}
        for b in (bp.get("beats") or [])
        if b.get("volume") and any(
            _range_contains(s.get("range"), chapter) for s in (b.get("segments") or [])
        )
    ]

    raw = await complete_chat(
        [
            {"role": "system", "content": _STORY_SYSTEM},
            {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)[:8_000]},
        ],
        cfg,
        timeout=90,
        max_tokens=800,
    )
    story_text = (raw or "").strip()
    if not story_text:
        raise UpstreamError("章故事生成返回空内容，请稍后重试")

    # 缓存进蓝图（原地更新，不堆版本）
    for act in bp.get("acts") or []:
        for c in _contract_chapters(act, length_type):
            if c.get("number") == chapter:
                c["story"] = story_text[:600]
                save_story_blueprint(db, story_id, bp)
                break
    return story_text


def save_chapter_story(db: Session, story_id: int, chapter: int, story: str) -> bool:
    """作者编辑的单章故事写入蓝图（契约形态定位，story 截断 600）。"""
    from app.services.story_service import get_story_blueprint, save_story_blueprint

    bp = get_story_blueprint(db, story_id)
    if not bp:
        return False
    length_type = bp.get("length_type") or "long"
    for act in bp.get("acts") or []:
        for c in _contract_chapters(act, length_type):
            if c.get("number") == chapter:
                c["story"] = story[:600]
                save_story_blueprint(db, story_id, bp)
                return True
    return False


def _range_contains(rng: str | list | tuple | None, chapter: int) -> bool:
    """节拍 range 如 '1-5' 或 [1, 5]。"""
    if rng is None:
        return False
    if isinstance(rng, (list, tuple)) and len(rng) >= 2:
        return rng[0] <= chapter <= rng[1]
    s = str(rng)
    if "-" in s:
        a, b = s.split("-", 1)
        try:
            return int(a) <= chapter <= int(b)
        except ValueError:
            return False
    return False


# ─── 连续性自检：写完章零 LLM 对照蓝图（伏笔埋收是否兑现） ─────────
def _seed_hit(body: str, seed: str) -> bool:
    """伏笔关键词是否出现在正文（3-gram 滑动，容忍轻微改写）。"""
    for i in range(0, max(1, len(seed) - 2)):
        gram = seed[i:i + 3]
        if len(gram) >= 2 and gram in body:
            return True
    return False


def check_chapter_consistency(body: str, bp: dict, chapter_number: int) -> list[str]:
    """写完章后零 LLM 对照蓝图：本章该埋/该收的伏笔是否真的写了。

    返回警告列表（不阻塞写作，附在写完结果里给作者/对话 agent）。
    """
    warnings: list[str] = []
    for f in bp.get("foreshadowing") or []:
        seed = str(f.get("seed") or "").strip()
        if not seed:
            continue
        setup = f.get("setup_chapter")
        payoff = f.get("payoff_chapter")
        status = str(f.get("status") or "")
        if setup == chapter_number and not _seed_hit(body, seed):
            warnings.append(f"本章应埋伏笔「{seed[:12]}」但正文未见")
        if payoff == chapter_number and status != "resolved" and not _seed_hit(body, seed):
            warnings.append(f"本章应回收伏笔「{seed[:12]}」但正文未见")
    return warnings


def check_chapter_story_adherence(body: str, bp: dict, chapter_number: int) -> list[str]:
    """写完章后零 LLM 对照蓝图「本章要讲的故事」：故事要点是否真的写了。

    按句子级检测（story 按中文标点切句，每句再用 3-gram 细测）：
    句子级命中率 <60% 视为跑偏。容忍轻微改写（3-gram 滑动）。
    故事为空（未规划）→ 跳过，不打扰作者。
    """
    import re as _re

    length_type = bp.get("length_type") or "long"
    story = ""
    for act in bp.get("acts") or []:
        for c in _contract_chapters(act, length_type):
            if c.get("number") == chapter_number:
                story = str(c.get("story") or "").strip()
                break
        if story:
            break
    if not story or len(story) < 6:
        return []
    # 句子级：按中文标点切句，长句太长时再取前 3 个 3-gram 采样
    sentences = [s for s in _re.split(r"[，。！？；、\n]", story) if len(s.strip()) >= 3]
    if not sentences:
        sentences = [story]
    hit = sum(1 for s in sentences if any(s[i:i + 3] in body for i in range(0, max(1, len(s) - 2))))
    if hit / len(sentences) < 0.6:
        return [f"本章故事「{story}」在正文中未见体现——若作者要补，请按此故事定向补写相关段落"]
    return []
def upgrade_blueprint_to_long(bp: dict) -> dict:
    """短篇 → 长篇：平铺章按阈值自动分卷，启用篇→卷→章三层。"""
    from app.core.config import settings

    if bp.get("length_type") == "long":
        return bp
    flat: list[dict] = []
    for act in bp.get("acts") or []:
        flat.extend(act.get("chapters") or [])
    if not flat:
        bp["acts"] = []
    else:
        size = settings.long_upgrade_volume_size
        acts: list[dict] = []
        for i in range(0, len(flat), size):
            chunk = flat[i:i + size]
            acts.append({
                "name": f"第{i // size + 1}篇",
                "range": [chunk[0]["number"], chunk[-1]["number"]],
                "line": "",
                "opponents": "",
                "cost": "",
                "climax": "",
                "volumes": [{
                    "name": f"第{i // size + 1}卷",
                    "range": [chunk[0]["number"], chunk[-1]["number"]],
                    "goal": "",
                    "climax": "",
                    "next_entry": "",
                    "chapters": chunk,
                }],
            })
        bp["acts"] = acts
    bp["length_type"] = "long"
    return bp


def downgrade_blueprint_to_short(bp: dict) -> dict:
    """长篇 → 短篇：卷章结构折叠回单 act 平铺。"""
    if bp.get("length_type") == "short":
        return bp
    flat: list[dict] = []
    for act in bp.get("acts") or []:
        for vol in act.get("volumes") or []:
            flat.extend(vol.get("chapters") or [])
    if flat:
        bp["acts"] = [{
            "name": "正文",
            "range": [flat[0]["number"], flat[-1]["number"]],
            "line": "",
            "opponents": "",
            "cost": "",
            "climax": "",
            "volumes": [],
            "chapters": flat,
        }]
    else:
        bp["acts"] = []
    bp["length_type"] = "short"
    return bp


# ─── 蓝图材料解析：多份创作材料 → 蓝图 JSON（零正则，LLM） ─────────

_BLUEPRINT_PARSE_SYSTEM = """你是网文创作蓝图整理专家。作者会粘贴多份创作材料（总体结构、卷章大纲、情绪节拍表、角色档案、进度汇总等），请把它们整理成一份完整的创作蓝图 JSON。

蓝图 = 作者的未来规划 + 当前写作状态。区分三层：
- 蓝图只收「规划与状态」：规格/主线/篇纲(acts)/节拍(beats)/伏笔埋收计划(foreshadowing)/人物当前状态/能力当前状态/进度/禁止提前/纪律
- 静态角色DNA（性格、弧线、恐惧、渴望、小动作）不进蓝图，属于故事圣经——本解析忽略或仅用于填充人物「当前状态」一句话
- 不编造原文没有的信息；缺失字段用空值

JSON 结构（全部输出）：
{
  "version": 1,
  "length_type": "long",
  "spec": {"genre": "题材", "total_chapters": 总章数, "target_words": 单章目标字数, "pov": "视角", "core_experience": "核心体验一句话"},
  "premise": "一句话主线",
  "mysteries": ["长线谜团，逐条"],
  "rules": ["世界核心规则/铁律，逐条（来自总体结构的规则部分）"],
  "acts": [
    {"name": "卷名", "range": [起,止], "theme": "场域与核心命题", "opponents": "主要对手",
     "cost": "主角代价", "climax": "卷末爆点与入口",
     "chapters": [{"number": 1, "name": "章名", "summary": "一章概要", "story": "这章要讲什么故事：2~4句（优先用材料里该章的一句话剧情扩写；材料没有就空字符串）"}]}
  ],
  "beats": [
    {"volume": "卷名", "segments": [{"range": "1-5", "start": 8, "end": 8, "emotion": "主情绪", "turn": "价值转折", "cost": "代价与信息变化"}]}
  ],
  "foreshadowing": [{"seed": "伏笔", "setup_chapter": 埋设章或null, "payoff": "回收方式", "payoff_chapter": 回收章或null, "status": "live/pending/unset"}],
  "characters_state": [{"name": "角色名", "state": "当前状态一句话（来自进度汇总/大纲，不是性格百科）"}],
  "aliases": {"角色规范名": ["别名1", "简称2"]},
  "ability_state": [{"ability": "能力名", "limit": "限制", "cost": "代价", "status": "当前状态（如 已确认未使用/已使用N次）"}],
  "progress": {
    "written_chapters": 已写章数, "current_act": "当前篇/卷名", "current_volume": "当前卷名",
    "next_entry": "下一章标题+一句话方向", "next_goals": ["近期目标"], "forbidden": ["禁止提前事项，逐条"]
  },
  "discipline": ["创作纪律/续写纪律，逐条"]
}

规则：
1. 只有卷级大纲的（「第X卷」标题+章节列表），填入对应 act 的 chapters
2. 卷章大纲里如果每章带一句话剧情/梗概，必须写进对应 chapter 的 story；没有的话 story 给空，等后续补齐
3. 有「二十卷长线规划」表的，每卷一行填 act（theme/opponents/cost/climax 从表取）
4. 节拍表（章节段/强度/主情绪/价值转折/代价）填入 beats
5. 伏笔总账与进度汇总中的伏笔入口/当前状态/新伏笔合并进 foreshadowing，status 按是否已落地判断
6. 禁止/不提前/不能揭示类约束 → progress.forbidden；创作纪律、每章要求 → discipline
7. aliases：为每个主要角色提取「规范名→别名/简称/称呼」映射（如 苏承业→[苏总,苏董]、王桂芬→[王婶]）；正文出现过的所有叫法都收录，没有别名则空数组
8. 只输出 JSON 对象本身，不要 markdown 代码块、不要任何解释"""


async def parse_blueprint_materials(
    materials: dict[str, str],
    cfg: TextModelConfig,
    length_type: str = "long",
) -> dict:
    """多份创作材料 → 完整蓝图 JSON（与 empty_blueprint 同构）。

    materials 形如 {"总体结构": "...", "第一卷50章大纲": "...", "节拍表": "...", "角色DNA": "...", "进度汇总": "..."}
    单一 LLM 调用；失败抛 UpstreamError。
    """

    sections: list[str] = []
    for key, value in materials.items():
        text = (value or "").strip()
        if text:
            sections.append(f"### {key}\n{text}")
    if not sections:
        raise BadRequest("材料为空，请至少粘贴一份创作材料")

    user_prompt = f"【作品形态】{length_type}\n\n" + "\n\n".join(sections)
    if len(user_prompt) > 60_000:
        raise BadRequest("材料过长（上限约6万字），请分批导入")

    raw = await complete_chat(
        [
            {"role": "system", "content": _BLUEPRINT_PARSE_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        cfg,
        timeout=240,
        max_tokens=16_000,
    )
    if not raw:
        raise UpstreamError("蓝图解析返回空内容，请稍后重试")

    try:
        data = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        raise UpstreamError("蓝图解析返回的不是有效 JSON，请重试") from exc

    blueprint = empty_blueprint(length_type)
    _merge_blueprint(blueprint, data)
    blueprint["version"] = 1
    blueprint["length_type"] = length_type
    blueprint["beats"] = blueprint.get("beats") or []
    if not isinstance(blueprint.get("aliases"), dict):
        blueprint["aliases"] = {}
    return normalize_blueprint(blueprint)


def _merge_blueprint(blueprint: dict, data: dict) -> None:
    """归一化合并：progress 深合并（逐字段保底非空），其余顶层字段过滤 None/空。"""
    for k, v in data.items():
        if k not in blueprint:
            continue
        if k == "progress" and isinstance(v, dict):
            base = blueprint["progress"]
            for kk, vv in v.items():
                if vv not in (None, ""):
                    base[kk] = vv
        elif v not in (None, ""):
            blueprint[k] = v


# ─── 别名归一匹配：名字/简称 → 在场判定 ───────────────────────
def _alias_match_keys(name: str, aliases: dict) -> set[str]:
    """角色名 + 别名展开（匹配用）：苏承业 → {苏承业, 苏总, 苏董}。"""
    keys = {name}
    for a in (aliases or {}).get(name, []) or []:
        if isinstance(a, str) and a.strip() and len(a.strip()) >= 2:
            keys.add(a.strip())
    return keys


# ─── 确定性滚动：写完一章后零 LLM 推进蓝图 ─────────────────────
def _plain_text(html: str) -> str:
    """HTML 转纯文本（判断章节是否有内容用）。"""
    import re as _re

    return _re.sub(r"<[^>]+>", "", html or "")
def roll_blueprint(db: Session, story_id: int, bp: dict) -> dict:
    """按章节事实推进蓝图（零 LLM，写章保存后调用）。

    - written_chapters：按数据库实际章节数
    - current_act / current_volume：按最新章号定位 acts
    - next_entry：当前卷内下一章（有章级数据）或卷末提示
    - 伏笔状态：setup ≤ 当前 → live；payoff ≤ 当前 → resolved
    - characters_state / ability_state：不在此滚动（属卷末 AI 回填），仅保持
    """
    from app.models.chapter import Chapter

    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    # 只统计有正文的章（一句话建书会预建空章占位，空章不算"已写"）
    written_chs = [c for c in chapters if _plain_text(c.novel_content or "").strip()]
    written = len(written_chs)
    progress = bp.setdefault("progress", {})
    progress["written_chapters"] = written

    # 当前章号：最近一个有内容的章
    cur_ch = written_chs[-1].chapter_number if written_chs else 0
    progress["latest_chapter"] = cur_ch

    # 缺失章级数据补全：蓝图必须展示整本书章纲——卷级只有 range 没有章级
    # 时，按 range 生成占位章；已写章的真实标题从 chapters 表带出（零 LLM）。
    chapters_by_num = {c.chapter_number: c for c in chapters}
    for act in bp.get("acts") or []:
        rng = act.get("range") or [0, 0]
        vols = act.get("volumes") or []
        if not vols and rng and rng[1] >= rng[0] > 0:
            act["volumes"] = [{
                "name": str(act.get("name") or ""),
                "range": rng,
                "goal": "",
                "climax": str(act.get("climax") or ""),
                "next_entry": "",
                "chapters": [],
            }]
            vols = act["volumes"]
        for vol in vols:
            if not vol.get("chapters") and rng and rng[1] >= rng[0] > 0:
                chs = []
                for n in range(rng[0], rng[1] + 1):
                    ch = chapters_by_num.get(n)
                    chs.append({
                        "number": n,
                        "name": (ch.title or "") if ch else "",
                        "summary": "",
                    })
                vol["chapters"] = chs

    # spec.total_chapters 与蓝图实际规划章数对齐（蓝图章纲是唯一事实源，
    # 目录/目标显示不应出现与章纲不符的数字）
    planned = sum(
        len((vol.get("chapters") or []))
        for act in bp.get("acts") or []
        for vol in (act.get("volumes") or [])
    )
    spec = bp.setdefault("spec", {})
    if planned and spec.get("total_chapters") != planned:
        spec["total_chapters"] = planned

    # 定位当前 act / volume（acts 三层：act.volumes[].chapters；两层：act.chapters）
    current_act_name = ""
    current_volume_name = ""
    next_entry = ""
    for act in bp.get("acts") or []:
        volumes = act.get("volumes") or []
        if volumes:
            for vol in volumes:
                rng = vol.get("range") or [0, 0]
                if rng[0] <= cur_ch <= rng[1] or (cur_ch == 0 and rng == [0, 0]):
                    current_act_name = str(act.get("name") or "")
                    current_volume_name = str(vol.get("name") or "")
                    nxt = _next_chapter_entry(vol.get("chapters") or [], cur_ch)
                    if nxt:
                        next_entry = nxt
                    break
            if current_act_name:
                break
        else:
            rng = act.get("range") or [0, 0]
            if rng[0] <= cur_ch <= rng[1] or (cur_ch == 0 and rng == [0, 0]):
                current_act_name = str(act.get("name") or "")
                current_volume_name = current_act_name
                nxt = _next_chapter_entry(act.get("chapters") or [], cur_ch)
                if nxt:
                    next_entry = nxt
                break

    if not current_act_name and bp.get("acts"):
        last = bp["acts"][-1]
        current_act_name = str(last.get("name") or "")
        # 写超规划范围：当前卷回退到最后一卷（防 current_volume 悬空）
        vols = last.get("volumes") or []
        if vols:
            current_volume_name = str(vols[-1].get("name") or "")
        else:
            current_volume_name = current_act_name
    progress["current_act"] = current_act_name
    progress["current_volume"] = current_volume_name
    if next_entry:
        progress["next_entry"] = next_entry
    elif cur_ch:
        # 当前卷无章级大纲（新规划卷）：按章号推进入口
        progress["next_entry"] = f"第{cur_ch + 1}章"
    if next_entry:
        progress["next_entry"] = next_entry

    # 伏笔状态归一：无条件按章号校正（LLM 解析常误标 status，不信它）
    # 规则：payoff ≤ 当前 → resolved；setup ≤ 当前 → live；否则 unset（未埋/计划）
    for f in bp.get("foreshadowing") or []:
        setup = f.get("setup_chapter")
        payoff = f.get("payoff_chapter")
        if payoff is not None and cur_ch >= int(payoff):
            f["status"] = "resolved"
        elif setup is not None and cur_ch >= int(setup):
            f["status"] = "live"
        else:
            f["status"] = "unset"
    return bp


def _next_chapter_entry(chapters: list, cur_ch: int) -> str:
    """当前卷内下一章的标题+概要（写章注入用）。"""
    nxt = None
    for c in chapters:
        if c.get("number") and c["number"] > cur_ch:
            nxt = c
            break
    if not nxt:
        return ""
    name = str(nxt.get("name") or "")
    summary = str(nxt.get("summary") or "")
    if summary:
        name += f"：{summary[:60]}"
    return name


# ─── 卷末 AI 回填：抽取本卷事实 → 合并蓝图 → 漂移检测 ─────────────
_ABSORB_SYSTEM = """你是小说创作蓝图维护师。用户提供一份现有蓝图 JSON 和「最近写过的章节内容摘要」，请更新蓝图 JSON。

更新职责（只改需要变的部分，其余原样保留）：
1. progress：written_chapters/current_act/current_volume/next_entry 按摘要推进；next_goals 更新为近期目标
2. characters_state：按摘要中人物结局/现状，更新每个角色的 state（一句话）
3. ability_state：若能力有使用/代价/新限制，更新对应项；新增能力可加入
4. foreshadowing：摘要中出现的新伏笔追加（setup_chapter=摘要起始章，status=live）；摘要中已回收的伏笔置 resolved；发现「提前回收」或「未按计划」的标记 drift 字段并说明
5. discipline：不变
6. spec：不变

检测漂移（写在返回 JSON 的 progress.forbidden 之外，新增顶层字段 "drifts": [{"rule": 蓝图原计划, "actual": 实际发生, "chapter": 章号, "severity": "warn|conflict"}]）

严格只输出更新后的完整蓝图 JSON（保持原有字段结构），不要 markdown、不要解释。"""


async def absorb_volume_facts(
    db: Session,
    story_id: int,
    bp: dict,
    cfg: TextModelConfig,
) -> dict:
    """卷末抽取章节事实 → LLM 合并回蓝图（人物状态/新伏笔/进度/漂移检测）。"""
    import json

    facts = _collect_chapter_facts(db, story_id, bp.get("length_type") or "long")
    if not facts or facts.startswith("（暂无"):
        return bp

    bp_json = json.dumps(bp, ensure_ascii=False)
    user_prompt = (
        f"【现有蓝图 JSON】\n{bp_json[:40_000]}\n\n"
        f"【最近章节内容摘要】\n{facts[:20_000]}"
    )
    raw = await complete_chat(
        [
            {"role": "system", "content": _ABSORB_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        cfg,
        timeout=240,
        max_tokens=12_000,
    )
    if not raw:
        return bp  # 回填失败不阻塞，保持原蓝图

    try:
        data = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError:
        return bp  # 解析失败不阻塞，保持原蓝图
    # 合并：只接受蓝图已知顶层字段
    for k in ("progress", "characters_state", "ability_state", "foreshadowing"):
        if k in data and isinstance(data[k], list if k != "progress" else dict):
            bp[k] = data[k]
    if isinstance(data.get("drifts"), list):
        bp["drifts"] = data["drifts"]
    return bp
