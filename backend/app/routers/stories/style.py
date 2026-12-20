"""纯文风抽取 + 文风约束 CRUD（story 域：style）。

从 app/routers/stories.py（1068 行）按业务域拆分（拆上帝模块）。
对外 API 契约与路由声明顺序保持不变；router 实例在 _router.py。
"""

import json as _json

from fastapi import Depends
from pydantic import BaseModel as _BM
from sqlalchemy.orm import Session

from app.deps import get_db, get_owned_story, get_text_config
from shared.models.story import Story
from app.services.style_constraint_schema import dump_constraint, parse_constraint
from app.services.style_service import extract_style_constraint
from app.services.text_model import TextModelConfig

from app.routers.stories._router import logger, router  # noqa: F401  (router 供装饰器使用)



class StyleExtractIn(_BM):
    text: str


# 静态路径必须声明在 /{story_id} 参数路由之前（FastAPI 按声明顺序匹配，
# 否则 POST /api/stories/extract-style 会撞上 /{story_id} 返回 405）。
@router.post("/extract-style")
async def extract_style(
    body: StyleExtractIn,
    cfg: TextModelConfig = Depends(get_text_config),
):
    """纯文风提取，不写库（H13：拆书工具原来借 PUT style-constraint 做提取载体，
    会把提取结果持久化到被借作品的 style_constraint，污染该作品）。"""
    if not body.text.strip():
        return {"ok": False, "error": "请提供文本"}
    constraint = await extract_style_constraint(body.text, cfg)
    if not constraint:
        return {"ok": False, "error": "没有提取到有效文风配方，请换一段文本或稍后重试"}
    return {"ok": True, "constraint": constraint}


# ─── 文风约束 CRUD ─────────────────────────────────
# json / TextModelConfig / extract_style_constraint / get_text_config 已在文件顶部 import

class StyleProbeIn(_BM):
    style_pack_ids: list[str] = []
    words: int = 300

