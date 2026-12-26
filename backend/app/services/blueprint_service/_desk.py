"""创作大纲工作台：只读快照与带版本的计划更新。"""
from copy import deepcopy

from sqlalchemy.orm import Session

from app.exceptions import BadRequest, Conflict
from app.services import story_service
from app.services.creation_contract import attach_creation_contract, volumes_from_blueprint
from app.services.creation_profiles import PROFILES
from app.services.outline_service import parse_outline
from shared.models.chapter import Chapter
from shared.models.story import Story

from app.services.chapter_status import chapter_statuses, content_status, first_unfinished
from ._materials import _plain_text
from ._schema import _contract_chapters
from ._store import get_story_blueprint
from ._sync import outline_nodes_from_acts


def _words(chapter: Chapter) -> int:
    return chapter.word_count or len(_plain_text(chapter.novel_content or "").strip())


def project_progress(db: Session, story: Story, blueprint: dict) -> list[dict]:
    chapters = (db.query(Chapter).filter_by(story_id=story.id).populate_existing()
                .order_by(Chapter.chapter_number).all())
    statuses = chapter_statuses(db, chapters)
    states = [
        {"number": c.chapter_number, "title": c.title or "", "words": _words(c), "version": c.content_version,
         "state": statuses[c.chapter_number]}
        for c in chapters
    ]
    written = [s["number"] for s in states if s["state"] == "written"]
    blueprint.setdefault("progress", {}).update(
        written_chapters=len(written), latest_chapter=max(written, default=0), next_chapter=first_unfinished(statuses),
    )
    progress = blueprint["progress"]
    if "recent_chapters" in progress:
        progress["recent_chapters"] = [r for r in progress["recent_chapters"] or []
                                       if statuses.get(r.get("chapter")) == "written"]
    pending = progress["next_chapter"]
    if statuses.get(pending) == "draft":
        progress["next_entry"] = f"第{pending}章草稿待确认"
    elif pending <= progress["latest_chapter"]:
        progress["next_entry"] = f"第{pending}章待补"
    return states


def desk_snapshot(db: Session, story: Story, blueprint: dict) -> dict:
    states = project_progress(db, story, blueprint)
    return {
        "blueprint": blueprint, "bible": story_service.get_story_bible(db, story.id) or {},
        "chapter_states": states, "total_words": sum(s["words"] for s in states),
        "length_type": story.length_type or "long",
    }


def _chapters(bp: dict) -> dict[int, dict]:
    return {int(c["number"]): c for act in bp.get("acts") or []
            for c in _contract_chapters(act, bp.get("length_type", "long")) if c.get("number")}


def _update_nodes(story: Story, before: dict, after: dict) -> None:
    """只更新可按稳定 ID 对上的章节点，保留作者手工添加的层级和备注。"""
    old = {x["id"]: x for x in outline_nodes_from_acts(before)}
    new = {x["id"]: x for x in outline_nodes_from_acts(after)}
    nodes = deepcopy(parse_outline(story.plots))
    if not nodes:
        return
    by_id = {n.get("id"): n for n in nodes}
    for key, n in old.items():
        if key not in by_id or not n.get("parentId") or n == new.get(key):
            continue
        node = by_id[key]
        if key in new:
            if node.get("text") != n["text"] and node.get("text") != new[key]["text"]:
                # 旧书的 plots 可能只保存章名，不能覆盖用户在树上写的其他内容。
                if node.get("text") != n["text"].partition("：")[0]:
                    continue
            node["text"] = new[key]["text"]
        elif node.get("text") == n["text"] and not any(x.get("parentId") == key for x in nodes):
            nodes.remove(node)
    for key, n in new.items():
        if key in old or key in by_id or n.get("parentId") not in by_id:
            continue
        nodes.append({**n, "order": max((x.get("order") or 0 for x in nodes), default=0) + 1})
    story.plots = nodes


def prepare_desk_save(db: Session, story: Story, updated: dict, version: int | None) -> None:
    """和调用方的蓝图 CAS 保存共用事务，任何冲突均不修改正文或提交局部结果。"""
    db.refresh(story, with_for_update=True)
    previous = get_story_blueprint(db, story.id)
    if version is None or not previous or previous.get("version") != version:
        raise Conflict("大纲已更新，请重新打开核对后再保存")
    old, new = _chapters(previous), _chapters(updated)
    changed = {i for i in old.keys() | new.keys() if old.get(i) != new.get(i)}
    if changed:
        rows = db.query(Chapter).filter(Chapter.story_id == story.id).populate_existing().with_for_update()
        if any(content_status(row.novel_content) != "empty" for row in rows.filter(Chapter.chapter_number.in_(changed))):
            raise Conflict("已有新正文，请重新打开大纲。已写章节不能被试改覆盖")
        target = int((previous.get("spec") or {}).get("total_chapters") or 0)
        if target and any(n > target for n in new.keys() - old.keys()):
            raise BadRequest("新章纲超过全书目标章数")
        _update_nodes(story, previous, updated)
    fields = ("full_story", "foreshadowing", "rules")
    if not changed and all(previous.get(k) == updated.get(k) for k in fields):
        return
    bible = story_service.get_story_bible(db, story.id) or {}
    for key, dest in zip(fields, ("full_story", "foreshadowing_plan", "world_rules"), strict=True):
        if previous.get(key) != updated.get(key):
            bible[dest] = updated.get(key)
    profile = PROFILES.get(story.length_type or "long") or PROFILES["long"]
    bible = attach_creation_contract(bible, volumes_from_blueprint(updated), profile=profile)
    updated["story_ref"] = bible["creation_contract"]["contract_id"]
    story_service.save_story_bible(db, story.id, bible)
