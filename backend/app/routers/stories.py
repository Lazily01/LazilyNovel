"""故事 CRUD + 封面上传 + 角色设定（故事级）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.storage import storage
from app.deps import get_current_user, get_db, get_owned_story
from app.models.chapter import Chapter
from app.models.story import Story, Volume
from app.models.user import User
from app.schemas.story import StoryCreate, StoryUpdate
from app.services import story_service
from app.services.paths import (
    cover_relpath,
    from_db_image_path,
    story_dir,
)
from app.utils.helpers import dump_str_list
from app.utils.images import decode_base64_png, random_image_filename

router = APIRouter(prefix="/api/stories", tags=["stories"], dependencies=[Depends(get_current_user)])


@router.post("")
def create_story(
    body: StoryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    story = Story(
        user_id=user.id,
        title=body.title,
        description=body.description,
        length_type=body.length_type or "long",
        perspective=body.perspective or "third",
        audience=body.audience or "all",
        genre=body.genre or "",
        plots=dump_str_list(body.plots),
        moods=dump_str_list(body.moods),
        era=body.era or "",
    )
    db.add(story)
    db.flush()
    volume = Volume(
        user_id=user.id,
        story_id=story.id,
        volume_number=1,
        title="第一卷",
    )
    db.add(volume)
    db.flush()
    chapter = Chapter(
        user_id=user.id,
        story_id=story.id,
        volume_id=volume.id,
        chapter_number=1,
    )
    db.add(chapter)
    db.commit()
    db.refresh(story)
    return story_service.serialize_story(story)


@router.get("")
def list_stories(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(Story)
    if not user.is_admin:
        q = q.filter(Story.user_id == user.id)
    stories = q.order_by(Story.created_at.desc()).all()
    return [story_service.serialize_story(s) for s in stories]


@router.get("/{story_id}")
def get_story(story: Story = Depends(get_owned_story)):
    return story_service.serialize_story(story)


@router.put("/{story_id}")
def update_story(
    body: StoryUpdate,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    if body.title is not None:
        story.title = body.title
    if body.description is not None:
        story.description = body.description
    if body.length_type is not None:
        story.length_type = body.length_type
    if body.perspective is not None:
        story.perspective = body.perspective
    if body.audience is not None:
        story.audience = body.audience
    if body.genre is not None:
        story.genre = body.genre
    if body.plots is not None:
        story.plots = dump_str_list(body.plots)
    if body.moods is not None:
        story.moods = dump_str_list(body.moods)
    if body.era is not None:
        story.era = body.era
    db.commit()
    db.refresh(story)
    return story_service.serialize_story(story)


@router.delete("/{story_id}")
def delete_story(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    sid = story.id
    from app.models.manga import MangaImage

    # 1. 先收集需要清理的文件路径（删 DB 前，趁记录还在）
    chapter_ids_with_images = [
        cid for (cid,) in (
            db.query(MangaImage.chapter_id)
            .join(Chapter, Chapter.id == MangaImage.chapter_id)
            .filter(Chapter.story_id == sid)
            .distinct()
            .all()
        )
    ]
    cover_rel = from_db_image_path(story.cover_image) if story.cover_image else None

    # 2. 先删数据库（事务保证：要么全删，要么回滚，不会半删）
    try:
        db.delete(story)
        db.commit()
    except Exception:
        db.rollback()
        from app.core.logging import get_logger
        get_logger("stories").warning("删除作品失败 story_id=%s", sid, exc_info=True)
        from app.exceptions import StorageError
        raise StorageError("删除作品失败，请重试")

    # 3. DB 删成功后再清理文件（文件删失败不影响数据一致性，仅留孤儿文件）
    for cid in chapter_ids_with_images:
        try:
            storage.delete_tree(f"chapter_{cid}")
        except Exception:
            logger.debug("删除故事时清理章节文件失败", exc_info=True)
            pass
    if cover_rel:
        try:
            storage.delete(cover_rel)
        except Exception:
            logger.debug("删除故事时清理封面失败", exc_info=True)
            pass
    try:
        storage.delete_tree(story_dir(sid))
    except Exception:
        pass

    # 4. 验证：确认数据库中确实已无该作品
    remaining = db.query(Story).filter(Story.id == sid).first()
    return {
        "ok": remaining is None,
        "deleted_story_id": sid,
        "cleaned_chapter_files": len(chapter_ids_with_images),
    }


@router.post("/{story_id}/upload-cover")
async def upload_cover(
    request: Request,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    body = await request.json()
    img_bytes = decode_base64_png(body.get("image", ""))

    if story.cover_image:
        old = from_db_image_path(story.cover_image)
        if old:
            storage.delete(old)

    filename = random_image_filename(f"cover_{story.id}")
    rel = cover_relpath(filename)
    storage.write_bytes(rel, img_bytes)
    story.cover_image = f"manga_outputs/{rel}"
    db.commit()
    db.refresh(story)
    return {"cover_image": story.cover_image}


# ─── 故事级角色设定 ────────────────────────────────
@router.get("/{story_id}/characters")
def get_story_characters(story: Story = Depends(get_owned_story)):
    return {"characters": (story.character_profiles or "").strip()}


@router.put("/{story_id}/characters")
async def save_story_characters(
    request: Request,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    body = await request.json()
    text = story_service.parse_character_profile(
        body, max_chars=settings.max_character_profile_chars
    )
    story.character_profiles = text
    db.commit()
    return {"ok": True}


# ─── 小说拆书：导入 txt 自动拆章 ──────────────────────

import re as _re
import asyncio as _asyncio

# 常见章节标题模式（按优先级排序）
_CHAPTER_PATTERNS = [
    # 第X章 / 第X节 / 第X回 / 第X卷 → 覆盖中文数字+阿拉伯数字
    r"^第[零一二三四五六七八九十百千万\d]+[章节回卷部集篇](?:[\s　].*)?$",
    # Chapter X / CHAPTER X（英文）
    r"^(?:Chapter|CHAPTER)\s+\d+",
    # 纯数字标题：1. / 1、/ 001 / 0001
    r"^(?:\d{1,4})[\.、\s\)）](?![\d%])",
    # 卷X / 部X / 篇X
    r"^[卷部篇][零一二三四五六七八九十百千万\d]+",
    # 序章/楔子/引子/终章/尾声/番外/后记 → 特殊章节
    r"^(?:序章|楔子|引子|前言|终章|尾声|大结局|番外[零一二三四五六七八九十百千万\d]*|后记|完结感言|上架感言)",
    # 第X章 无空格紧随标题 → 日轻/台轻常见
    r"^第[零一二三四五六七八九十百千万\d]+章(?=\S)",
    # 零一二三...（纯中文数字开头的行，很可能是章节标题）
    r"^[零一二三四五六七八九十百千万]{2,}(?:[\s　].*)?$",
]

# 章节标题最小长度（过滤正文碎片误判），特殊短标题除外
_MIN_CHAPTER_TITLE_LEN = 4
_SHORT_SPECIAL_TITLES = {"序章", "楔子", "引子", "前言", "终章", "尾声", "后记", "番外", "第一章", "大结局", "上"}

# 小节/段落标记（不作为章节边界）
_SECTION_MARKERS = _re.compile(r"^【[^】]{1,6}】$")

# ─── 书籍元信息提取 ──────────────────────────────────

# 书名：《xxx》
_BOOK_TITLE_RE = _re.compile(r"《([^》]{1,60})》")
# 作者：作者：xxx / 作者:xxx / 著：xxx
_AUTHOR_RE = _re.compile(r"(?:作者|著者|作\s*者)\s*[:：]\s*([^\s，,。；;\n]{1,30})")
# 简介起始标记
_DESC_MARKERS = ("内容简介", "内容介绍", "简介", "作品简介", "故事简介", "内容梗概")
# 元信息行特征词（这些行属于书籍信息，不是正文）
_META_KEYWORDS = (
    "作者", "著", "下载", "整理", "论坛", "免责声明", "版权", "仅供",
    "txt", "TXT", "更新", "字数", "分类", "状态", "最新章节", "本书",
    "声明", "转载", "电子书", "首发", "书友", "扫描", "校对",
)


def _extract_book_metadata(preamble: str) -> dict:
    """从书籍开头的元信息段落提取结构化字段。

    输入示例：
        《我的美女老师》（校对版全本）
        作者：黑夜
        内容简介：讲述了秦朝一个普通青年……
        本书由XX论坛整理，仅供试读

    返回：{"title": "我的美女老师", "author": "黑夜", "description": "讲述了..."}
    缺失的字段不会出现在返回值中。
    """
    result: dict = {}
    if not preamble:
        return result

    # 书名
    title_match = _BOOK_TITLE_RE.search(preamble)
    if title_match:
        result["title"] = title_match.group(1).strip()

    # 作者
    author_match = _AUTHOR_RE.search(preamble)
    if author_match:
        result["author"] = author_match.group(1).strip()

    # 简介：从"内容简介"标记后提取，到下一个明显的元信息行/空行为止
    for marker in _DESC_MARKERS:
        idx = preamble.find(marker)
        if idx == -1:
            continue
        after = preamble[idx + len(marker):].lstrip("：: \n")
        # 取到第一个含元信息关键词的行之前
        desc_lines: list[str] = []
        for line in after.split("\n"):
            line = line.strip()
            if not line:
                if desc_lines:
                    break
                continue
            # 遇到来源/版权类行就停止
            if any(kw in line for kw in ("下载", "整理", "论坛", "免责", "版权", "转载", "首发")):
                break
            desc_lines.append(line)
            if sum(len(x) for x in desc_lines) > 500:
                break
        desc = "".join(desc_lines).strip()
        if desc:
            result["description"] = desc[:2000]
        break

    return result


def _looks_like_metadata(preamble: str) -> bool:
    """判断开头段落是否为书籍元信息（而非真正的序章正文）。

    元信息特征：篇幅短 + 含书名/作者/下载等关键词，没有正常的叙事段落。
    """
    if not preamble:
        return False
    # 含"序章/楔子"等明确章节词 → 是真序章，不是元信息
    if any(kw in preamble[:50] for kw in ("序章", "楔子", "引子", "前言")):
        return False
    # 短文本 + 含元信息关键词
    if len(preamble) < 600:
        hits = sum(1 for kw in _META_KEYWORDS if kw in preamble)
        if hits >= 2 or _BOOK_TITLE_RE.search(preamble):
            return True
    return False


def _is_chapter_title(line: str) -> bool:
    """判断一行文本是否为真正的章节标题，过滤正文误判。

    过滤规则：
    - 特殊短标题（序章/楔子等）直接放行
    - 太短的行（<4字符）不作为章节
    - 小节标记（如"【第一卷】"、"【是盒】"）不作为章节
    - 以引号或省略号开头的不作为章节（可能是截断的对话）
    """
    if line in _SHORT_SPECIAL_TITLES:
        return True
    if len(line) < _MIN_CHAPTER_TITLE_LEN:
        return False
    if _SECTION_MARKERS.match(line):
        return False
    # 对话开头
    if line[0] in {'"', '"', ''', ''', '…', '—', '...'}:
        return False
    return True


_CN_NUM = {"零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
           "百": 100, "千": 1000, "万": 10000}


def _cn_to_int(s: str) -> int | None:
    """中文数字转阿拉伯数字（支持到万级，如'一千四百零二'→1402）。"""
    if not s:
        return None
    if s.isdigit():
        return int(s)

    total = 0       # 已累计（万以下部分）
    current = 0     # 当前数字
    for ch in s:
        if ch not in _CN_NUM:
            return None
        val = _CN_NUM[ch]
        if val == 0:
            continue  # "零"只起占位作用，跳过
        if val < 10:
            current = val
        else:
            # 十/百/千：与当前数字相乘后累加
            total += (current if current else 1) * val
            current = 0
    return total + current


def _parse_chapter_number(title: str) -> int | None:
    """从章节标题解析出章节序号。

    "第一章 都是盒饭" → 1
    "第1402章 殷延鹏" → 1402
    "序章"/"楔子"/"引子"/"前言" → 0
    解析失败返回 None。
    """
    t = title.strip()
    if any(t.startswith(kw) for kw in ("序章", "楔子", "引子", "前言")):
        return 0
    m = _re.match(r"^第([零一二三四五六七八九十百千万\d]+)[章节回]", t)
    if m:
        return _cn_to_int(m.group(1))
    m = _re.match(r"^(?:Chapter|CHAPTER)\s+(\d+)", t)
    if m:
        return int(m.group(1))
    return None


def _resegment_long_paragraph(para: str) -> list[str]:
    """把一个段落按句子拆分成多个自然段。

    规则：
    - 以句末标点（。！？…）为分段边界，一句一段
    - 引号内的句号不分段（保持一句完整对话不被拆碎）
    - 逗号、顿号不分段
    - 对话（"……"）+ 紧跟的说话动作（他说道）算作一段

    例：
        输入："他皱眉。"你说什么？"那人问道。他点点头。"
        输出：["他皱眉。", ""你说什么？"那人问道。", "他点点头。"]
    """
    if not para:
        return []

    segments: list[str] = []
    buf: list[str] = []
    in_quote = False  # 是否在引号内
    quote_chars_open = {"“", "「", "『", "‘"}
    quote_chars_close = {"”", "」", "』", "’"}
    sentence_ends = {"。", "！", "？", "…"}

    chars = list(para)
    i = 0
    n = len(chars)
    while i < n:
        ch = chars[i]
        buf.append(ch)

        if ch in quote_chars_open:
            in_quote = True
        elif ch in quote_chars_close:
            in_quote = False
            # 引号闭合后，如果后面紧跟句末标点，连同标点一起作为一句
            # 如果后面紧跟另一个开引号 → 当前句结束
            nxt = chars[i + 1] if i + 1 < n else ""
            if nxt in quote_chars_open:
                segments.append("".join(buf).strip())
                buf = []
        elif ch in sentence_ends and not in_quote:
            # 句末标点（不在引号内）→ 结束当前句
            # 但要处理 "……" 这种连续省略号，合并为一个边界
            while i + 1 < n and chars[i + 1] in sentence_ends:
                i += 1
                buf.append(chars[i])
            segments.append("".join(buf).strip())
            buf = []

        i += 1

    if buf:
        segments.append("".join(buf).strip())

    segments = [s for s in segments if s]

    # 合并：纯粹的"说话动作"碎片（如"他说道。"）若太短，并入前一句对话
    merged: list[str] = []
    for seg in segments:
        # 如果当前段不以引号开头、很短、且上一段以引号结尾 → 是说话动作，合并
        if (
            merged
            and len(seg) < 20
            and not seg[0] in quote_chars_open
            and merged[-1] and merged[-1][-1] in quote_chars_close
        ):
            merged[-1] += seg
        else:
            merged.append(seg)

    return merged if merged else [para]


def _normalize_novel_text(text: str) -> str:
    """规范化网文 txt 为正常段落排版。

    处理两种格式：
    - A. 一行一句：连续非空行合并为段落
    - B. 整章挤成一坨：长段落按对话/语义边界重新分段

    规则：
    - 连续非空行合并为一个段落
    - 连续多个空行压缩为单个空行（段落分隔）
    - 去除每行首尾多余空白
    - 超长段落智能拆分（对话/句末边界）
    - 清理连续3个以上的标点（如"。。。"→"……"）
    """
    paragraphs: list[str] = []
    current: list[str] = []
    blank_count = 0

    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            blank_count += 1
            if blank_count == 1 and current:
                paragraphs.append("".join(current))
                current.clear()
            continue
        else:
            blank_count = 0
            current.append(stripped)

    if current:
        paragraphs.append("".join(current))

    # 对每个段落做"超长拆分"，处理格式B
    resegmented: list[str] = []
    for para in paragraphs:
        resegmented.extend(_resegment_long_paragraph(para))

    # 连接段落
    result = "\n\n".join(resegmented)

    # 清理多余标点
    result = result.replace("。。。", "……").replace("，，，", "，")
    result = result.replace("、、、", "、").replace("！！！", "！")
    result = result.replace("？？？", "？")

    return result


def _text_to_html(text: str) -> str:
    """把规范化后的纯文本（段落以 \\n\\n 分隔）转成 TipTap 可识别的 HTML。

    每个段落包成 <p>，前端编辑器才能正确分段渲染。
    """
    import html as _html

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        return "<p></p>"
    return "".join(f"<p>{_html.escape(p)}</p>" for p in paragraphs)


def _split_novel_chapters(text: str) -> list[dict]:
    """把一整本小说文本按章节标题拆分。

    返回 [{"title": "...", "content": "..."}]
    """
    lines = text.split("\n")
    splits: list[tuple[int, str]] = []  # (line_index, chapter_title)
    metadata: dict = {}

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        # 过滤明显不是章节标题的行
        if not _is_chapter_title(stripped):
            continue
        for pattern in _CHAPTER_PATTERNS:
            if _re.match(pattern, stripped):
                splits.append((i, stripped))
                break

    if len(splits) < 2:
        # 拆不出章节 → 整本作为1章，每约8000字切一段
        chunks: list[dict] = []
        chunk_size = 8000
        for start in range(0, len(text), chunk_size):
            chunk_text = text[start:start + chunk_size].strip()
            if chunk_text:
                idx = start // chunk_size + 1
                normalized = _normalize_novel_text(chunk_text)
                chunks.append({"title": f"第{idx}段", "content": normalized})
        return chunks, metadata

    chapters: list[dict] = []
    for idx, (line_idx, title) in enumerate(splits):
        next_idx = splits[idx + 1][0] if idx + 1 < len(splits) else len(lines)
        content = "\n".join(lines[line_idx + 1:next_idx]).strip()
        if content:
            chapters.append({"title": title[:80], "content": content})

    # 规范化每章内容：合并"一行一句"为正常段落
    normalized: list[dict] = []
    for ch in chapters:
        content = _normalize_novel_text(ch["content"])
        if content:
            normalized.append({"title": ch["title"], "content": content})

    # 章节前的文字：区分"书籍元信息"和"真序章"
    if splits and splits[0][0] > 0:
        preamble = "\n".join(lines[:splits[0][0]]).strip()
        if preamble:
            if _looks_like_metadata(preamble):
                # 书名/作者/简介等元信息 → 不作为序章，丢弃正文，只提取字段
                metadata = _extract_book_metadata(preamble)
            else:
                # 真正的序章正文 → 作为序章保留
                normalized_preamble = _normalize_novel_text(preamble)
                if normalized_preamble:
                    normalized.insert(0, {"title": "序章", "content": normalized_preamble})

    return (normalized if normalized else chapters), metadata


def _extract_chapters_and_meta(text: str) -> tuple[list[dict], dict]:
    """对外接口：拆章 + 提取元信息。"""
    return _split_novel_chapters(text)


@router.post("/import-novel")
async def import_novel_text(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """接收纯文本小说，自动拆章创建 Story + Chapters，后台触发图谱构建。"""
    body = await request.json()
    text = (body.get("text") or "").strip()
    title = (body.get("title") or "导入的小说").strip()[:120]
    genre = (body.get("genre") or "").strip()[:40]
    era = (body.get("era") or "").strip()[:40]
    description = (body.get("description") or "").strip()[:2000]

    build_graph = body.get("build_graph", False)

    if not text:
        from app.exceptions import BadRequest
        raise BadRequest("小说内容不能为空")
    if len(text) > settings.max_imported_novel_chars:
        from app.exceptions import PayloadTooLarge
        raise PayloadTooLarge(f"小说内容超过 {settings.max_imported_novel_chars} 字限制")

    return await _do_import_novel(db, user, text, title, genre, era, description, build_graph=build_graph)


@router.post("/import-novel-file")
async def import_novel_file(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """上传 txt 文件导入小说，后端自动检测编码（GBK/UTF-8）。"""
    from fastapi import UploadFile, File, Form

    form = await request.form()
    file = form.get("file")
    title = (form.get("title") or "导入的小说").strip()[:120] if form.get("title") else "导入的小说"
    genre = (form.get("genre") or "").strip()[:40] if form.get("genre") else ""
    era = (form.get("era") or "").strip()[:40] if form.get("era") else ""
    description = (form.get("description") or "").strip()[:2000] if form.get("description") else ""
    build_graph = form.get("build_graph", "false").lower() == "true"

    if not file:
        from app.exceptions import BadRequest
        raise BadRequest("请上传文件")

    raw_bytes = await file.read()
    if len(raw_bytes) > 50 * 1024 * 1024:
        from app.exceptions import PayloadTooLarge
        raise PayloadTooLarge("文件不能超过 50MB")

    # 自动检测编码：优先 UTF-8，乱码则尝试 GBK/GB2312/GB18030
    text = _decode_text(raw_bytes)
    if not text.strip():
        from app.exceptions import BadRequest
        raise BadRequest("文件内容为空或无法解码")

    if not form.get("title") and hasattr(file, 'filename') and file.filename:
        import os
        title = os.path.splitext(file.filename)[0][:120]

    return await _do_import_novel(db, user, text, title, genre, era, description, build_graph=build_graph)


def _decode_text(raw: bytes) -> str:
    """自动检测编码并解码文本。"""
    # 1. 尝试 UTF-8
    try:
        text = raw.decode('utf-8')
        # 检查是否有大量替换字符
        if text.count('\ufffd') / max(len(text), 1) < 0.01:
            return text
    except UnicodeDecodeError:
        logger.debug("文本编码检测失败，使用原始内容")
        pass

    # 2. 尝试 GB18030（兼容 GBK/GB2312）
    for encoding in ['gb18030', 'gbk', 'gb2312', 'big5']:
        try:
            text = raw.decode(encoding)
            if text.count('\ufffd') / max(len(text), 1) < 0.01:
                return text
        except (UnicodeDecodeError, LookupError):
            continue

    # 3. 最后兜底：用 chardet 检测
    try:
        import chardet
        result = chardet.detect(raw)
        if result and result.get('encoding'):
            return raw.decode(result['encoding'], errors='replace')
    except ImportError:
        logger.debug("chardet未安装，跳过编码检测")
        pass

    # 4. 最终兜底
    return raw.decode('utf-8', errors='replace')


async def _do_import_novel(
    db, user, text: str, title: str, genre: str, era: str, description: str,
    *, build_graph: bool = False,
):
    """小说导入核心逻辑（文本已解码）。"""

    # 拆章 + 提取元信息
    chapters_raw, metadata = _split_novel_chapters(text)
    if not chapters_raw:
        from app.exceptions import BadRequest
        raise BadRequest("无法识别章节，请检查文本格式")

    # 元信息自动填充：用户未填的字段，用从正文提取的值兜底
    extracted_title = metadata.get("title", "")
    extracted_desc = metadata.get("description", "")
    extracted_author = metadata.get("author", "")

    # 标题：用户填了优先用，否则用提取的书名
    if (not title or title == "导入的小说") and extracted_title:
        title = extracted_title[:120]
    # 简介：用户没填则用提取的，并把作者拼进去
    if not description:
        desc_parts = []
        if extracted_author:
            desc_parts.append(f"作者：{extracted_author}")
        if extracted_desc:
            desc_parts.append(extracted_desc)
        description = "\n".join(desc_parts)[:2000]

    # 创建 Story
    story = Story(
        user_id=user.id,
        title=title,
        description=description,
        length_type="long",
        genre=genre,
        era=era,
    )
    db.add(story)
    db.flush()

    # 创建默认卷
    volume = Volume(
        user_id=user.id,
        story_id=story.id,
        volume_number=1,
        title="第一卷",
    )
    db.add(volume)
    db.flush()

    # 创建 Chapters：优先用标题里解析出的章节号，序章=0
    # 解析失败的章节用顺序号兜底，保证不重复
    used_numbers: set[int] = set()
    next_seq = 1
    for ch in chapters_raw:
        parsed = _parse_chapter_number(ch["title"])
        if parsed is not None and parsed not in used_numbers:
            num = parsed
        else:
            # 兜底：找一个未被占用的顺序号
            while next_seq in used_numbers:
                next_seq += 1
            num = next_seq
        used_numbers.add(num)
        chapter = Chapter(
            user_id=user.id,
            story_id=story.id,
            volume_id=volume.id,
            chapter_number=num,
            title=ch["title"],
            novel_content=_text_to_html(ch["content"]),
            content_source="import",
        )
        db.add(chapter)

    db.commit()
    db.refresh(story)

    # 后台触发图谱构建（可选，会消耗 LLM token）
    if not build_graph:
        return {
            **story_service.serialize_story(story),
            "chapter_count": len(chapters_raw),
            "graph_building": False,
        }

    bg_genre = genre
    bg_era = era
    bg_description = description
    bg_story_id = story.id

    async def _build_graph_background():
        try:
            from app.services.novel_graph_service import ingest_chapters
            from app.utils.chapter_truncate import smart_truncate_graph
            from app.core.logging import get_logger

            # 规范化每章内容
            chapters_raw_norm = [
                {"index": i, "title": c["title"], "content": _normalize_novel_text(c["content"])}
                for i, c in enumerate(chapters_raw)
            ]
            graph_chapters = smart_truncate_graph(chapters_raw_norm)
            get_logger("import-novel").info(
                "图谱后台构建 story_id=%s total=%d→%d",
                bg_story_id, len(chapters_raw), len(graph_chapters),
            )
            await ingest_chapters(
                bg_story_id, graph_chapters,
                genre=bg_genre, era=bg_era, description=bg_description,
            )
            get_logger("import-novel").info("图谱后台构建完成 story_id=%s", bg_story_id)
        except Exception:
            from app.core.logging import get_logger
            get_logger("import-novel").warning("图谱后台构建失败 story_id=%s", bg_story_id, exc_info=True)

    _asyncio.create_task(_build_graph_background())

    return {
        **story_service.serialize_story(story),
        "chapter_count": len(chapters_raw),
        "graph_building": True,
    }


@router.post("/{story_id}/reformat")
def reformat_story_chapters(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """对已导入的小说重新排版：把"一坨"内容按对话/句末边界重新分段。

    用于修复旧导入数据（无分段的整章内容）。不消耗 LLM token，纯规则处理。
    """
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )

    reformatted = 0
    for ch in chapters:
        raw = ch.novel_content or ""
        if not raw.strip():
            continue
        # 去掉已有 HTML 标签，回到纯文本
        plain = _re.sub(r"<[^>]+>", "\n", raw)
        plain = _re.sub(r"&[a-z]+;", lambda m: {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"'}.get(m.group(0), ""), plain)
        normalized = _normalize_novel_text(plain)
        new_html = _text_to_html(normalized)
        if new_html != raw:
            ch.novel_content = new_html
            reformatted += 1

    db.commit()
    return {"ok": True, "total": len(chapters), "reformatted": reformatted}

