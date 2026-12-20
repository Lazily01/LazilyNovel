"""故事整体导入 / 导出（zip 包）+ 纯文本导出（md/txt）。"""
from __future__ import annotations

import asyncio
import datetime
import io
import json
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.logging import get_logger
from app.core.storage import ALLOWED_IMAGE_SUFFIXES, storage
from app.deps import get_current_user, get_owned_story
from app.exceptions import BadRequest, NotFound, PayloadTooLarge
from shared.models.chapter import Chapter, ChatMessage
from app.models.manga import MangaImage
from shared.models.story import Story, StoryAssetGroup
from shared.models.user import User
from app.services import story_service
from app.services.story_package import (
    FORMAT as EXPORT_FORMAT, VERSION as EXPORT_VERSION, STORY_FIELDS, CHAPTER_FIELDS,
    export_related, parse_package, remap_id, restore_related,
)
from app.services.paths import (
    asset_group_ref_dir,
    chapter_dir,
    chapter_ref_dir,
    cover_relpath,
    from_db_image_path,
    story_ref_dir,
)
from app.utils.helpers import iso
from app.utils.scenes import parse_scenes_text, serialize_scenes

logger = get_logger("routers.import_export")

router = APIRouter(prefix="/api/stories", tags=["import-export"], dependencies=[Depends(get_current_user)])


def _safe_zip_name(name: str) -> str:
    clean = name.replace("\\", "/").lstrip("/")
    if not clean or clean.startswith("../") or "/../" in clean or clean == "..":
        raise BadRequest("非法的导出资源路径")
    return clean


def _zip_add_storage(zf: zipfile.ZipFile, added: set[str], zip_name: str, rel_path: str | None) -> str | None:
    if not rel_path:
        return None
    if not storage.exists(rel_path):
        return None
    abs_path = storage.resolve(rel_path)
    if not abs_path.is_file():
        return None
    safe = _safe_zip_name(zip_name)
    if safe not in added:
        zf.write(abs_path, safe)
        added.add(safe)
    return safe


def _list_dir_files(rel_dir: str) -> list[str]:
    return storage.list_files(rel_dir, ALLOWED_IMAGE_SUFFIXES)


@router.get("/{story_id}/export")
def export_story(story: Story = Depends(get_owned_story)):
    from app.core.database import SessionLocal

    # Metadata, manuscript and memory must describe one database snapshot.
    with SessionLocal() as db:
        if db.bind.dialect.name == 'postgresql':
            db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
        snapshot = db.get(Story, story.id)
        if snapshot is None:
            raise NotFound('作品不存在')
        return _export_story(snapshot, db)


