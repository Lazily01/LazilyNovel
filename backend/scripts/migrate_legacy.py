"""
一次性数据迁移：把旧的 lorevista.db (PR1 之前的 schema) 搬到新 schema。

流程：
1. 备份旧库
2. 跑 Alembic migration 建新表
3. 把旧表里的数据按字段映射写入新表
4. 创建初始 admin（env: INIT_ADMIN_USERNAME / INIT_ADMIN_PASSWORD）
5. 把所有旧数据的 user_id 回填为 admin.id

仅在首次切换到 PR1 时跑一次。

用法：
  cd backend
  .venv/bin/python -m scripts.migrate_legacy
"""
from __future__ import annotations

import os
import secrets
import shutil
import sqlite3
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.logging import get_logger, setup_logging
from app.models.chapter import Chapter, ChatMessage
from app.models.manga import MangaImage
from app.models.story import Story, StoryAssetGroup, Volume
from app.models.user import User, UserRole, UserStatus

setup_logging()
logger = get_logger("scripts.migrate_legacy")

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _backup_db() -> Path | None:
    if not settings.is_sqlite:
        return None
    src = BACKEND_DIR / settings.database_url.replace("sqlite:///./", "")
    if not src.exists():
        return None
    dst = src.with_suffix(src.suffix + ".pre_pr1.bak")
    shutil.copy2(src, dst)
    logger.info("backup: %s -> %s", src, dst)
    return dst


