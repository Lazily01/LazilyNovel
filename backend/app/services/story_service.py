"""
Story / Volume / Chapter / AssetGroup 业务逻辑。
- 包含 has_ref_image / has_character_profiles 计算（service 注入到 schema）
- 包含资产组三级 ref 解析
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.storage import ALLOWED_IMAGE_SUFFIXES, storage
from app.exceptions import BadRequest, NotFound
from app.models.chapter import Chapter
from app.models.story import Story, StoryAssetGroup, Volume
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
def serialize_story(story: Story) -> dict[str, Any]:
    # 书架统计：章节数 + 总字数 + 最近更新时间（chapters 由调用方 eager load）
    total_words = 0
    for ch in story.chapters:
        # 字数 = novel_content 纯文本长度（去掉 HTML 标签）
        content = ch.novel_content or ""
        total_words += len(re.sub(r"<[^>]+>", "", content))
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
        "length_type": story.length_type or "long",
        "perspective": story.perspective or "third",
        "audience": story.audience or "all",
        "genre": story.genre or "",
        "plots": parse_str_list(story.plots),
        "moods": parse_str_list(story.moods),
        "era": story.era or "",
        "created_at": story.created_at,
        # 书架统计（企业级信息密度：章节/字数/最近更新）
        "chapter_count": len(story.chapters),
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


def reorder_volumes(db: Session, story_id: int, items: list[dict[str, int]]) -> None:
    """两阶段写：先临时大数避免唯一约束冲突，再写目标。"""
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
    """全量保存创作蓝图（新版本覆盖旧版本，保留历史可回溯）。

    保存前递增 version：每次作者编辑/AI生成/回填都算一个新版本，
    写章锚点注入时带版本号，对话中 AI 可知蓝图已更新、旧信息作废。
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

    db.add(
        AnalysisResult(
            story_id=story_id,
            analysis_type=BLUEPRINT_TYPE,
            summary=str(blueprint.get("premise") or "创作蓝图")[:80],
            payload=json.dumps(blueprint, ensure_ascii=False),
        )
    )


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
    """章节纯文本总字数（chapters 需带 novel_content）。"""
    import re

    total = 0
    for ch in chapters:
        total += len(re.sub(r"<[^>]+>", "", ch.novel_content or ""))
    return total