def _export_story(story, db):
    buf = io.BytesIO()
    manifest: dict = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "story": {
            "source_id": story.id,
            "title": story.title,
            "description": story.description or "",
            "character_profiles": story.character_profiles or "",
            "created_at": iso(story.created_at),
            "cover_image": None,
            "ref_images": [],
            "asset_groups": [],
            "chapters": [],
            **{field: getattr(story, field) for field in STORY_FIELDS},
        },
        "related": export_related(db, story),
    }

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        added: set[str] = set()
        asset_group_keys: dict[int, str] = {}

        # cover
        if story.cover_image:
            cover_rel = from_db_image_path(story.cover_image)
            if cover_rel:
                ext = Path(cover_rel).suffix or ".png"
                manifest["story"]["cover_image"] = _zip_add_storage(zf, added, f"assets/cover{ext}", cover_rel)

        # story refs
        for idx, rel in enumerate(_list_dir_files(story_ref_dir(story.id)), start=1):
            ext = Path(rel).suffix or ".png"
            asset = _zip_add_storage(zf, added, f"assets/story_ref_images/{idx:03d}{ext}", rel)
            if asset:
                manifest["story"]["ref_images"].append(asset)

        # 兼容老 DB 字段
        if story.ref_image:
            old_rel = from_db_image_path(story.ref_image)
            if old_rel and storage.exists(old_rel):
                idx = len(manifest["story"]["ref_images"]) + 1
                ext = Path(old_rel).suffix or ".png"
                asset = _zip_add_storage(zf, added, f"assets/story_ref_images/{idx:03d}{ext}", old_rel)
                if asset:
                    manifest["story"]["ref_images"].append(asset)

        # asset groups
        for group_idx, group in enumerate(story.asset_groups, start=1):
            key = f"group_{group_idx:03d}"
            asset_group_keys[group.id] = key
            gm = {
                "key": key,
                "name": group.name,
                "character_profiles": group.character_profiles or "",
                "ref_images": [],
            }
            for ref_idx, rel in enumerate(_list_dir_files(asset_group_ref_dir(group.id)), start=1):
                ext = Path(rel).suffix or ".png"
                asset = _zip_add_storage(
                    zf, added, f"assets/asset_groups/{key}/ref_images/{ref_idx:03d}{ext}", rel
                )
                if asset:
                    gm["ref_images"].append(asset)
            manifest["story"]["asset_groups"].append(gm)

        # chapters
        for chapter in story.chapters:
            scenes = parse_scenes_text(chapter.scenes_text)
            cm = {
                "source_id": chapter.id,
                "chapter_number": chapter.chapter_number,
                # 2026-09-27：清单此前漏了 title，导出→导入后全部章节变无名
                "title": chapter.title,
                "novel_content": chapter.novel_content or "",
                "content_source": chapter.content_source,
                "scenes_text": serialize_scenes(scenes) if scenes else "",
                "character_profiles": chapter.character_profiles or "",
                "asset_group_key": asset_group_keys.get(chapter.asset_group_id) if chapter.asset_group_id else None,
                "color_mode": chapter.color_mode if chapter.color_mode in ("bw", "color") else None,
                "image_count": chapter.image_count,
                "created_at": iso(chapter.created_at),
                "messages": [
                    {"role": m.role, "content": m.content, "created_at": iso(m.created_at)}
                    for m in chapter.messages
                ],
                "ref_images": [],
                "images": [],
                **{field: getattr(chapter, field) for field in CHAPTER_FIELDS},
            }
            chapter_prefix = f"assets/chapters/{chapter.chapter_number:03d}"

            for idx, rel in enumerate(_list_dir_files(chapter_ref_dir(chapter.id)), start=1):
                ext = Path(rel).suffix or ".png"
                asset = _zip_add_storage(zf, added, f"{chapter_prefix}/ref_images/{idx:03d}{ext}", rel)
                if asset:
                    cm["ref_images"].append(asset)

            for img in chapter.images:
                rel = from_db_image_path(img.image_path)
                ext = Path(rel).suffix.lower() if rel else ".png"
                asset = _zip_add_storage(zf, added, f"{chapter_prefix}/images/{img.image_number:03d}{ext}", rel)
                cm["images"].append(
                    {
                        "image_number": img.image_number,
                        "image_path": asset,
                        "prompt": img.prompt or "",
                        "created_at": iso(img.created_at),
                    }
                )
            manifest["story"]["chapters"].append(cm)

        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, separators=(',', ':'), default=iso, allow_nan=False))
        if sum(info.file_size for info in zf.infolist()) > settings.max_import_zip_bytes:
            raise PayloadTooLarge('作品备份超过当前导入大小上限，请先调整备份大小配置')

    buf.seek(0)
    safe_title = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in story.title).strip("_")
    safe_title = safe_title or f"story_{story.id}"
    download_name = f"{safe_title}_懒人写作.zip"
    headers = {
        "Content-Disposition": (
            f'attachment; filename="story_{story.id}.zip"; '
            f"filename*=UTF-8''{quote(download_name)}"
        )
    }
    # BytesIO iteration is line-based. Fact traces/vectors can contain millions
    # of lines; fixed chunks avoid one thread-pool round trip per JSON line.
    return StreamingResponse(iter(lambda: buf.read(64 * 1024), b''), media_type="application/zip", headers=headers)


def _require_zip_member(zf: zipfile.ZipFile, name: str | None) -> str | None:
    if not name:
        return None
    clean = _safe_zip_name(name)
    if clean not in zf.namelist():
        raise BadRequest(f"导入包缺少资源：{clean}")
    info = zf.getinfo(clean)
    if info.is_dir():
        raise BadRequest(f"资源是目录：{clean}")
    if Path(clean).suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        raise BadRequest(f"不支持的图片类型：{clean}")
    return clean


def _copy_zip_asset(zf: zipfile.ZipFile, member: str | None, target_rel: str, written: list[str]) -> bool:
    member = _require_zip_member(zf, member)
    if not member:
        return False
    storage.write_bytes(target_rel, zf.read(member))
    written.append(target_rel)
    return True


