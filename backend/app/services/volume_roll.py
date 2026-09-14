"""卷末自动续卷：写完某卷最后一章 → 后台补生成下一卷情绪节拍表。

设计（2026-09-07 补全闭环）：
- 建书时只生成第一卷节拍表（省成本、写实后再续）；
- 这里补上缺失的"卷末自动接续"：正文保存成功后检测，若当前章是
  某卷最后一章且下一卷节拍表未生成，则后台异步生成第 N+1 卷并追加
  到 craft_docs(beats)，不阻塞写作响应。
- 卷边界数据源：Story.plots 大纲树（卷节点文本"第N卷 …（第a-b章）"，
  括号范围缺失时取该卷节点下最大章号），与大纲页看到的边界一致。
"""
from __future__ import annotations

import asyncio
import re

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.craft_doc import CraftDoc
from shared.models.story import Story

logger = get_logger("services.volume_roll")

_VOL_RE = re.compile(r"第\s*([一二三四五六七八九十百]+|\d+)\s*卷")
_CHAPTER_RE = re.compile(r"第\s*([一二三四五六七八九十百]+|\d+)\s*章")
_SCOPE_RE = re.compile(r"第\s*(\d+)\s*[-—至]\s*(\d+)\s*章")

_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _num(s: str) -> int:
    """中文数字/阿拉伯数字 → int（支持 十/十一/二十一 等）。"""
    if s.isdigit():
        return int(s)
    if s == "十":
        return 10
    if "十" in s:
        left, _, right = s.partition("十")
        return (_CN_NUM.get(left, 1) * 10) + _CN_NUM.get(right, 0)
    return _CN_NUM.get(s, 0)

_VOLUME_BEATS_SYSTEM_TMPL = """你是资深网文策划。基于故事圣经与大纲，为这部作品撰写「{vol_label}情绪节拍表」。

背景：已完成前 {prev_count} 卷的节拍表，本卷是 {vol_label}{vol_scope}。
前卷结尾的「下一卷入口」与此前已写进展如下（接续时严格衔接，不回摆、不重复）：

此前节拍表尾部：
{prev_beats_tail}

进度账本尾部（近期实际写作状态）：
{progress_tail}

必须承接的伏笔与谜团（来源：作品蓝图/前卷已埋；标注本卷推进/回收的必须落实）：
{foreshadowing}

要求（novel-writer 规范）：
1. 卷级节拍：卷目标、主要对手（层级较前卷升级或换更强对手）、冲突类型、
   主角代价、卷末高潮、下一卷入口。
2. 每 5 章一段节拍表（列：章节段/起始强度/结束强度/主情绪/价值转折/代价与信息变化；
   强度 1-10；锯齿上行，首段不低于 7，与前卷结尾强度衔接）。
3. 「必须保留的感官锚点」：优先沿用前卷 3-5 条固定感官意象，可增补但不得冲突。
4. 按本卷大纲逐章写「## 第N章《章名》」：核心事件（一句话）+ 章末钩子
   （悬念揭示/危机逼近/选择两难/身份反转/目标升级/情绪决裂 轮换，不与前卷连续同款）。
5. 伏笔纪律：foreshadowing 中标注"本卷应推进/回收"的须在对应章体现；
   未轮到回收的不得提前解密；钩子可承担未回收谜团的悬念推进。

本卷大纲章节：
{outline_section}

输出 Markdown，格式严格参照第一卷（卷级节拍 → 节拍表 → 感官锚点 → 逐章钩子），
不要解释、不要开场白。"""


def _parse_plots(plots: list[dict] | None) -> list[tuple[str, str, list[int]]]:
    """大纲树 → [(卷id, 卷文本, 章号列表)]，按 order 排序。"""
    nodes = plots or []
    vols = []
    for n in nodes:
        if not n.get("parentId"):
            vols.append((str(n.get("id") or ""), str(n.get("text") or "")))
    result = []
    for vol_id, vol_text in vols:
        ch_nums = []
        for n in nodes:
            if n.get("parentId") == vol_id:
                m = _CHAPTER_RE.search(str(n.get("text") or ""))
                if m:
                    ch_nums.append(_num(m.group(1)))
        result.append((vol_id, vol_text, sorted(ch_nums)))
    return result


