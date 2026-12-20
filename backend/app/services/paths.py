"""
所有 manga_outputs 下的相对路径生成集中在这里。
任何业务代码都不允许自己拼路径，统一过这里 → 未来切 S3 只改这里。
"""
from __future__ import annotations

from pathlib import Path

from app.core.storage import storage


# ─── 顶层目录 ───────────────────────────────────────────
COVERS_DIR = "covers"
THUMBS_DIR = ".thumbs"


def cover_relpath(filename: str) -> str:
    return f"{COVERS_DIR}/{filename}"


# ─── 章节级 ─────────────────────────────────────────────
def chapter_dir(chapter_id: int) -> str:
    return f"chapter_{chapter_id}"


def chapter_image_relpath(chapter_id: int, filename: str) -> str:
    return f"{chapter_dir(chapter_id)}/{filename}"


def chapter_ref_dir(chapter_id: int) -> str:
    return f"{chapter_dir(chapter_id)}/ref_images"


def chapter_ref_relpath(chapter_id: int, filename: str) -> str:
    return f"{chapter_ref_dir(chapter_id)}/{filename}"


# ─── 故事级 ─────────────────────────────────────────────
def story_dir(story_id: int) -> str:
    return f"story_{story_id}"


def story_ref_dir(story_id: int) -> str:
    return f"{story_dir(story_id)}/ref_images"


def story_ref_relpath(story_id: int, filename: str) -> str:
    return f"{story_ref_dir(story_id)}/{filename}"


# ─── 资产组级 ──────────────────────────────────────────
def asset_group_dir(group_id: int) -> str:
    return f"asset_groups/group_{group_id}"


def asset_group_ref_dir(group_id: int) -> str:
    return f"{asset_group_dir(group_id)}/ref_images"


def asset_group_ref_relpath(group_id: int, filename: str) -> str:
    return f"{asset_group_ref_dir(group_id)}/{filename}"


# ─── 缩略图 ────────────────────────────────────────────
def thumb_relpath(rel_path: str, width: int) -> str:
    """返回缩略图缓存路径（rel_path 是原图的相对路径）。"""
    return f"{THUMBS_DIR}/w{width}/{rel_path}.webp"


# ─── 绝对路径访问（仅给需要 Path 的工具，比如 Pillow 加载） ───
def abs_path(rel_path: str) -> Path:
    return storage.resolve(rel_path)


def manga_outputs_root() -> Path:
    return storage.root


# ─── DB 字段需要的"含 manga_outputs 前缀"的路径 ───────────
# 历史代码在 image_path 字段里存的是 "manga_outputs/chapter_x/yyy.png"
# 而不是单纯的 "chapter_x/yyy.png"。新路径继续兼容这个习惯：
MANGA_OUTPUTS_PREFIX = "manga_outputs/"


def to_db_image_path(rel_path: str) -> str:
    """把 storage 相对路径转成 DB 字段值（带 manga_outputs/ 前缀）。"""
    if rel_path.startswith(MANGA_OUTPUTS_PREFIX):
        return rel_path
    return MANGA_OUTPUTS_PREFIX + rel_path


def from_db_image_path(db_path: str | None) -> str | None:
    """把 DB 字段值转回 storage 相对路径。"""
    if not db_path:
        return None
    if db_path.startswith(MANGA_OUTPUTS_PREFIX):
        return db_path[len(MANGA_OUTPUTS_PREFIX) :]
    return db_path