@router.post("/import")
async def import_story(
    request: Request,
    user: User = Depends(get_current_user),
):
    """导入作品包（zip）。解包 + 逐章落库是同步重活（大包几百章带图），放线程池跑。"""
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > settings.max_import_zip_bytes:
            raise PayloadTooLarge(f'备份包超过 {settings.max_import_zip_bytes // (1024 * 1024)}MB 上限')
        body.extend(chunk)
    if not body:
        raise BadRequest("导入包为空")
    if len(body) > settings.max_import_zip_bytes:
        raise PayloadTooLarge(
            f"Import package too large. Max {settings.max_import_zip_bytes // (1024 * 1024)}MB"
        )
    logger.info("Import package received: %.1f MB", len(body) / (1024 * 1024))
    # 解包（zip 解压 + 图片写盘）+ 几百次 INSERT 都是同步调用：留在事件循环里会让
    # 其它请求（含自动保存）整段卡住，所以整块搬到线程池。
    return await asyncio.to_thread(_import_story_sync, body, user.id)


def _import_story_sync(body: bytes, user_id: int) -> dict:
    """zip 解析 + 建故事/章节/资产 + 图片落盘。同步函数，仅在 to_thread 里调用。"""
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        written_assets: list[str] = []
        committed = False
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as zf:
                if len(set(zf.namelist())) != len(zf.namelist()):
                    raise BadRequest('备份包存在重复文件名')
                if "manifest.json" not in zf.namelist():
                    raise BadRequest("导入包缺少 manifest.json")
                total = sum(info.file_size for info in zf.infolist())
                if total > settings.max_import_zip_bytes:
                    raise PayloadTooLarge(
                        f"Import package expands beyond {settings.max_import_zip_bytes // (1024 * 1024)}MB"
                    )

                try:
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
                    raise BadRequest("manifest.json 格式无效") from exc
                package = parse_package(manifest)
                story_data = package.story.model_dump()
                chapters_data = story_data['chapters']

                story = Story(
                    user_id=user_id,
                    title=str(story_data.get("title") or "Imported Story"),
                    description=str(story_data.get("description") or ""),
                    character_profiles=str(story_data.get("character_profiles") or ""),
                    **{field: story_data[field] for field in STORY_FIELDS
                       if field != 'style_template_id' and story_data[field] is not None},
                )
                db.add(story)
                db.flush()
                maps = {'stories': {package.story.source_id: story.id}, 'chapters': {},
                        'analyzer_novels': {str(package.story.source_id): str(story.id)}}
                restore_related(db, package, story, maps, before_chapters=True)
                story.style_template_id = remap_id(maps, 'prompt_templates', package.story.style_template_id)

                # 每章目标字数：按导入章节测算中位数写入故事圣经
                import re as _re

                from app.services import story_service as _ss

                _zip_lengths = [
                    len(_re.sub(r"<[^>]+>", "", str(c.get("novel_content") or "")))
                    for c in chapters_data
                    if isinstance(c, dict)
                ]
                _zip_target = _ss.estimate_chapter_word_target(_zip_lengths)
                if _zip_target and package.version < 3:
                    _ss.set_bible_word_count(db, story.id, _zip_target)

                cover_member = _require_zip_member(zf, story_data.get("cover_image"))
                if cover_member:
                    ext = Path(cover_member).suffix.lower() or ".png"
                    filename = f"cover_{story.id}_{uuid.uuid4().hex[:8]}{ext}"
                    _copy_zip_asset(zf, cover_member, cover_relpath(filename), written_assets)
                    story.cover_image = f"manga_outputs/{cover_relpath(filename)}"

                for ref_member in story_data.get("ref_images", []) or []:
                    member = _require_zip_member(zf, ref_member)
                    if not member:
                        continue
                    ext = Path(member).suffix.lower() or ".png"
                    filename = f"ref_{uuid.uuid4().hex[:8]}{ext}"
                    _copy_zip_asset(zf, member, f"{story_ref_dir(story.id)}/{filename}", written_assets)

                group_key_to_id: dict[str, int] = {}
                restored_chapters: list[tuple[Chapter, dict]] = []
                for group_idx, gd in enumerate(story_data.get("asset_groups", []) or [], start=1):
                    if not isinstance(gd, dict):
                        continue
                    key = str(gd.get("key") or f"group_{group_idx:03d}")
                    group = StoryAssetGroup(
                        user_id=user_id,
                        story_id=story.id,
                        name=str(gd.get("name") or f"设定组 {group_idx}")[:120],
                        character_profiles=str(gd.get("character_profiles") or ""),
                    )
                    db.add(group)
                    db.flush()
                    group_key_to_id[key] = group.id
                    for ref_member in gd.get("ref_images", []) or []:
                        member = _require_zip_member(zf, ref_member)
                        if not member:
                            continue
                        ext = Path(member).suffix.lower() or ".png"
                        filename = f"ref_{uuid.uuid4().hex[:8]}{ext}"
                        _copy_zip_asset(zf, member, f"{asset_group_ref_dir(group.id)}/{filename}", written_assets)

                for cd in sorted(chapters_data, key=lambda c: int(c.get("chapter_number", 0))):
                    if not isinstance(cd, dict):
                        raise BadRequest("Invalid chapter entry")
                    chapter_number = int(cd.get("chapter_number") or 0)
                    if chapter_number <= 0:
                        raise BadRequest("Chapter numbers must be positive")
                    chapter = Chapter(
                        user_id=user_id,
                        story_id=story.id,
                        chapter_number=chapter_number,
                        title=str(cd.get("title") or "")[:255],
                        novel_content=str(cd.get("novel_content") or ""),
                        content_source=cd.get("content_source"),
                        scenes_text=str(cd.get("scenes_text") or ""),
                        character_profiles=str(cd.get("character_profiles") or "") or None,
                        asset_group_id=group_key_to_id.get(str(cd.get("asset_group_key") or "")) or None,
                        color_mode=cd.get("color_mode") if cd.get("color_mode") in ("bw", "color") else None,
                        image_count=cd.get("image_count")
                        if cd.get("image_count") in [4, 6, 8, 10, 12, 15, 20]
                        else None,
                        volume_id=remap_id(maps, 'volumes', cd.get('volume_id')),
                        **{field: cd[field] for field in CHAPTER_FIELDS
                           if field not in ('volume_id', 'facts_content_hash') and cd[field] is not None},
                    )
                    db.add(chapter)
                    db.flush()
                    maps['chapters'][cd.get('source_id')] = chapter.id
                    restored_chapters.append((chapter, cd))

                    for md in cd.get("messages", []) or []:
                        if not isinstance(md, dict):
                            continue
                        role = str(md.get("role") or "")
                        content = str(md.get("content") or "")
                        if role in ("user", "assistant", "system") and content:
                            db.add(ChatMessage(user_id=user_id, chapter_id=chapter.id, role=role, content=content,
                                               **({'created_at': md['created_at']} if md.get('created_at') else {})))

                    for ref_member in cd.get("ref_images", []) or []:
                        member = _require_zip_member(zf, ref_member)
                        if not member:
                            continue
                        ext = Path(member).suffix.lower() or ".png"
                        filename = f"ref_{uuid.uuid4().hex[:8]}{ext}"
                        _copy_zip_asset(zf, member, f"{chapter_ref_dir(chapter.id)}/{filename}", written_assets)

                    for img_data in sorted(cd.get("images", []) or [], key=lambda i: int(i.get("image_number", 0))):
                        if not isinstance(img_data, dict):
                            continue
                        n = int(img_data.get("image_number") or 0)
                        if n <= 0:
                            continue
                        member = _require_zip_member(zf, img_data.get("image_path"))
                        if not member:
                            continue
                        ext = Path(member).suffix.lower() or ".png"
                        filename = f"panel_{n:02d}_{uuid.uuid4().hex[:8]}{ext}"
                        _copy_zip_asset(zf, member, f"{chapter_dir(chapter.id)}/{filename}", written_assets)
                        db.add(
                            MangaImage(
                                user_id=user_id,
                                chapter_id=chapter.id,
                                image_number=n,
                                image_path=f"manga_outputs/{chapter_dir(chapter.id)}/{filename}",
                                prompt=str(img_data.get("prompt") or ""),
                                **({'created_at': img_data['created_at']} if img_data.get('created_at') else {}),
                            )
                        )

                if not chapters_data and package.version < 3:
                    db.add(Chapter(user_id=user_id, story_id=story.id, chapter_number=1))

                restore_related(db, package, story, maps, before_chapters=False)
                db.flush()
                # A restored manuscript is inserted before its matching memory.
                # Set the saved sync ledger only after both exist; the normal
                # new-content hook must not turn a restored digest into pending.
                for chapter, cd in restored_chapters:
                    chapter.facts_content_hash = cd.get('facts_content_hash')
                db.flush()
                for chapter, cd in restored_chapters:
                    if cd.get('updated_at') is not None:
                        chapter.updated_at = cd['updated_at']
                if package.story.updated_at is not None:
                    story.updated_at = package.story.updated_at
                db.commit()
                committed = True
        except zipfile.BadZipFile as exc:
            db.rollback()
            raise BadRequest("Import package is not a valid zip file") from exc
        except BadRequest:
            db.rollback()
            raise
        except (IntegrityError, ValueError) as exc:
            db.rollback()
            raise BadRequest('备份中的记录或关联无效，未恢复任何作品') from exc
        except Exception:
            db.rollback()
            logger.exception("Failed to import story package")
            raise
        finally:
            if not committed:
                for asset in written_assets:
                    storage.delete(asset)

        # L5：refresh/serialize 放在 try 之外--commit 已完成，若此处失败不应 rollback
        # （rollback 撤不回已提交数据，反而让用户以为导入失败、重试导致重复故事）
        db.refresh(story)
        return story_service.serialize_story(story)


