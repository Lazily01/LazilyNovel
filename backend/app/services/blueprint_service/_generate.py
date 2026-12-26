"""蓝图生成：圣经 + 大纲 + 已写事实三源合一（一次 LLM 调用）。"""
from __future__ import annotations

import json
import re

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.exceptions import UpstreamError
from app.services.story_progress import fingerprint, tracks_for
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

from ._schema import empty_blueprint, normalize_blueprint, _merge_blueprint

logger = get_logger("services.blueprint.generate")


_BLUEPRINT_SYSTEM = """你是长篇小说创作蓝图整理专家。根据给定的素材，输出一份完整的创作蓝图 JSON。

蓝图 JSON 结构（字段全部输出，没有素材的用空值）：
{
  "version": 1,
  "length_type": "long|medium|short|script",
  "spec": {"genre": "题材", "total_chapters": 0, "target_words": 0, "pov": "视角", "core_experience": "核心体验一句话"},
  "value_tracks": [{"name":"轨道简称，首项为核心卖点","goal":"长期追求，不含结局真相","signals":["能表明变化的具体短语"],"setbacks":["倒退的具体短语"]}],
  "full_story": "完整故事总览（来自素材，不要重新编造；没有就空字符串）",
  "story_ref": "建书契约 id（来自素材，没有就空字符串）",
  "premise": "一句话主线",
  "mysteries": ["长线谜团，逐条"],
  "rules": ["世界观铁律/能力规则/禁忌，逐条"],
  "acts": [
    {"name": "篇名", "range": [起,止], "line": "本篇主线", "opponents": "主要对手",
     "cost": "主角代价", "climax": "篇末爆点",
     "volumes": [
       {"name": "卷名", "range": [起,止], "goal": "卷目标", "climax": "卷末高潮", "next_entry": "下一卷入品",
        "chapters": [{"number": 1, "name": "章名", "cause":"起因或前文哪个选择导致困境","goal":"当事人诉求","choice":"有代价的选择或解法","cost":"实际代价","effect":"处境变化","complication":"新麻烦", "summary": "一章一句话概要"}]}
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
- 从素材提炼 2~4 条价值线，第一条回应核心体验，信号用具体行动短语。逐章检查起因、选择与结果是否相连，允许铺垫或倒退。
- long 长篇：acts 用「篇→卷→章」三层；range 为章节区间
- medium 中篇：acts 用单层章节平铺（40-100 章，完整收束）
- script 短剧：acts 用「阶段→集」两层（chapters 即集），volumes 字段留空数组或省去
- short 短篇：acts 空数组，progress 直接锚章节
- rules 优先写清世界运行铁律、能力/行动的具体代价与贯穿全书的核心物象（避免空泛口号）
- discipline 优先写清具体写法纪律（如信息权限边界、核心线索道具不重复堆砌）
- 已写的章节在 progress.written_chapters 与 characters_state 中体现
- 严格忠实于素材，不编造素材里没有的设定；素材缺失的字段用空值

只输出 JSON 对象本身，不要 markdown 代码块、不要任何解释。"""


def _collect_chapter_facts(db: Session, story_id: int, length_type: str) -> str:
    """已写章节事实：标题+字数清单 + 最后几章正文摘要（当前状态）。"""
    from shared.models.chapter import Chapter

    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    from app.services.chapter_status import chapter_statuses

    states = chapter_statuses(db, chapters)
    chapters = [c for c in chapters if states[c.chapter_number] == "written"]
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
    from shared.models.story import Story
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


async def generate_blueprint(
    db: Session,
    story_id: int,
    cfg: TextModelConfig,
    length_type: str = "long",
) -> dict:
    """三源合一生成创作蓝图（圣经 + 大纲 + 已写事实）。"""

    from app.services.story_service import get_story_bible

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


def _character_entry(c: object) -> tuple[str, str]:
    """圣经里的一张某类角色卡 → (规范名, 一句话状态)，取不到名字返回 ("", "")。"""
    if not isinstance(c, dict):
        return "", ""
    name = str(c.get("name") or "").strip()[:40]
    if not name:
        return "", ""
    state = c.get("starting_state") or c.get("role") or c.get("feedback") or ""
    return name, str(state)[:200]