def _scope_end(vol_text: str, ch_nums: list[int]) -> int | None:
    """卷末章号：优先括号范围（第a-b章），否则取章列表最大章号。"""
    m = _SCOPE_RE.search(vol_text)
    if m:
        return int(m.group(2))
    return ch_nums[-1] if ch_nums else None


def detect_volume_end(plots: list[dict] | None, chapter_number: int) -> tuple[str, str, int] | None:
    """当前章是否为某卷末章。命中返回 (卷id, 卷文本, 卷序号)；否则 None。"""
    for vol_id, vol_text, ch_nums in _parse_plots(plots):
        end = _scope_end(vol_text, ch_nums)
        if end is None:
            continue
        if chapter_number == end:
            m = _VOL_RE.search(vol_text)
            vol_no = _num(m.group(1)) if m else 0
            return vol_id, vol_text, vol_no
    return None


async def generate_volume_beats(
    cfg,
    *,
    title: str,
    bible_text: str,
    vol_label: str,
    vol_scope: str,
    prev_count: int,
    outline_section: str,
    prev_beats_tail: str,
    progress_tail: str,
    foreshadowing: str,
) -> str:
    """生成第 N 卷节拍表 Markdown；失败返回空串，不阻断写作。"""
    from app.services.text_model import LONG_FORM_MAX_TOKENS, complete_chat

    system = _VOLUME_BEATS_SYSTEM_TMPL.format(
        vol_label=vol_label,
        vol_scope=vol_scope,
        prev_count=prev_count,
        prev_beats_tail=(prev_beats_tail or "")[:2500],
        progress_tail=(progress_tail or "")[:1500],
        outline_section=(outline_section or "")[:6000],
        foreshadowing=(foreshadowing or "").strip() or "（无）",
    )
    user = f"书名：《{title}》\n\n故事圣经：\n{bible_text[:3000]}\n\n请生成{vol_label}情绪节拍表。"
    try:
        raw = await complete_chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            cfg,
            timeout=600,
            max_tokens=LONG_FORM_MAX_TOKENS,
        )
        return (raw or "").strip()
    except Exception as exc:  # 生成失败不阻断写作
        logger.warning("生成%s节拍表失败: %s", vol_label, exc)
        return ""


def _append_beats(db: Session, story_id: int, user_id: int, markdown: str) -> None:
    row = (
        db.query(CraftDoc)
        .filter(CraftDoc.story_id == story_id, CraftDoc.kind == "beats")
        .first()
    )
    if row:
        row.content = ((row.content or "").rstrip() + "\n\n" + markdown).strip()
    else:
        db.add(CraftDoc(
            user_id=user_id or 1,
            story_id=story_id,
            kind="beats",
            title="情绪节拍表",
            content=markdown,
        ))
    db.commit()


def _next_volume_section(plots: list[dict] | None, vol_id: str) -> str:
    """下一卷大纲文本：卷节点文本 + 其子章节点文本（供生成参考）。"""
    nodes = plots or []
    vol_text = ""
    for n in nodes:
        if n.get("id") == vol_id:
            vol_text = str(n.get("text") or "")
    lines = [vol_text]
    for n in nodes:
        if n.get("parentId") == vol_id:
            lines.append(f"- {n.get('text')}")
    return "\n".join(lines)


def _bible_text(db: Session, story_id: int) -> str:
    from app.services.blueprint_service import get_story_blueprint

    try:
        bp = get_story_blueprint(db, story_id) or {}
    except Exception:
        bp = {}
    out = []
    if bp.get("premise"):
        out.append(f"开篇：{bp['premise']}")
    if bp.get("spec"):
        out.append(f"规格：{bp['spec']}")
    return "\n".join(out)