# ─── 纯文本导出 ────────────────────────────────────────


def _html_to_text(html: str) -> str:
    """HTML 转纯文本（统一实现，见 chapter_text.html_to_text）。"""
    from app.services.chapter_text import html_to_text

    return html_to_text(html)


@router.get("/{story_id}/export/markdown")
def export_markdown(story: Story = Depends(get_owned_story)):
    """导出为 Markdown 文件。"""
    lines = [f"# {story.title}\n"]
    if story.description:
        lines.append(f"> {story.description}\n")

    # 按卷分组
    volumes = sorted(story.volumes, key=lambda v: v.volume_number)
    for vol in volumes:
        vol_chapters = sorted(vol.chapters, key=lambda c: c.chapter_number)
        if not vol_chapters:
            continue
        lines.append(f"\n## {vol.title}\n")
        for ch in vol_chapters:
            title = ch.title or f"第{ch.chapter_number}章"
            lines.append(f"\n### {title}\n")
            content = _html_to_text(ch.novel_content or "")
            if content:
                lines.append(content + "\n")

    # 无卷的章节
    orphan_chapters = [c for c in story.chapters if c.volume_id is None]
    for ch in sorted(orphan_chapters, key=lambda c: c.chapter_number):
        title = ch.title or f"第{ch.chapter_number}章"
        lines.append(f"\n### {title}\n")
        content = _html_to_text(ch.novel_content or "")
        if content:
            lines.append(content + "\n")

    md_text = "\n".join(lines)
    safe_title = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in story.title).strip("_")
    safe_title = safe_title or f"story_{story.id}"
    download_name = f"{safe_title}.md"
    return PlainTextResponse(
        content=md_text,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="story_{story.id}.md"; '
                f"filename*=UTF-8''{quote(download_name)}"
            )
        },
    )


