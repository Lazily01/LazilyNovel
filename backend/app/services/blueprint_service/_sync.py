"""从大纲树（story.plots）同步蓝图 acts —— 作者改了大纲之后调用。

## 为什么需要

写作时 AI 从**两个源**读「大纲」：

- `get_story_outline` 工具（写前先看大纲） → 读 `story.plots`
- 写作注入 `anchors._build_blueprint_anchor`（「本章要讲的故事」）→ 读 `blueprint.acts`

此前两者之间**没有任何同步**：作者在大纲编辑器改了章名/概要/顺序/分卷，
blueprint 里还是旧的 —— AI 可能同时收到两套说法（工具说「第 5 章叫《周伯的药方》」，
注入说「本章要讲 X」而 X 是旧规划）。这类矛盾不报错，只会让 AI 写歪。

## 谁是权威

**plots 是作者意图的权威**（章名 / 概要 / 顺序 / 分卷）—— 那是作者亲手改的；
blueprint 是它的**结构化投影 + 蓝图独有字段的容器**。

所以同步方向是 plots → blueprint，且**只重建骨架，不覆盖蓝图独有字段**：

- 章级 `story`（LLM 展开的「这一章要讲什么故事」，plots 里没有）
- 卷级 `goal` / `climax` / `next_entry`

## 对齐策略

改概要（章名不变）→ 保留 story；中间插章 → 后续章名不变，仍能对上。
所以：**章名优先，章号兜底**（兜底时会标记该旧章已被认领，避免插章后重复占用）。
章名也改了 → 匹配不到 → story 置空（章名与规划同时换掉，当作新章是合理的）。
"""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from ._schema import _contract_chapters


def _children_map(nodes: list[dict]) -> dict[str | None, list[dict]]:
    """按 parentId 分组并按 order 排序。

    自实现（不复用 `conversation_tools.textutils._sorted_children`）：blueprint_service
    是主应用侧的服务，不该反向依赖写作子系统。
    """
    out: dict[str | None, list[dict]] = {}
    for n in nodes:
        out.setdefault(n.get("parentId"), []).append(n)
    for lst in out.values():
        lst.sort(key=lambda n: n.get("order") or 0)
    return out


def _split_chapter_text(text: str) -> tuple[str, str]:
    """章节点文本形态是「章名：概要」（建书/导入时拼的）。按第一个全角冒号拆。

    兼容只有章名、没有概要的情况（summary 为空）。
    """
    name, _, summary = str(text or "").partition("：")
    return name.strip(), summary.strip()


