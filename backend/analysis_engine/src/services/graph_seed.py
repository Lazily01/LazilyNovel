"""图谱种子：一句话建书时，把故事圣经直接写入图谱（单一事实源）。

设计（世界观即圣经）：
- 圣经的人物/规则/伏笔计划以「第0章设定事实」写入 analyzer_chapter_facts，
  复用图谱既有的聚合链路（实体列表/人物档案/伏笔聚合/百科/写引擎锚点）——
  不另建表、不另写展示，世界观页与 AI 写章自动获得这些设定。
- 第0章语义 = 作者设定（非正文抽取），前端对 chapter==0 显示「设定」标记。
- upsert 幂等：重新生成圣经重复调用安全。

映射关系（bible → ChapterFact）：
  protagonist/cast/agents → characters（appearance 承载人设文本，abilities 承载金手指）
  cast 与主角的关系 → relationships
  世界观规则 → new_concepts（category=世界观规则）
  核心冲突/主线三段式 → events（type=规划，importance=high）
  伏笔计划 → foreshadowing（content 写明计划埋收章号，status=pending）
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
import re



from src.db.chapter_fact_store import insert_chapter_fact

from src.db.novel_store import ensure_novel_row
from src.models.chapter_fact import (
    AbilityGained,
    ChapterFact,
    CharacterFact,
    ConceptFact,
    EventFact,
    ForeshadowingFact,
    RelationshipFact,
)

SETTING_CHAPTER = 0  # 设定层章节号（作者设定，非正文事实）
_KINSHIP_PATTERN = "哥哥|姐姐|弟弟|妹妹|父亲|母亲|祖父|祖母|儿子|女儿|叔叔|舅舅|姑姑|阿姨"

_PERSONA_FIELDS = (
    ("性格", "personality"),
    ("动机", "motivation"),
    ("开篇处境", "starting_state"),
    ("核心恐惧", "fear"),
    ("内心渴望", "desire"),
    ("行为驱动", "drive"),
    ("说话节奏", "speech"),
    ("小动作", "mannerism"),
    ("感知清单", "senses"),
    ("成长弧线", "arc"),
)


def _persona_text(p: dict) -> str:
    parts = [f"{label}：{str(p.get(key)).strip()}" for label, key in _PERSONA_FIELDS if p.get(key)]
    return "；".join(parts)[:500]


def _relation_type(role: str) -> str:
    if any(k in role for k in ("敌", "反派", "宿敌")):
        return "敌对"
    # “哥哥的旧识”不是主角的哥哥；只认明确指向该角色的亲属称谓。
    if re.search(rf"(?:^|的)(?:{_KINSHIP_PATTERN})(?!的)", role):
        return "亲属"
    if "恋人" in role:
        return "恋人"
    if "暗恋" in role:
        return "爱慕"
    if "盟友" in role:
        return "盟友"
    if "旧识" in role:
        return "旧识"
    return "关联"


def _build_fact(novel_id: str, bible: dict) -> ChapterFact:
    contract = bible.get("creation_contract") or {}
    contract_characters = [
        c for c in (contract.get("characters") or []) if isinstance(c, dict)
    ]
    contract_protagonist = next(
        (c for c in contract_characters if c.get("role_type") == "protagonist"),
        {},
    )
    p = bible.get("protagonist") or contract_protagonist or {}
    if p is contract_protagonist and isinstance(p.get("profile"), dict):
        p = {**p, **p["profile"]}
    protagonist_name = str(p.get("name") or "").strip()
    cast = bible.get("supporting_cast") or [
        c for c in contract_characters
        if c.get("role_type") in {"supporting", "antagonist"}
    ]
    agents = bible.get("emotion_agents") or [
        c for c in contract_characters if c.get("role_type") == "emotion_agent"
    ]
    contract_by_name = {
        str(c.get("name") or "").strip(): c
        for c in contract_characters
        if str(c.get("name") or "").strip()
    }

    def character_id(name: str) -> str | None:
        item = contract_by_name.get(name)
        return str(item.get("character_id") or "") if item else None

    characters: list[CharacterFact] = []
    relative_names: dict[str, str] = {}
    if protagonist_name:
        abilities: list[AbilityGained] = []
        if bible.get("golden_finger"):
            abilities.append(AbilityGained(
                dimension="金手指",
                name=str(bible["golden_finger"])[:40],
                description=str(bible["golden_finger"])[:200],
            ))
        characters.append(CharacterFact(
            name=protagonist_name,
            character_id=character_id(protagonist_name),
            appearance=_persona_text(p) or None,
            abilities_gained=abilities,
        ))
    for c in cast:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        role = str(c.get("role") or "")
        if protagonist_name:
            relative = re.search(
                rf"(?:{re.escape(protagonist_name)}|主角)的({_KINSHIP_PATTERN})(?!的)", role,
            )
            if relative:
                relative_names[relative.group(1)] = name
        bits = []
        if c.get("role"):
            bits.append(f"身份：{c['role']}")
        if c.get("function"):
            bits.append(f"作用：{c['function']}")
        if c.get("contempt"):
            bits.append(f"轻蔑台词：{c['contempt']}")
        characters.append(CharacterFact(
            name=name,
            character_id=character_id(name),
            appearance="；".join(bits)[:300] or None,
        ))
    for a in agents:
        name = str(a.get("name") or "").strip()
        if not name:
            continue
        bits = []
        if a.get("feedback"):
            bits.append(f"情绪代理人：{a['feedback']}")
        if a.get("habit"):
            bits.append(f"习惯：{a['habit']}")
        characters.append(CharacterFact(
            name=name,
            character_id=character_id(name),
            appearance="；".join(bits)[:200] or None,
        ))

    relationships: list[RelationshipFact] = []
    if protagonist_name:
        for c in cast:
            name = str(c.get("name") or "").strip()
            if name:
                role = str(c.get("role") or "")
                referenced_relative = re.search(rf"({_KINSHIP_PATTERN})的", role)
                owner = relative_names.get(referenced_relative.group(1)) if referenced_relative else protagonist_name
                if not owner or owner == name:
                    continue
                relationships.append(RelationshipFact(
                    person_a=owner,
                    person_b=name,
                    relation_type=_relation_type(role),
                    is_new=True,
                    evidence=role[:60],
                ))

    concepts: list[ConceptFact] = []
    for rule in (bible.get("world_rules") or [])[:8]:
        text = str(rule).strip()
        if text:
            concepts.append(ConceptFact(
                name=text[:24],
                category="世界观规则",
                definition=text[:300],
            ))
    if bible.get("core_conflict"):
        concepts.append(ConceptFact(
            name="核心冲突",
            category="主线",
            definition=str(bible["core_conflict"])[:300],
        ))

    events: list[EventFact] = []
    mainline = bible.get("mainline") or {}
    for label, key in (("开局", "opening"), ("中期", "midpoint"), ("结局", "ending")):
        if mainline.get(key):
            events.append(EventFact(
                summary=f"【主线·{label}】{str(mainline[key])[:120]}",
                type="规划",
                importance="high",
                participants=[protagonist_name] if protagonist_name else [],
            ))

    foreshadowing: list[ForeshadowingFact] = []
    contract_fs = [
        f for f in (contract.get("foreshadowing") or []) if isinstance(f, dict)
    ]
    for f in (contract_fs or (bible.get("foreshadowing_plan") or [])):
        seed = str(f.get("seed") or "").strip()
        if not seed:
            continue
        plan = f"计划：第{f.get('setup_chapter')}章埋设，第{f.get('payoff_chapter')}章回收——{str(f.get('payoff') or '')[:80]}"
        owner_id = str(f.get("owner_character_id") or "").strip()
        owner_name = next(
            (
                str(c.get("name") or "").strip()
                for c in contract_characters
                if str(c.get("character_id") or "").strip() == owner_id
            ),
            str(f.get("owner") or "").strip(),
        )
        foreshadowing.append(ForeshadowingFact(
            name=seed[:40],
            content=plan[:200],
            status="pending",
            plan_foreshadow_id=str(f.get("foreshadow_id") or "") or None,
            related=[owner_name] if owner_name else ([protagonist_name] if protagonist_name else []),
        ))

    return ChapterFact(
        chapter_id=SETTING_CHAPTER,
        novel_id=novel_id,
        characters=characters,
        relationships=relationships,
        locations=[],
        item_events=[],
        org_events=[],
        events=events,
        new_concepts=concepts,
        foreshadowing=foreshadowing,
        world_declarations=[],
    )


async def _ensure_setting_chapter_row(novel_id: str) -> int:
    """确保「设定层」章节行存在（chapter_num=0），返回其主键 id。

    analyzer_chapter_facts.chapter_id 外键指向 analyzer_chapters.id；
    聚合层按 chapter_num 还原章节号——chapter_num=0 即「设定」语义，
    且 is_excluded=TRUE 保证不出现在正文章节列表。
    """
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from shared.models.analyzer import AnalyzerChapter
    from src.db.database import async_session

    async with async_session() as session:
        await session.execute(
            pg_insert(AnalyzerChapter)
            .values(
                novel_id=novel_id,
                chapter_num=0,
                volume_num=None,
                volume_title=None,
                title="设定",
                content=None,
                word_count=0,
                analysis_status="done",
                is_excluded=True,
            )
            .on_conflict_do_nothing(constraint="uq_analyzer_chapters_novel_num")
        )
        await session.commit()
        row_id = await session.scalar(
            select(AnalyzerChapter.id).where(
                AnalyzerChapter.novel_id == novel_id,
                AnalyzerChapter.chapter_num == 0,
            )
        )
    return int(row_id) if row_id else 0


_logger = logging.getLogger("analysis_engine.graph_seed")


async def _seed_fact(
    novel_id: str, fact: ChapterFact, model_label: str, *,
    expected_blueprint_version: int | None = None,
    expected_bible_signature: str | None = None,
) -> bool:
    """把一条第0章设定事实写入图谱（幂等）：ensure novel → ensure 设定章 → insert。

    两个 seed 函数（圣经 / 扫榜）共用此样板，零成本参数集中在一处。
    """
    try:
        await ensure_novel_row(novel_id)
        pk = await _ensure_setting_chapter_row(novel_id)
        if not pk:
            return False
        return await insert_chapter_fact(
            novel_id,
            pk,
            fact,
            llm_model=model_label,
            extraction_ms=0,
            input_tokens=0,
            output_tokens=0,
            cost_usd=0.0,
            cost_cny=0.0,
            is_truncated=False,
            segment_count=0,
            expected_blueprint_version=expected_blueprint_version,
            expected_bible_signature=expected_bible_signature,
        )
    except Exception:
        _logger.exception("%s→图谱种子失败 novel=%s", model_label, novel_id)
        return False


async def seed_bible_to_graph(
    novel_id: str, bible: dict, *,
    expected_blueprint_version: int | None = None,
    expected_bible_signature: str | None = None,
) -> bool:
    """把故事圣经写入图谱（第0章设定事实，幂等）。返回是否成功。"""
    contract = bible.get("creation_contract") if isinstance(bible, dict) else {}
    if not bible or not (
        bible.get("protagonist")
        or bible.get("world_rules")
        or bible.get("foreshadowing_plan")
        or (contract or {}).get("characters")
        or (contract or {}).get("foreshadowing")
    ):
        return False
    return await _seed_fact(
        novel_id, _build_fact(novel_id, bible), "bible-seed",
        expected_blueprint_version=expected_blueprint_version,
        expected_bible_signature=expected_bible_signature,
    )


async def seed_candidate_to_graph(
    novel_id: str,
    *,
    title: str = "",
    description: str = "",
    genre: str = "",
    outline_text: str = "",
) -> bool:
    """市场扫榜建书 → 图谱种子（第0章设定事实，幂等）。

    扫榜书没有故事圣经，但有书名/简介/题材/大纲设定——种入图谱让世界观
    从一开始就有内容：
      - 简介 → 百科概念「作品简介」（主线）
      - 题材 → 百科概念「题材」
      - 大纲「第N章：…」行 → 规划事件（时间线可见），正文之外的人物/伏笔
        留待写章后抽取（那才是扫榜书的正确来源）。
    """
    if not (description or outline_text):
        return False

    concepts: list[ConceptFact] = []
    if description:
        concepts.append(ConceptFact(
            name="作品简介",
            category="主线",
            definition=description[:400],
        ))
    if genre:
        concepts.append(ConceptFact(name="题材", category="主线", definition=genre[:80]))

    events: list[EventFact] = []
    if title:
        events.append(EventFact(
            summary=f"【设定】《{title}》",
            type="规划",
            importance="high",
        ))
    for line in (outline_text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^第([一二三四五六七八九十\d]+)章[:：]\s*(.+)$", line)
        if m:
            events.append(EventFact(
                summary=f"【规划·第{m.group(1)}章】{m.group(2)[:100]}",
                type="规划",
                importance="medium",
            ))

    fact = ChapterFact(
        chapter_id=SETTING_CHAPTER,
        novel_id=novel_id,
        characters=[],
        relationships=[],
        locations=[],
        item_events=[],
        org_events=[],
        events=events,
        new_concepts=concepts,
        foreshadowing=[],
        world_declarations=[],
    )
    return await _seed_fact(novel_id, fact, "candidate-seed")