@router.get("/{story_id}/export/txt")
def export_txt(story: Story = Depends(get_owned_story)):
    """导出为纯文本文件。"""
    lines = [story.title, "=" * len(story.title), ""]

    volumes = sorted(story.volumes, key=lambda v: v.volume_number)
    for vol in volumes:
        vol_chapters = sorted(vol.chapters, key=lambda c: c.chapter_number)
        if not vol_chapters:
            continue
        lines.append(f"\n{vol.title}\n{'-' * len(vol.title)}\n")
        for ch in vol_chapters:
            title = ch.title or f"第{ch.chapter_number}章"
            lines.append(f"\n{title}\n")
            content = _html_to_text(ch.novel_content or "")
            if content:
                lines.append(content + "\n")

    orphan_chapters = [c for c in story.chapters if c.volume_id is None]
    for ch in sorted(orphan_chapters, key=lambda c: c.chapter_number):
        title = ch.title or f"第{ch.chapter_number}章"
        lines.append(f"\n{title}\n")
        content = _html_to_text(ch.novel_content or "")
        if content:
            lines.append(content + "\n")

    txt_text = "\n".join(lines)
    safe_title = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in story.title).strip("_")
    safe_title = safe_title or f"story_{story.id}"
    download_name = f"{safe_title}.txt"
    return PlainTextResponse(
        content=txt_text,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="story_{story.id}.txt"; '
                f"filename*=UTF-8''{quote(download_name)}"
            )
        },
    )