def foreshadowing_context(db: Session, story_id: int, start: int, end: int) -> str:
    """本卷续写必须承接的伏笔/谜团上下文（写章锚点同源）。

    - 本卷范围内要埋/要收：setup 或 payoff 落在 [start, end]
    - 未回收（live）但回收章在本卷之后的：本卷须推进，注明目标回收章
    - 未解之谜 mysteries：全文列出（续卷不得遗忘）
    """
    from app.services.blueprint_service import get_story_blueprint

    try:
        bp = get_story_blueprint(db, story_id) or {}
    except Exception:
        bp = {}
    lines: list[str] = []
    for f in bp.get("foreshadowing") or []:
        seed = str(f.get("seed") or "").strip()
        if not seed:
            continue
        setup = f.get("setup_chapter")
        payoff = f.get("payoff_chapter")
        try:
            setup_n = int(setup) if setup is not None else None
            payoff_n = int(payoff) if payoff is not None else None
        except (TypeError, ValueError):
            setup_n = payoff_n = None

        in_volume = (
            (setup_n is not None and start <= setup_n <= end)
            or (payoff_n is not None and start <= payoff_n <= end)
        )
        live_ahead = (
            f.get("status") == "live"
            and (payoff_n is None or payoff_n > end)
        )
        if not (in_volume or live_ahead):
            continue
        detail = f"- {seed[:60]}"
        if setup_n:
            detail += f"（第{setup_n}章埋下）"
        if payoff_n:
            detail += f" → 计划第{payoff_n}章回收"
        if in_volume:
            detail += "【本卷需埋设/回收】"
        else:
            detail += "【未回收，本卷应推进，不得提前解密】"
        lines.append(detail)

    for m in bp.get("mysteries") or []:
        ms = str(m).strip()
        if ms:
            lines.append(f"- 未解谜团：{ms[:80]}")
    return "\n".join(lines)


# ─── 章级大纲补全（卷末时先把下一卷逐章规划写实，节拍表才准） ───

_OUTLINE_SYSTEM = """你是网文大纲策划。为作品补全「{vol_label}」的逐章大纲（第{start}-{end}章，共{count}章）。
卷信息：{vol_text}

已有关键章（必须原样保留其章名与概要，可润色衔接）：
{existing}

必须承接的伏笔与谜团（来源：作品蓝图/前卷已埋，本卷必须安排推进/回收或保持悬念）：
{foreshadowing}

要求：
- 输出严格 JSON（不要 markdown 代码块、不要解释）：
  {{"chapters": [{{"n": 章号, "name": "章名", "summary": "一章概要（1-2句，具体事件+钩子方向）"}}]}}
- 章号连续覆盖第{start}到第{end}章；{count} 章一个不能少。
- 商业网文：每章有可执行事件与章末钩子；卷内对手升级、首尾与卷级节拍呼应；
  与前卷（及已写正文）衔接，不回摆不重复。
- 伏笔纪律：foreshadowing 中已标注"本卷应推进/回收"的伏笔，必须在对应目标章体现；
  未轮到回收的伏笔不得提前解密或直接点名；未回收谜团保持悬念。"""

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.S)


async def generate_volume_outline(
    cfg,
    *,
    vol_label: str,
    vol_text: str,
    start: int,
    end: int,
    existing: str,
    foreshadowing: str,
) -> list[dict] | None:
    """生成该卷完整逐章大纲 [{n,name,summary}]。解析失败返回 None（跳过补全）。"""
    import json as _json

    from app.services.text_model import LONG_FORM_MAX_TOKENS, complete_chat

    system = _OUTLINE_SYSTEM.format(
        vol_label=vol_label,
        start=start,
        end=end,
        count=end - start + 1,
        vol_text=vol_text,
        existing=(existing or "").strip() or "（无）",
        foreshadowing=(foreshadowing or "").strip() or "（无）",
    )
    try:
        raw = await complete_chat(
            [{"role": "system", "content": system}, {"role": "user", "content": f"补全《{vol_label}》逐章大纲。"}],
            cfg,
            timeout=600,
            max_tokens=LONG_FORM_MAX_TOKENS,
        )
        m = _JSON_OBJ_RE.search(raw or "")
        if not m:
            logger.warning("%s章级大纲返回非JSON，跳过补全", vol_label)
            return None
        data = _json.loads(m.group(0))
        chs = data.get("chapters") or []
        if len(chs) < end - start + 1:
            logger.warning("%s章级大纲缺章(%d/%d)，跳过补全", vol_label, len(chs), end - start + 1)
            return None
        return chs
    except Exception as exc:  # 补全失败不阻断续卷
        logger.warning("生成%s章级大纲失败: %s", vol_label, exc)
        return None


