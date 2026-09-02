"""
Story / Volume / Chapter / AssetGroup 业务逻辑。
- 包含 has_ref_image / has_character_profiles 计算（service 注入到 schema）
- 包含资产组三级 ref 解析
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.core.storage import ALLOWED_IMAGE_SUFFIXES, storage
from app.exceptions import BadRequest, NotFound
from app.models.chapter import Chapter
from app.models.story import Story, StoryAssetGroup, Volume
from app.services.chapter_text import count_content_words
from app.services.paths import (
    asset_group_ref_dir,
    chapter_ref_dir,
    from_db_image_path,
    story_ref_dir,
)
from app.utils.helpers import parse_str_list


# ─── 通用 require ───────────────────────────────────
def require_story(db: Session, story_id: int) -> Story:
    s = db.get(Story, story_id)
    if not s:
        raise NotFound("Story not found")
    return s


def require_volume(db: Session, volume_id: int) -> Volume:
    v = db.get(Volume, volume_id)
    if not v:
        raise NotFound("Volume not found")
    return v


def require_chapter(db: Session, chapter_id: int) -> Chapter:
    c = db.get(Chapter, chapter_id)
    if not c:
        raise NotFound("Chapter not found")
    return c


def require_asset_group(db: Session, story_id: int, group_id: int) -> StoryAssetGroup:
    g = db.get(StoryAssetGroup, group_id)
    if not g or g.story_id != story_id:
        raise NotFound("Asset group not found")
    return g


# ─── 计算 has_ref_image（不再做磁盘 IO 散落，集中一处） ──
def _dir_has_image(rel_dir: str) -> bool:
    return bool(storage.list_files(rel_dir, ALLOWED_IMAGE_SUFFIXES))


def story_has_ref_image(story: Story) -> bool:
    if story.ref_image and storage.exists(from_db_image_path(story.ref_image) or ""):
        return True
    if _dir_has_image(story_ref_dir(story.id)):
        return True
    for group in story.asset_groups:
        if _dir_has_image(asset_group_ref_dir(group.id)):
            return True
    return False


def chapter_has_ref_image(chapter: Chapter) -> bool:
    if chapter.ref_image and storage.exists(from_db_image_path(chapter.ref_image) or ""):
        return True
    return _dir_has_image(chapter_ref_dir(chapter.id))


def story_has_character_profiles(story: Story) -> bool:
    if (story.character_profiles or "").strip():
        return True
    return any((g.character_profiles or "").strip() for g in story.asset_groups)


# ─── 序列化：ORM → dict（service 层填充计算字段） ──────
def get_word_count_aggregate(db: Session, story_ids: list[int] | tuple[int, ...]) -> dict[int, int]:
    """按书聚合章节字数缓存：story_id -> sum(chapter.word_count)。

    书架列表性能地基：一次 GROUP BY 拿全书总字数，替代 selectinload 全部章节
    含正文再逐章剥 HTML。word_count 为 NULL 的章节按 0 计（新章未写正文）。
    """
    ids = [sid for sid in story_ids if sid is not None]
    if not ids:
        return {}
    rows = (
        db.query(Chapter.story_id, func.sum(Chapter.word_count))
        .filter(Chapter.story_id.in_(ids))
        .group_by(Chapter.story_id)
        .all()
    )
    return {story_id: int(total or 0) for story_id, total in rows}


def get_shelf_stats(db: Session, story_ids: list[int] | tuple[int, ...]) -> dict[int, dict]:
    """书架列表统计：一次 GROUP BY 返回每本书的章节数/总字数/最近更新时间。

    替代 selectinload 全部章节含正文再逐章剥 HTML 的旧路径。
    word_count 为 NULL 的章节按 0 计（新章未写正文）。
    """
    ids = [sid for sid in story_ids if sid is not None]
    if not ids:
        return {}
    rows = (
        db.query(
            Chapter.story_id,
            func.count(Chapter.id),
            func.sum(Chapter.word_count),
            func.max(Chapter.updated_at),
        )
        .filter(Chapter.story_id.in_(ids))
        .group_by(Chapter.story_id)
        .all()
    )
    return {
        story_id: {
            "chapter_count": int(count),
            "total_words": int(total or 0),
            "last_updated": last_updated,
        }
        for story_id, count, total, last_updated in rows
    }


def serialize_story(
    story: Story,
    total_words: int | None = None,
    stats: dict | None = None,
) -> dict[str, Any]:
    # 书架统计：章节数 + 总字数 + 最近更新时间。
    # stats：调用方已用 get_shelf_stats 聚合过则直接传入（书架快路径，不加载章节）；
    # 未传则遍历 story.chapters（单本路径），word_count 为 NULL（旧数据未回填）
    # 回退实时剥 HTML 计算。
    if stats is not None:
        chapter_count = int(stats.get("chapter_count") or 0)
        total_words = int(stats.get("total_words") or 0)
        last_updated = stats.get("last_updated") or story.updated_at
    else:
        if total_words is None:
            total_words = 0
            for ch in story.chapters:
                if ch.word_count is not None:
                    total_words += ch.word_count
                else:
                    total_words += count_content_words(ch.novel_content)
        chapter_count = len(story.chapters)
        last_updated = max(
            (ch.updated_at for ch in story.chapters),
            default=story.updated_at,
        )
    return {
        "id": story.id,
        "title": story.title,
        "description": story.description or "",
        "cover_image": story.cover_image,
        "ref_image": story.ref_image,
        "has_character_profiles": story_has_character_profiles(story),
        "has_ref_image": story_has_ref_image(story),
        "has_style_constraint": bool(story.style_constraint),
        "style_template_id": story.style_template_id,
        "length_type": story.length_type or "long",
        "perspective": story.perspective or "third",
        "audience": story.audience or "all",
        "genre": story.genre or "",
        "plots": parse_str_list(story.plots),
        "moods": parse_str_list(story.moods),
        "era": story.era or "",
        "created_at": story.created_at,
        # 书架统计（企业级信息密度：章节/字数/最近更新）
        "chapter_count": chapter_count,
        "total_words": total_words,
        "last_updated": last_updated,
    }


# ─── 卷管理 ────────────────────────────────────────
def ensure_default_volume(db: Session, story_id: int, *, user_id: int | None = None) -> Volume:
    """每个故事至少一个卷。返回末卷（用于挂载新章节的默认目标）。"""
    last = (
        db.query(Volume)
        .filter(Volume.story_id == story_id)
        .order_by(Volume.volume_number.desc())
        .first()
    )
    if last:
        return last
    vol = Volume(story_id=story_id, volume_number=1, title="第一卷", user_id=user_id)
    db.add(vol)
    db.commit()
    db.refresh(vol)
    return vol


def _is_postgres(db: Session) -> bool:
    return db.get_bind().dialect.name == "postgresql"


def reorder_volumes(db: Session, story_id: int, items: list[dict[str, int]]) -> None:
    """重排卷序号（调用方给定目标编号，重排后编号连续 1..N）。

    PostgreSQL：uq_volumes_story_number 已改为 DEFERRABLE INITIALLY DEFERRED
    （见迁移 c9f4e2a7b1d8），单事务内瞬时重号合法——一次性赋目标值 + 一次 commit，
    消除旧「两阶段写」在两次 commit 之间崩溃留下 100000+ 号段脏数据的窗口
    （analyzer 桥接再也不会读到脏编号写进 pgvector 主键）。
    SQLite：不支持 DEFERRABLE UNIQUE（DDL 直接语法错），无法延迟校验，
    保留两阶段写作为兼容路径——SQLite 仅用于测试/离线环境，见 .env.example。
    """
    if _is_postgres(db):
        # 兜底：约束若被重建为 INITIALLY IMMEDIATE，这里显式对本事务延迟
        db.execute(text("SET CONSTRAINTS uq_volumes_story_number DEFERRED"))
        for item in items:
            vol = db.get(Volume, item["id"])
            if vol and vol.story_id == story_id:
                vol.volume_number = item["volume_number"]
        db.commit()
        return
    for idx, item in enumerate(items):
        vol = db.get(Volume, item["id"])
        if vol and vol.story_id == story_id:
            vol.volume_number = 100000 + idx
    db.commit()
    for item in items:
        vol = db.get(Volume, item["id"])
        if vol and vol.story_id == story_id:
            vol.volume_number = item["volume_number"]
    db.commit()


def reorder_chapters(db: Session, story_id: int, items: list[dict[str, int]]) -> None:
    """重排章节（编号 + 挂载卷），单事务语义同 reorder_volumes。

    PG：uq_chapters_story_number 为 DEFERRABLE INITIALLY DEFERRED，先
    SET CONSTRAINTS DEFERRED 再赋目标值，一次 commit。
    SQLite：保留两阶段写（仅测试/离线环境），见 reorder_volumes 注释。
    """
    if _is_postgres(db):
        db.execute(text("SET CONSTRAINTS uq_chapters_story_number DEFERRED"))
        for item in items:
            ch = db.get(Chapter, item["id"])
            if ch and ch.story_id == story_id:
                ch.volume_id = item["volume_id"]
                ch.chapter_number = item["chapter_number"]
        db.commit()
        return
    for idx, item in enumerate(items):
        ch = db.get(Chapter, item["id"])
        if ch and ch.story_id == story_id:
            ch.chapter_number = 100000 + idx
    db.commit()
    for item in items:
        ch = db.get(Chapter, item["id"])
        if ch and ch.story_id == story_id:
            ch.volume_id = item["volume_id"]
            ch.chapter_number = item["chapter_number"]
    db.commit()


# ─── 角色设定加载（章节 → 资产组 → 故事，三层兜底） ──
def load_characters(chapter: Chapter) -> str:
    if chapter.character_profiles and chapter.character_profiles.strip():
        return chapter.character_profiles.strip()
    group = chapter.asset_group
    if group and group.character_profiles and group.character_profiles.strip():
        return group.character_profiles.strip()
    if chapter.story and chapter.story.character_profiles:
        return chapter.story.character_profiles.strip()
    return ""


# ─── 参考图加载（章节 → 资产组 → 故事） ───────────
def load_effective_ref_paths(chapter: Chapter) -> list[Path]:
    """漫画生成调用时实际用的参考图列表。"""
    chap_files = storage.list_files(chapter_ref_dir(chapter.id), ALLOWED_IMAGE_SUFFIXES)
    if chap_files:
        return [storage.resolve(p) for p in chap_files]
    if chapter.ref_image:
        rel = from_db_image_path(chapter.ref_image)
        if rel and storage.exists(rel):
            return [storage.resolve(rel)]

    group = chapter.asset_group
    if group:
        group_files = storage.list_files(asset_group_ref_dir(group.id), ALLOWED_IMAGE_SUFFIXES)
        if group_files:
            return [storage.resolve(p) for p in group_files]

    if chapter.story:
        story_files = storage.list_files(story_ref_dir(chapter.story_id), ALLOWED_IMAGE_SUFFIXES)
        if story_files:
            return [storage.resolve(p) for p in story_files]
        if chapter.story.ref_image:
            rel = from_db_image_path(chapter.story.ref_image)
            if rel and storage.exists(rel):
                return [storage.resolve(rel)]
    return []


# ─── 字段校验 helper ──────────────────────────────
def parse_character_profile(body: dict, *, max_chars: int) -> str:
    raw = body.get("characters", "")
    if not isinstance(raw, str):
        raise BadRequest("characters must be a string")
    text = raw.strip()
    if len(text) > max_chars:
        raise BadRequest(f"角色设定过长，最多 {max_chars} 字")
    return text


def parse_asset_group_name(body: dict, fallback: str = "设定组") -> str:
    raw = body.get("name", fallback)
    if not isinstance(raw, str):
        raise BadRequest("name must be a string")
    return (raw.strip() or fallback)[:120]


# ─── 每章目标字数：单一事实源 = 故事圣经 word_count ──────────────
# 向导建书时固化进 bible；导入书时按拆章结果测算中位数写入；
# 写章链路（conversation_tools/anchors._bible_word_count）统一从这里读。
CHAPTER_WORD_MIN = 500
CHAPTER_WORD_MAX = 20_000


def get_bible_word_count(db: Session, story_id: int) -> int | None:
    """读最新故事圣经的每章目标字数，无则 None。"""
    bible = get_story_bible(db, story_id)
    if not bible:
        return None
    wc = bible.get("word_count")
    return int(wc) if isinstance(wc, (int, float)) and wc > 0 else None


def get_story_bible(db: Session, story_id: int) -> dict | None:
    """读最新故事圣经全文，无则 None。"""
    import json

    from app.models.analysis_result import AnalysisResult

    row = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == "story_bible",
        )
        .order_by(AnalysisResult.id.desc())
        .first()
    )
    if not row or not row.payload:
        return None
    try:
        data = json.loads(row.payload)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def set_bible_word_count(db: Session, story_id: int, word_count: int) -> None:
    """把每章目标字数写入最新故事圣经（无圣经则建一条仅含 word_count 的）。"""
    import json

    from app.models.analysis_result import AnalysisResult

    wc = max(CHAPTER_WORD_MIN, min(CHAPTER_WORD_MAX, int(word_count)))
    row = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == "story_bible",
        )
        .order_by(AnalysisResult.id.desc())
        .first()
    )
    if row and row.payload:
        try:
            bible = json.loads(row.payload)
        except Exception:
            bible = {}
        bible["word_count"] = wc
        row.payload = json.dumps(bible, ensure_ascii=False)
        return
    db.add(
        AnalysisResult(
            story_id=story_id,
            analysis_type="story_bible",
            summary="故事圣经",
            payload=json.dumps({"word_count": wc}, ensure_ascii=False),
        )
    )


def save_story_bible(db: Session, story_id: int, bible: dict) -> None:
    """全量保存故事圣经（设定宪章/角色/伏笔计划等）。

    保留已有 word_count：每章字数与设定材料共用同一行 story_bible，
    保存时把现值回填，避免覆盖字数配置。
    """
    import json

    from app.models.analysis_result import AnalysisResult

    merged = {k: v for k, v in (bible or {}).items() if v not in (None, "", [], {})}
    existing_wc = get_bible_word_count(db, story_id)
    if existing_wc:
        merged["word_count"] = existing_wc
    row = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == "story_bible",
        )
        .order_by(AnalysisResult.id.desc())
        .first()
    )
    if row and row.payload:
        try:
            old = json.loads(row.payload)
        except Exception:
            old = {}
        # 旧字段与新字段并集：圣经随写作进度会逐步补全，覆盖式保存会丢增量
        merged = {**old, **merged}
        row.payload = json.dumps(merged, ensure_ascii=False)
        return
    db.add(
        AnalysisResult(
            story_id=story_id,
            analysis_type="story_bible",
            summary="故事圣经",
            payload=json.dumps(merged, ensure_ascii=False),
        )
    )


def estimate_chapter_word_target(chapter_lengths: list[int]) -> int | None:
    """按各章字数中位数估算每章目标字数：四舍五入到整百，clamp 到合法范围。

    中位数抗极端值（网文首尾章常异常短），比均值更能代表"这本书每章多长"。
    章节不足 2 个时样本太少，不估算（返回 None，沿用默认）。
    """
    if len(chapter_lengths) < 2:
        return None
    ordered = sorted(chapter_lengths)
    mid = len(ordered) // 2
    median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    rounded = int(round(median / 100.0) * 100)
    return max(CHAPTER_WORD_MIN, min(CHAPTER_WORD_MAX, rounded))


# ─── 创作蓝图：作品级「写作操作系统」 ─────────────────────────
# 蓝图 = 作者意图 + 写作状态（篇纲/卷纲/节拍/伏笔账本/人物状态/进度/纪律）。
# 单一事实源存 analysis_results(analysis_type="story_blueprint")，
# 写作锚点优先读蓝图、图谱事实做最小集配菜；卷末抽取回填蓝图进度。
BLUEPRINT_TYPE = "story_blueprint"


def get_story_blueprint(db: Session, story_id: int) -> dict | None:
    """读最新创作蓝图，无则 None。"""
    import json

    from app.models.analysis_result import AnalysisResult

    row = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == BLUEPRINT_TYPE,
        )
        .order_by(AnalysisResult.id.desc())
        .first()
    )
    if not row or not row.payload:
        return None
    try:
        data = json.loads(row.payload)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    # 读取时归一契约形态（long 旧数据 acts[].chapters -> volumes，DB 不迁移）
    from app.services.blueprint_service import normalize_blueprint

    return normalize_blueprint(data)


def save_story_blueprint(db: Session, story_id: int, blueprint: dict) -> None:
    """保存创作蓝图：更新当前最新行（单行原地，version 递增）。

    旧实现每次新增版本行——并发写（生成/补全/滚动）各请求基于不同旧基线
    整行覆盖，会互相丢字段（实测：第32章 story 被并发保存清掉）。
    单行更新 + 调用方事务内 get-latest，消除版本竞态；version 仍递增供锚点判断。
    """
    import json

    from app.models.analysis_result import AnalysisResult

    latest = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == BLUEPRINT_TYPE,
        )
        .order_by(AnalysisResult.id.desc())
        .first()
    )
    prev_version = 0
    if latest:
        try:
            prev_version = int((json.loads(latest.payload) or {}).get("version") or 0)
        except (json.JSONDecodeError, TypeError, ValueError):
            prev_version = 0
    blueprint["version"] = prev_version + 1

    if latest:
        latest.summary = str(blueprint.get("premise") or "创作蓝图")[:80]
        latest.payload = json.dumps(blueprint, ensure_ascii=False)
    else:
        db.add(
            AnalysisResult(
                story_id=story_id,
                analysis_type=BLUEPRINT_TYPE,
                summary=str(blueprint.get("premise") or "创作蓝图")[:80],
                payload=json.dumps(blueprint, ensure_ascii=False),
            )
        )
    db.flush()


def update_story_blueprint_inplace(db: Session, story_id: int, blueprint: dict) -> None:
    """原地更新最新蓝图版本（roll 等高频滚动用，不堆版本历史）。"""
    import json

    from app.models.analysis_result import AnalysisResult

    row = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == BLUEPRINT_TYPE,
        )
        .order_by(AnalysisResult.id.desc())
        .first()
    )
    if row is None:
        save_story_blueprint(db, story_id, blueprint)
        return
    row.payload = json.dumps(blueprint, ensure_ascii=False)
    row.summary = str(blueprint.get("premise") or "创作蓝图")[:80]


def empty_blueprint(length_type: str = "long") -> dict:
    """空蓝图骨架（三形态共用，acts 层级可伸缩：长篇篇→卷→章；短剧阶段→集；短篇直章）。"""
    return {
        "version": 1,
        "length_type": length_type,
        "spec": {
            "genre": "",
            "total_chapters": 0,
            "target_words": 0,
            "pov": "",
            "core_experience": "",
        },
        "premise": "",
        "mysteries": [],
        "rules": [],
        "acts": [],
        "beats": [],
        "foreshadowing": [],
        "characters_state": [],
        "aliases": {},
        "ability_state": [],
        "progress": {
            "written_chapters": 0,
            "current_act": "",
            "current_volume": "",
            "next_entry": "",
            "next_goals": [],
            "forbidden": [],
        },
        "discipline": [],
    }


# ─── 长短篇软阈值：结构建议，不拦截写作 ────────────────────────
def detect_length_type(total_chars: int, chapter_count: int) -> str:
    """按字数/章数判定长短篇（导入时自动用；超限只提示不拦截）。"""
    from app.core.config import settings

    if total_chars <= settings.short_story_max_chars and chapter_count <= settings.short_story_max_chapters:
        return "short"
    return "long"


def story_total_chars(chapters: list) -> int:
    """章节纯文本总字数（chapters 需带 novel_content）。

    优先用 word_count 缓存列；NULL（未回填旧数据）回退实时剥 HTML。
    """
    total = 0
    for ch in chapters:
        if ch.word_count is not None:
            total += ch.word_count
        else:
            total += count_content_words(ch.novel_content)
    return total