def sync_acts_from_outline(bp: dict, nodes: list[dict]) -> tuple[dict, bool]:
    """按大纲树重建 `bp["acts"]`，返回 (新 blueprint, 是否发生变化)。

    **不落库** —— 调用方负责 save/commit（便于在事务内与其他写入合并）。
    """
    if not nodes:
        return bp, False

    length_type = bp.get("length_type") or "long"

    # 旧数据索引：章名 → 章、章号 → 章、卷名 → 卷（用于保留蓝图独有字段）
    old_by_name: dict[str, dict] = {}
    old_by_num: dict[int, dict] = {}
    old_by_id: dict[str, dict] = {}
    old_vol_by_name: dict[str, dict] = {}
    for act in bp.get("acts") or []:
        for c in _contract_chapters(act, length_type):
            nm = str(c.get("name") or "").strip()
            if nm and nm not in old_by_name:
                old_by_name[nm] = c
            num = c.get("number")
            if isinstance(num, int):
                old_by_num.setdefault(num, c)
            chapter_id = str(c.get("chapter_id") or "").strip()
            if chapter_id:
                old_by_id[chapter_id] = c
        for v in act.get("volumes") or []:
            vn = str(v.get("name") or "").strip()
            if vn and vn not in old_vol_by_name:
                old_vol_by_name[vn] = v

    children = _children_map(nodes)
    volumes = [n for n in nodes if not n.get("parentId")]
    if not volumes:
        return bp, False

    # 新大纲里出现过的章名（非顶层节点）。
    # 用途：区分「这个旧章是被移位了」还是「它真的被删/换名了」——
    # 一个旧章的章名若仍在新大纲里（只是位置变了），说明它是被新插入的章挤下去的老章，
    # **不该**在下面的「章号兜底」里被那一章认领，否则新插入的章会继承别人的 story
    #（实测：卷内插一章后，新章拿到了原第 3 章的「周伯的药方」规划，会误导 AI）。
    names_in_new: set[str] = set()
    for n in nodes:
        if n.get("parentId"):
            nm, _ = _split_chapter_text(n.get("text"))
            if nm:
                names_in_new.add(nm)

    used: set[int] = set()  # 已被认领的旧章（按 id 记），防重复占用
    num = 0
    acts: list[dict] = []
    for v in volumes:
        vol_name = str(v.get("text") or "").strip()[:60]
        prev_vol = old_vol_by_name.get(vol_name) or {}
        chs: list[dict] = []
        for cn in children.get(v.get("id"), []):
            num += 1
            name, summary = _split_chapter_text(cn.get("text"))
            node_id = str(cn.get("id") or "").strip()
            prev: dict | None = old_by_id.get(node_id) or old_by_name.get(name)
            if prev is None:
                cand = old_by_num.get(num)
                if (
                    cand is not None
                    and id(cand) not in used
                    # 新契约章已经有自己的 ch_ ID 时，不能仅凭章号继承旧章。
                    # 只有没有稳定 ID 的旧大纲节点才允许按章号兜底。
                    and (not node_id.startswith("ch_") or node_id in old_by_id)
                    # 它的章名若还出现在新大纲里 → 它是被挤下去的老章，不认领
                    and str(cand.get("name") or "") not in names_in_new
                ):
                    prev = cand
            if prev is not None:
                used.add(id(prev))
            chs.append({
                "chapter_id": (
                    str((prev or {}).get("chapter_id") or "")
                    or (node_id if node_id.startswith("ch_") else "")
                ),
                "number": num,
                "name": name[:80],
                "summary": summary[:200],
                "story": str((prev or {}).get("story") or ""),
                "beat_ids": list((prev or {}).get("beat_ids") or []),
            })
        rng = [chs[0]["number"], chs[-1]["number"]] if chs else [0, 0]
        vol = {
            "name": vol_name,
            "volume_id": str(prev_vol.get("volume_id") or v.get("id") or ""),
            "range": rng,
            # 卷级蓝图独有字段：保留
            "goal": str(prev_vol.get("goal") or ""),
            "climax": str(prev_vol.get("climax") or ""),
            "next_entry": str(prev_vol.get("next_entry") or ""),
            "chapters": chs,
        }
        if length_type == "long":
            # long 契约是「篇 → 卷 → 章」，卷级字段挂在卷这一层
            acts.append({
                "name": vol_name,
                "volume_id": str(prev_vol.get("volume_id") or v.get("id") or ""),
                "range": rng,
                "volumes": [vol],
            })
        else:
            # short / script 是单层平铺（`_contract_chapters` 对非 long 直接取 act["chapters"]）
            acts.append(vol)

    def _skeleton(acts_: list[dict]) -> list[tuple]:
        """只比骨架（卷名 + 章号/章名/概要）——story 变化不算"大纲改了"，
        否则每次补生成 story 都会触发一次无意义的写回。"""
        return [
            (
                str(a.get("name") or ""),
                [
                    (c.get("number"), str(c.get("name") or ""), str(c.get("summary") or ""))
                    for c in _contract_chapters(a, length_type)
                ],
            )
            for a in acts_
        ]

    if _skeleton(bp.get("acts") or []) == _skeleton(acts):
        return bp, False

    out = dict(bp)
    out["acts"] = acts
    return out, True