def apply_volume_outline(plots: list[dict] | None, vol_no: int, vol_id: str, chs: list[dict]) -> list[dict]:
    """把生成的章级大纲写入大纲树：替换该卷 children（保持卷节点与其它卷）。"""
    nodes = [dict(n) for n in (plots or [])]
    # 移除旧 children
    nodes = [n for n in nodes if n.get("parentId") != vol_id]
    order = 0
    for c in chs:
        n = int(c.get("n") or 0)
        name = str(c.get("name") or "").strip() or f"第{n}章"
        summary = str(c.get("summary") or "").strip()
        text = f"第{n}章 {name}" + (f"：{summary}" if summary else "")
        nodes.append({
            "id": f"n_v{vol_no}_c{n}",
            "text": text,
            "order": order,
            "parentId": vol_id,
        })
        order += 1
    return nodes


async def schedule_next_volume_beats(
    db: Session,
    cfg,
    *,
    story: Story,
    chapter_number: int,
    user_id: int,
) -> bool:
    """写章保存后调用：卷末且下一卷未生成 → 后台异步生成追加。返回是否已排程。"""
    plots = story.plots or []
    hit = detect_volume_end(plots, chapter_number)
    if not hit:
        return False
    _, vol_text, vol_no = hit
    next_no = vol_no + 1
    vol_label = f"第{next_no}卷"

    # 已有下一卷节拍表则跳过（幂等：重复保存卷末章不重复生成）
    existing = (
        db.query(CraftDoc)
        .filter(CraftDoc.story_id == story.id, CraftDoc.kind == "beats")
        .first()
    )
    if existing and vol_label in (existing.content or ""):
        return False

    m = _SCOPE_RE.search(vol_text)
    scope_hint = f"（第{int(m.group(2)) + 1}章起）" if m else ""
    bible_text = _bible_text(db, story.id)
    m_scope = _SCOPE_RE.search(vol_text)
    fore_text = foreshadowing_context(db, story.id, 1, int(m_scope.group(2)) if m_scope else chapter_number) if m_scope else ""

    async def _runner() -> None:
        try:
            from app.core.database import SessionLocal

            # 1) 先补全下一卷章级大纲（大纲页同步可见，节拍表更准）
            if m_scope:
                start, end = int(m_scope.group(1)), int(m_scope.group(2))
                existing_children = [
                    n.get("text") for n in plots if n.get("parentId") == hit[0]
                ]
                chs = await generate_volume_outline(
                    cfg,
                    vol_label=vol_label,
                    vol_text=vol_text,
                    start=start,
                    end=end,
                    existing="\n".join(existing_children),
                    foreshadowing=fore_text,
                )
                if chs:
                    from app.services.outline_service import serialize_outline
                    from shared.models.story import Story as _Story

                    with SessionLocal() as s:
                        row = s.get(_Story, story.id)
                        if row:
                            row.plots = serialize_outline(apply_volume_outline(row.plots, next_no, hit[0], chs))
                            s.commit()
                        fresh_plots = row.plots if row else plots
                else:
                    fresh_plots = plots
            else:
                fresh_plots = plots

            # 2) 生成下一卷节拍表（用补全后的章级大纲）
            with SessionLocal() as s:
                beats_doc = (
                    s.query(CraftDoc)
                    .filter(CraftDoc.story_id == story.id, CraftDoc.kind == "beats")
                    .first()
                )
                progress_doc = (
                    s.query(CraftDoc)
                    .filter(CraftDoc.story_id == story.id, CraftDoc.kind == "progress")
                    .first()
                )
            md = await generate_volume_beats(
                cfg,
                title=story.title,
                bible_text=bible_text,
                vol_label=vol_label,
                vol_scope=scope_hint,
                prev_count=vol_no,
                outline_section=_next_volume_section(fresh_plots, hit[0]),
                prev_beats_tail=(beats_doc.content or "")[-1800:] if beats_doc else "",
                progress_tail=(progress_doc.content or "")[-1200:] if progress_doc else "",
                foreshadowing=fore_text,
            )
            if len(md) > 100:
                with SessionLocal() as s:
                    _append_beats(s, story.id, user_id, md)
                logger.info("已为《%s》生成%s节拍表", story.title, vol_label)
        except Exception as exc:
            logger.warning("续卷节拍表后台任务失败: %s", exc)

    asyncio.create_task(_runner())
    return True