@router.post("/{story_id}/style-probe")
async def style_probe(
    body: StyleProbeIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """300 字试笔：用 1-3 个声线并行生成开头，不写库，供作者先选声线再写全章。"""
    from app.models.prompt_template import PromptTemplate
    from app.services import blueprint_service
    from app.services.chapter_contract import _chapter_node
    from app.services.style_fingerprint import baseline_text
    from app.services.style_probe import probe_style_openings

    # 作品已叠加「风格模板」时，真实写作会把它作为最后一段主指令；试笔必须一起带上，
    # 否则预览的声线和落库后的实际正文不一致。
    style_layer = ""
    if story.style_template_id:
        tpl = db.get(PromptTemplate, story.style_template_id)
        if tpl is not None:
            style_layer = (tpl.content or "").strip()
    # 章节种子按真实写作同源取蓝图 chapter.story（plots 首叶可能被作者在蓝图里改过）
    chapter_title = ""
    chapter_summary = ""
    try:
        bp = blueprint_service.get_story_blueprint(db, story.id) or {}
        node = _chapter_node(bp, 1)
        chapter_title = str(node.get("name") or "").strip()
        chapter_summary = str(node.get("story") or node.get("summary") or "").strip()
    except Exception:  # noqa: BLE001 蓝图缺失退回 plots 种子
        pass
    # 已有文风指纹基准时一并注入，试笔与正式写章用同一份基准（不建新基准、不写库）
    style_baseline = ""
    try:
        fp = parse_constraint(story.style_constraint).get("style_profile", {}).get("fingerprint")
        if isinstance(fp, dict) and fp:
            style_baseline = baseline_text(fp)
    except Exception:  # noqa: BLE001 基准坏了不影响试笔
        style_baseline = ""
    candidates = await probe_style_openings(
        story, cfg, style_pack_ids=body.style_pack_ids or None, words=body.words,
        style_layer=style_layer,
        chapter_title=chapter_title,
        chapter_summary=chapter_summary,
        style_baseline=style_baseline,
    )
    return {"ok": True, "candidates": candidates}


class StylePackSwitchIn(_BM):
    style_pack_id: str

@router.post("/{story_id}/style-pack")
def switch_style_pack_route(
    body: StylePackSwitchIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """采用指定声线（按当前文风包重建快照；旧贴样章原文归档备份，下一章生效）。"""
    from fastapi import HTTPException

    from app.services.writing_packs import switch_style_pack

    updated = switch_style_pack(story.style_constraint, body.style_pack_id.strip())
    if updated is None:
        raise HTTPException(status_code=404, detail="文风包不存在")
    story.style_constraint = updated
    db.commit()
    return {"ok": True, "constraint": _json.loads(updated)}

class StyleConstraintIn(_BM):
    text: str = ""  # 可选：传入文本则提取，否则直接存 constraint
    constraint: dict | None = None


@router.get("/{story_id}/style-constraint")
def get_style_constraint(story: Story = Depends(get_owned_story)):
    if not story.style_constraint:
        return {"constraint": None}
    parsed = parse_constraint(story.style_constraint)
    return {"constraint": parsed if parsed else None}


@router.put("/{story_id}/style-constraint")
async def set_style_constraint(
    body: StyleConstraintIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if body.constraint:
        constraint = body.constraint
    elif body.text:
        constraint = await extract_style_constraint(body.text, cfg)
        if not constraint:
            return {"ok": False, "error": "文风提取失败，未修改原文风"}
    else:
        return {"ok": False, "error": "请提供 text 或 constraint"}
    story.style_constraint = dump_constraint(constraint)
    db.commit()
    return {"ok": True, "constraint": constraint}


@router.delete("/{story_id}/style-constraint")
def delete_style_constraint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    story.style_constraint = None
    db.commit()
    return {"ok": True}


_TUNE_PRESETS: dict[str, str] = {
    "more_colloquial": "口语与人味加重：允许生活化吐槽、半句话、说错再补与贴合人物身份的语气词，减少书面腔",
    "faster_conflict": "推进更快：减少开场铺垫，前三段直接推进摩擦、利害交锋或异常线索，章末落在具体变化或抉择上",
    "more_subtext": "加强潜台词与留白：心事和试探通过动作、停顿、物件细节与未说出口的半句话传达，不直接替角色下结论",
    "trim_wordiness": "段落更利落：控制长段与重复心理复述，少用泛比喻，多用动作与现场对白推进",
}


class StyleTuneIn(_BM):
    preset_key: str
    note: str = ""


@router.post("/{story_id}/style-tune")
def tune_story_style(
    body: StyleTuneIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """第 1 章手感校准 / 一句话文风微调（持久化进 style_constraint，第 2 章起立即生效）。"""
    constraint: dict = {}
    if story.style_constraint:
        parsed = parse_constraint(story.style_constraint)
        if not parsed:
            # 坏 JSON/非 dict 不能静默当空对象覆盖（会连带抹掉整份文风快照）；合法空对象 "{}" 允许继续微调
            try:
                raw_loaded = _json.loads(story.style_constraint)
            except Exception:
                raw_loaded = None
            if not isinstance(raw_loaded, dict):
                return {"ok": False, "error": "作品文风配置损坏，请先重置文风后再微调"}
        constraint = parsed

    tuning_rules = [
        str(item).strip()
        for item in (constraint.get("tuning_rules") or [])
        if str(item).strip()
    ]
    key = (body.preset_key or "").strip()
    added_rule = ""
    if key in _TUNE_PRESETS:
        added_rule = _TUNE_PRESETS[key]
    elif key == "custom":
        added_rule = (body.note or "").strip()[:200]
    elif key != "confirm_good" and (body.note or "").strip():
        added_rule = (body.note or "").strip()[:200]
    elif key != "confirm_good":
        # 未知 key 且没有自定义说明：不能把作品误标成已完成手感校准
        return {"ok": False, "error": "未知的文风微调项", "constraint": constraint}

    if added_rule and added_rule not in tuning_rules:
        tuning_rules.append(added_rule)
        tuning_rules = tuning_rules[-6:]

    if tuning_rules:
        constraint["tuning_rules"] = tuning_rules
    if added_rule or key == "confirm_good":
        constraint["vibe_confirmed"] = True
    story.style_constraint = dump_constraint(constraint)
    db.commit()
    return {"ok": True, "constraint": constraint, "added_rule": added_rule}