def blueprint_from_materials(
    bible: dict | None,
    volumes: list[dict],
    chapter_lengths: list[int],
    length_type: str = "long",
    target_words: int | None = None,
    genre: str = "",
) -> dict:
    """零 LLM 的确定性同步：把已有素材（圣经/大纲卷章/章节字数）填进蓝图骨架。

    导入书时调用——作者粘贴的规划立即可用；AI 生成（generate_blueprint）作为后续增强。
    三形态：long 篇→卷→章；short/script 单 act 平铺章（短剧的章=集）。
    """
    blueprint = empty_blueprint(length_type)
    contract = (bible or {}).get("creation_contract")
    if not isinstance(contract, dict):
        contract = {}
    contract_volumes = [
        v for v in (contract.get("volumes") or []) if isinstance(v, dict)
    ]

    if bible:
        blueprint["value_tracks"] = tracks_for(bible)
        blueprint["spec"]["core_experience"] = str(bible.get("core_experience") or "")[:160]
        protagonist = bible.get("protagonist") or {}
        blueprint["premise"] = str(bible.get("core_conflict") or bible.get("premise") or "")[:300]
        blueprint["full_story"] = str(
            contract.get("full_story") or bible.get("full_story") or ""
        )[:20_000]
        blueprint["story_ref"] = str(contract.get("contract_id") or "")
        blueprint["rules"] = [str(r)[:300] for r in (bible.get("world_rules") or [])][:30]
        blueprint["spec"]["genre"] = str(genre or bible.get("genre") or "")[:40]
        blueprint["spec"]["profile_id"] = str(contract.get("profile_id") or "")[:20]
        # 人物名单：全部来自同一份圣经，**一次生成、零改名**。
        #
        # 2026-09-22 实测的病根：蓝图原本由第二次 LLM 调用「重新整理」圣经与大纲，
        # 那次调用的 schema 里也有 characters_state，于是它自己给角色起了名字
        # —— 同一本书里出现三个人名（人物卡「陆沉」/ 卷目标「韩江」/ 主角人设
        # 「林深」），写手拿着冲突的名单只能自己编。名单只从 bible 派生，
        # 冲突从结构上不可能发生。
        contract_characters = [
            c for c in (contract.get("characters") or []) if isinstance(c, dict)
        ]
        character_inputs = contract_characters or (
            [protagonist]
            + list(bible.get("supporting_cast") or [])
            + list(bible.get("emotion_agents") or [])
        )
        for c in character_inputs:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()[:80]
            if not name or name in {x["name"] for x in blueprint["characters_state"]}:
                continue
            profile = c.get("profile") if isinstance(c.get("profile"), dict) else {}
            state = (
                c.get("initial_state")
                or profile.get("starting_state")
                or c.get("starting_state")
                or c.get("role")
                or c.get("feedback")
                or c.get("function")
                or ""
            )
            entry = {
                "character_id": str(c.get("character_id") or ""),
                "name": name,
                "role": str(c.get("role") or "")[:60],
                "role_type": str(c.get("role_type") or "")[:40],
                "aliases": [str(a)[:40] for a in (c.get("aliases") or []) if str(a).strip()],
                "state": str(state)[:300],
                "status": str(c.get("status") or "")[:20],
            }
            # 兼容旧读取方：没有 ID 的旧书仍只读 name/state；新书多出的字段
            # 是身份，不是第二份人物卡。
            blueprint["characters_state"].append(entry)
        if bible.get("golden_finger"):
            blueprint["ability_state"].append({
                "ability": str(bible["golden_finger"])[:200],
                "limit": "", "cost": "", "status": "",
            })
        contract_fs = [
            f for f in (contract.get("foreshadowing") or []) if isinstance(f, dict)
        ]
        for f in contract_fs or (bible.get("foreshadowing_plan") or []):
            if not isinstance(f, dict) or not f.get("seed"):
                continue
            raw_status = str(f.get("status") or "planned").lower()
            status = (
                "resolved" if raw_status in {"resolved", "paid_off", "completed"}
                else "live" if raw_status in {"active", "live"}
                else "pending"
            )
            blueprint["foreshadowing"].append({
                "foreshadow_id": str(f.get("foreshadow_id") or ""),
                "seed": str(f["seed"])[:300],
                "scope": str(f.get("scope") or "")[:20],
                "setup_chapter": f.get("setup_chapter"),
                "setup_chapter_id": str(f.get("setup_chapter_id") or ""),
                "echo_chapters": list(f.get("echo_chapters") or []),
                "echo_chapter_ids": list(f.get("echo_chapter_ids") or []),
                "payoff": str(f.get("payoff") or "")[:300],
                "payoff_chapter": f.get("payoff_chapter"),
                "payoff_chapter_id": str(f.get("payoff_chapter_id") or ""),
                "owner_character_id": str(f.get("owner_character_id") or ""),
                "owner": str(f.get("owner") or "")[:80],
                "status": status,
            })
        if bible.get("style_notes"):
            blueprint["discipline"].append(str(bible["style_notes"])[:500])
        # 禁止提前：策划案里由策划模型一次性给出（它是全书视野，比事后二次整理可靠）
        blueprint["progress"]["forbidden"] = [
            str(f)[:200] for f in (bible.get("forbidden") or []) if str(f).strip()
        ][:6]

    # 卷章 → acts（长篇：卷即 act；短篇：章节平铺进一个 act）
    chapters_flat: list[dict] = []
    acts: list[dict] = []
    for vi, vol in enumerate(volumes, 1):
        if not isinstance(vol, dict):
            continue
        contract_vol = contract_volumes[vi - 1] if vi <= len(contract_volumes) else {}
        contract_chapters = [
            c for c in (contract_vol.get("chapters") or []) if isinstance(c, dict)
        ]
        vol_chapters = [
            {
                "chapter_id": str(
                    ch.get("chapter_id")
                    or (
                        contract_chapters[ci].get("chapter_id")
                        if ci < len(contract_chapters) else ""
                    )
                    or ""
                ),
                "number": int(ch.get("number") or 0),
                "name": str(ch.get("name") or ""),
                "summary": str(ch.get("summary") or ""),
                "story": str(
                    ch.get("story")
                    or (contract_chapters[ci].get("story") if ci < len(contract_chapters) else "")
                    or ch.get("summary")
                    or ""
                ),
                **{k: v for k, v in fingerprint(ch).items() if v},
                "beat_ids": list(ch.get("beat_ids") or []),
            }
            for ci, ch in enumerate(vol.get("chapters") or [])
            if isinstance(ch, dict)
        ]
        chapters_flat.extend(vol_chapters)
        if length_type == "long":
            rng = [vol_chapters[0]["number"], vol_chapters[-1]["number"]] if vol_chapters else [0, 0]
            acts.append({
                "name": str(vol.get("volume") or f"第{vi}卷"),
                "volume_id": str(vol.get("volume_id") or contract_vol.get("volume_id") or ""),
                "range": rng,
                "line": str(vol.get("theme") or vol.get("goal") or "")[:300],
                "opponents": str(vol.get("opponents") or "")[:200],
                "cost": str(vol.get("cost") or "")[:200],
                "climax": str(vol.get("climax") or ""),
                "volumes": [{
                    "name": str(vol.get("volume") or f"第{vi}卷"),
                    "volume_id": str(vol.get("volume_id") or contract_vol.get("volume_id") or ""),
                    "range": rng,
                    "goal": str(vol.get("goal") or "")[:300],
                    "climax": str(vol.get("climax") or ""),
                    "next_entry": str(vol.get("next_entry") or ""),
                    "chapters": vol_chapters,
                }],
            })
    if length_type != "long" and chapters_flat:
        acts.append({
            "name": "全集" if length_type == "script" else "正文",
            "volume_id": str(
                ((volumes[0] or {}).get("volume_id") if volumes else "")
                or (contract_volumes[0].get("volume_id") if contract_volumes else "")
                or ""
            ),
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
    if contract.get("beats"):
        blueprint["beats"] = [
            b for b in contract.get("beats") or [] if isinstance(b, dict)
        ]
    return blueprint