def sync_blueprint_with_outline(db: Session, story_id: int) -> bool:
    """读 plots + 蓝图 → 骨架有变则写回。返回是否写了。

    幂等：无变化直接返回 False，不产生写入（也不递增 version）。
    写回走 `save_story_blueprint`（单行原地更新 + version 递增）—— version 递增是对的：
    锚点里那句「蓝图版本 vN（历史对话中的旧蓝图信息作废）」正是要让 AI 知道
    「大纲改了，以当前为准」。
    """
    from app.services.outline_service import parse_outline
    from shared.models.story import Story

    from ._store import get_story_blueprint, save_story_blueprint

    story = db.get(Story, story_id)
    if story is None:
        return False
    bp = get_story_blueprint(db, story_id)
    if not bp:
        return False

    new_bp, changed = sync_acts_from_outline(bp, parse_outline(story.plots))
    if not changed:
        return False

    save_story_blueprint(db, story_id, new_bp)
    # 大纲是作者编辑的权威来源；蓝图保存后把卷章名称/顺序同步回建书契约，
    # 但保留已有 chapter_id/volume_id，不能因为改名重新生成身份。
    from app.services.creation_contract import attach_creation_contract, volumes_from_blueprint
    from app.services.creation_profiles import PROFILES
    from app.services.story_service import get_story_bible, save_story_bible

    bible = get_story_bible(db, story_id)
    if isinstance(bible, dict):
        profile = PROFILES.get(story.length_type or "long") or PROFILES["long"]
        save_story_bible(
            db,
            story_id,
            attach_creation_contract(bible, volumes_from_blueprint(new_bp), profile=profile),
        )
    db.commit()
    return True


# ─── 反方向：蓝图 → 大纲树（plots） ───────────────────────────────────────


def outline_nodes_from_acts(bp: dict) -> list[dict]:
    """把蓝图 acts 转成大纲树 nodes 形态（与 `parse_outline` 的输出同构）。

    **唯一实现**：写作时的大纲工具（`conversation_tools.retrieval.get_story_outline`）
    与下面的 plots 反向补齐都用它 —— 这项目反复犯的病就是"同一件事两处各写一份"。

    层级压平成「卷 → 章」两层：blueprint 契约是「篇 → 卷 → 章」，但实际数据里
    篇与卷同名且 1:1（见 create_story_from_outline / blueprint_init 的写入），
    压平不丢信息，且与 plots 的形态一致。
    """
    length_type = bp.get("length_type") or "long"
    nodes: list[dict] = []
    order = 0
    for ai, act in enumerate(bp.get("acts") or []):
        vol_id = str(act.get("volume_id") or f"bp_a{ai}")
        nodes.append({
            "id": vol_id,
            "text": str(act.get("name") or "").strip()[:120],
            "order": order,
            "parentId": None,
        })
        order += 1
        for c in _contract_chapters(act, length_type):
            name = str(c.get("name") or "").strip()
            summary = str(c.get("summary") or "").strip()
            text = f"{name}：{summary}" if summary else name
            if not text:
                continue
            nodes.append({
                "id": str(c.get("chapter_id") or f"bp_a{ai}_c{c.get('number')}"),
                "text": text,
                "order": order,
                "parentId": vol_id,
            })
            order += 1
    return nodes


def sync_outline_from_blueprint(db: Session, story_id: int) -> bool:
    """plots 为空时，用蓝图 acts 补齐大纲树；返回是否写了。

    **只在 plots 为空（None / 空列表）时执行** —— plots 一旦有内容就是作者亲手编辑过的
    （他可能删章、加备注节点），盲目反向覆盖会抹掉这些改动。

    触发场景（实测）：《长生医武诀》写了 35 章、蓝图里有 100 章规划，而 `story.plots`
    是 **NULL** —— 作者打开大纲编辑器看到空白，AI 的「看大纲」工具也一直返回
    「这部作品还没有大纲」。蓝图是后台补全会扩写的，plots 却没人补。
    """
    from app.services.outline_service import parse_outline, serialize_outline
    from shared.models.story import Story

    from ._store import get_story_blueprint

    story = db.get(Story, story_id)
    if story is None or parse_outline(story.plots):
        return False

    bp = get_story_blueprint(db, story_id)
    if not bp or not bp.get("acts"):
        return False

    nodes = outline_nodes_from_acts(bp)
    if not nodes:
        return False

    story.plots = serialize_outline(nodes)
    db.commit()
    return True