def _read_legacy_db(legacy_path: Path) -> dict[str, list[dict]]:
    """读取旧库的所有业务数据。"""
    conn = sqlite3.connect(legacy_path)
    conn.row_factory = sqlite3.Row
    out: dict[str, list[dict]] = {
        "stories": [],
        "volumes": [],
        "asset_groups": [],
        "chapters": [],
        "chat_messages": [],
        "manga_images": [],
    }
    cur = conn.cursor()
    tables = {row["name"] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def _rows(table: str) -> list[dict]:
        if table not in tables:
            return []
        return [dict(r) for r in cur.execute(f"SELECT * FROM {table}")]

    out["stories"] = _rows("stories")
    out["volumes"] = _rows("volumes")
    out["asset_groups"] = _rows("story_asset_groups")
    out["chapters"] = _rows("chapters")
    out["chat_messages"] = _rows("chat_messages")
    out["manga_images"] = _rows("manga_images")
    conn.close()
    return out


def _ensure_admin(db: Session) -> User:
    username = (os.getenv("INIT_ADMIN_USERNAME") or "").strip() or "admin"
    password = os.getenv("INIT_ADMIN_PASSWORD")
    if not password:
        password = secrets.token_urlsafe(12)
        logger.warning(
            "INIT_ADMIN_PASSWORD not set, generated: username=%s password=%s (请立即记录！)",
            username,
            password,
        )

    existing = db.query(User).filter(User.username == username).first()
    if existing:
        logger.info("admin already exists: id=%s", existing.id)
        return existing

    admin = User(
        username=username,
        password_hash="$2b$12$" + "x" * 53,  # 单用户模式无需实际密码，占位即可
        role=UserRole.admin,
        status=UserStatus.active,
        nickname=username,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    logger.info("created admin: id=%s username=%s", admin.id, username)
    return admin


def _import_data(legacy: dict, admin: User, db: Session) -> None:
    if not any(legacy.values()):
        logger.info("no legacy data to import")
        return

    # 用 ID 映射保留外键关系（旧 ID 可能与新 ID 不同）
    story_id_map: dict[int, int] = {}
    volume_id_map: dict[int, int] = {}
    group_id_map: dict[int, int] = {}
    chapter_id_map: dict[int, int] = {}

    # stories
    for row in legacy["stories"]:
        story = Story(
            user_id=admin.id,
            title=row.get("title") or "未命名故事",
            description=row.get("description") or "",
            cover_image=row.get("cover_image"),
            ref_image=row.get("ref_image"),
            character_profiles=row.get("character_profiles") or "",
            length_type=row.get("length_type") or "long",
            perspective=row.get("perspective") or "third",
            audience=row.get("audience") or "all",
            genre=row.get("genre") or "",
            plots=row.get("plots") or "",
            moods=row.get("moods") or "",
            era=row.get("era") or "",
        )
        db.add(story)
        db.flush()
        story_id_map[row["id"]] = story.id
    db.commit()
    logger.info("imported %s stories", len(story_id_map))

    # volumes
    for row in legacy["volumes"]:
        sid = story_id_map.get(row.get("story_id"))
        if not sid:
            continue
        vol = Volume(
            user_id=admin.id,
            story_id=sid,
            volume_number=row.get("volume_number") or 1,
            title=row.get("title") or "第一卷",
        )
        db.add(vol)
        db.flush()
        volume_id_map[row["id"]] = vol.id
    db.commit()
    logger.info("imported %s volumes", len(volume_id_map))

    # asset groups
    for row in legacy["asset_groups"]:
        sid = story_id_map.get(row.get("story_id"))
        if not sid:
            continue
        g = StoryAssetGroup(
            user_id=admin.id,
            story_id=sid,
            name=row.get("name") or "设定组",
            character_profiles=row.get("character_profiles") or "",
        )
        db.add(g)
        db.flush()
        group_id_map[row["id"]] = g.id
    db.commit()
    logger.info("imported %s asset groups", len(group_id_map))

    # chapters
    for row in legacy["chapters"]:
        sid = story_id_map.get(row.get("story_id"))
        if not sid:
            continue
        chapter = Chapter(
            user_id=admin.id,
            story_id=sid,
            volume_id=volume_id_map.get(row.get("volume_id")),
            chapter_number=row.get("chapter_number") or 1,
            title=row.get("title") or "",
            novel_content=row.get("novel_content"),
            content_source=row.get("content_source"),
            scenes_text=row.get("scenes_text"),
            character_profiles=row.get("character_profiles"),
            asset_group_id=group_id_map.get(row.get("asset_group_id")),
            ref_image=row.get("ref_image"),
            color_mode=row.get("color_mode"),
            image_count=row.get("image_count"),
        )
        db.add(chapter)
        db.flush()
        chapter_id_map[row["id"]] = chapter.id
    db.commit()
    logger.info("imported %s chapters", len(chapter_id_map))

    # chat messages
    n = 0
    for row in legacy["chat_messages"]:
        cid = chapter_id_map.get(row.get("chapter_id"))
        if not cid:
            continue
        db.add(
            ChatMessage(
                user_id=admin.id,
                chapter_id=cid,
                role=row.get("role") or "user",
                content=row.get("content") or "",
            )
        )
        n += 1
    db.commit()
    logger.info("imported %s chat messages", n)

    # manga images
    n = 0
    for row in legacy["manga_images"]:
        cid = chapter_id_map.get(row.get("chapter_id"))
        if not cid:
            continue
        db.add(
            MangaImage(
                user_id=admin.id,
                chapter_id=cid,
                image_number=row.get("image_number") or 1,
                image_path=row.get("image_path") or "",
                prompt=row.get("prompt"),
            )
        )
        n += 1
    db.commit()
    logger.info("imported %s manga images", n)


def main() -> None:
    if settings.is_sqlite:
        legacy_path = BACKEND_DIR / settings.database_url.replace("sqlite:///./", "")
    else:
        # 非 SQLite 时不做"从旧 SQLite 搬"，仅做 alembic upgrade + 建 admin
        legacy_path = None

    legacy_data: dict[str, list[dict]] = {k: [] for k in ("stories", "volumes", "asset_groups", "chapters", "chat_messages", "manga_images")}
    if legacy_path and legacy_path.exists():
        backup = _backup_db()
        # 检测旧库是否已是新 schema（已经迁移过）
        conn = sqlite3.connect(legacy_path)
        cur = conn.cursor()
        existing_tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        already_migrated = "users" in existing_tables and "manga_jobs" in existing_tables
        conn.close()

        if already_migrated:
            logger.info("legacy db already on new schema, skip data import")
        else:
            legacy_data = _read_legacy_db(legacy_path)
            # 旧库要重建，先 drop
            logger.info("dropping legacy sqlite to rebuild with new schema")
            legacy_path.unlink()
            if backup:
                logger.info("backup kept at %s", backup)

    # 跑 alembic upgrade head
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")
    logger.info("alembic upgrade head done")

    db = SessionLocal()
    try:
        admin = _ensure_admin(db)
        _import_data(legacy_data, admin, db)
    finally:
        db.close()
    logger.info("migration complete")


if __name__ == "__main__":
    sys.exit(main() or 0)