# ─── 节拍：craft_docs(beats) 的 Markdown → 蓝图 beats 契约 ────────────────


_TABLE_ROW = re.compile(r"^\|(.+)\|\s*$")
# 章级小节形如 `## 第3章《章名》`，与卷标题 `## 第一卷` 要区分开
_CHAPTER_HEAD = re.compile(r"^##\s*第\s*\d+\s*章")
# 契约里的 start/end 是 1-10 的强度数字；单元格里可能写成「7」「7 分」「7/10」
_INT_IN_CELL = re.compile(r"\d+")


def _cell_int(cell: str) -> int:
    m = _INT_IN_CELL.search(cell or "")
    return int(m.group()) if m else 0


def beats_from_markdown(md: str) -> list[dict]:
    """把创作材料里「情绪节拍表」的 Markdown 解析成蓝图 beats 契约的结构。

    为什么需要：蓝图契约里有个 `beats` 字段（`_generate._BLUEPRINT_SYSTEM` 要求
    LLM 产出「卷名 + 段落 + 起止强度 + 主情绪 + 价值转折 + 代价」），但实际数据里
    **它一直是空列表** —— 真正的节拍表在 `craft_docs(kind="beats")`（Markdown，
    由材料生成/卷末滚动写入）。同名不同物的后果是可见的：蓝图弹窗的「节拍」tab
    永远显示空，`_chapter_story` 生成章故事时也拿不到卷级节拍上下文。

    这里做的是**投影**（不是再造一份数据）：`craft_docs(beats)` 是源，
    本函数只把它转成机器可读的结构。解析不出来就返回空 —— 消费侧照旧降级。

    输入形态（见 `craft_material_generator._BEATS_SYSTEM`）：
        ## 第一卷
        - 卷目标：…
        ### 节拍表
        | 章节段 | 起始强度 | 结束强度 | 主情绪 | 价值转折 | 代价与信息变化 |
        |---|---|---|---|---|---|
        | 1-5 | 7 | 9 | … | … | … |
    """
    if not md:
        return []

    out: list[dict] = []
    cur: dict | None = None
    in_table = False

    for raw in md.split("\n"):
        line = raw.strip()

        if line.startswith("## ") and not _CHAPTER_HEAD.match(line):
            cur = {"volume": line[3:].strip()[:60], "segments": []}
            out.append(cur)
            in_table = False
            continue

        if line.startswith("###"):
            # 只认「节拍表」那一节的表格；后面「感官锚点」等小节里也可能有表格
            in_table = "节拍表" in line
            continue

        m = _TABLE_ROW.match(line)
        if not (m and cur is not None and in_table):
            continue
        cells = [c.strip() for c in m.group(1).split("|")]
        if len(cells) < 6:
            continue
        head = cells[0]
        if "章节段" in head or set(head) <= {"-", ":", " "}:  # 表头行 / 分隔行
            continue
        cur["segments"].append({
            "range": head[:40],
            "start": _cell_int(cells[1]),
            "end": _cell_int(cells[2]),
            "emotion": cells[3][:120],
            "turn": cells[4][:200],
            "cost": cells[5][:200],
        })

    return [b for b in out if b["segments"]]


def beats_from_craft_doc(db: Session, story_id: int) -> list[dict]:
    """读 craft_docs(kind="beats") 并投影成蓝图 beats 契约结构（没有则空列表）。"""
    from app.models.craft_doc import CraftDoc

    row = (
        db.query(CraftDoc)
        .filter(CraftDoc.story_id == story_id, CraftDoc.kind == "beats")
        .order_by(CraftDoc.updated_at.desc())
        .first()
    )
    return beats_from_markdown((row.content if row else "") or "")
