"""剧本写作路由：新建剧本（秒建作品）→ 骨架五件套流式生成 → 逐集写剧本。

剧本作品复用 Story 体系：length_type="script"，集=章（Chapter），卷=季（Volume）。
大纲五件套存 ScriptOutline（outline.json 兼容结构），质量门在 app.services.script_quality。

创建是同步秒回的（不调 LLM）；骨架生成走 SSE 流式（/outline/stream），
前端可边生成边展示进度，完成后骨架落盘。
"""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_text_config
from app.exceptions import BadRequest
from app.models.chapter import Chapter
from app.models.script_outline import ScriptOutline
from app.models.story import Story, Volume
from app.models.user import User
from app.routers._sse import sse_event, sse_response
from app.services import script_quality
from app.services import story_service
from app.services.text_model import TextModelConfig, stream_with_system

logger = get_logger("routers.script_writing")

router = APIRouter(prefix="/api/scripts", tags=["script-writing"], dependencies=[Depends(get_current_user)])

MAX_EPISODES = 120

# ── 大纲生成 prompt（五件套，与 shuohao outline.json 同构） ──

OUTLINE_SYSTEM_PROMPT = """你是网文短剧的总编剧。用户给一句点子，你直接产出短剧的改编大纲五件套，只输出一个 JSON 对象，不要任何解释、不要 markdown 围栏。

JSON 结构（字段名必须完全一致）：
{
  "source": "剧名",
  "params": {"episodes": 集数, "minutesPerEpisode": 单集分钟, "genre": "题材", "adaptMode": "原创"},
  "adaptation": {
    "core": "一句话剧眼（必填）",
    "keep": [{"what": "核心创意点", "why": "为什么保留"}],
    "cut": [], "merge": [],
    "risks": [{"what": "风险", "plan": "对策"}]
  },
  "characters": [
    {"id": "C01", "name": "角色名", "role": "定位一句话", "tier": "lead|support|functional", "arc": "人物弧", "from": ["原创"]}
  ],
  "scenes": [{"id": "S01", "name": "场景名", "primary": true}],
  "beats": [{"id": "B01", "type": "打脸/揭破/反转…", "weight": "major|minor", "episode": 集号, "setup": "铺垫", "payoff": "兑现"}],
  "episodes": [{"ep": 1, "synopsis": "叙述体梗概", "hook": "钩子问题", "suspense": "悬念", "sceneIds": ["S01"], "characterIds": ["C01"], "crowdPlan": "", "warnings": []}]
}

硬规则：
1. 角色分档：lead 1–5 人（arc 必填）、support ≤ 10 人（arc 必填）、functional ≤ 10 人（用称呼标签，如「急诊医生」，arc 可省）。
2. 主场景 ≤ 4 + ⌈集数/10⌉（夹在 5–15）。
3. 爽点表：相邻爽点间隔 ≤ 3 集、开头结尾无真空；至少 3 个 major 且最早 major 不落在最后一集；爽点类型跟着题材走（男频逆袭=打脸/扮猪吃虎，女频=复仇/反转/甜宠，家庭伦理=隐忍/爆发/和解）。
4. 每集三栏（synopsis/hook/suspense）全必填，叙述体——严禁出现「」『』“”等引号对白，出现就是越界。
5. sceneIds/characterIds 只能引用你登记的 id；每集 ≥3 个角色必须写 crowdPlan（拆解方案：怎么分机位、谁用背影/过肩带过；若实际不同框就写「三人分处两场，无同框，分场拍」）。
6. 梗概里出现雨/吻/拥抱/牵手/扭打/搂/人群/围观/众人/满堂/满座/集市/人山/手部/指尖/十指等生成难点，必须写进该集 warnings（枚举：雨戏/肢体接触/人群/手部特写），宁可多报。
7. 分集梗概每集一句话到两句话，紧扣该集爽点，把 setup/payoff 演出来。
8. episodes 数组必须正好等于用户给定的总集数（一集不多一集不少）；scenes 里每个场景必须被至少一集引用；beats 的 episode 只能在 1..总集数 范围内；major 均匀铺在前 2/3 集数里。"""


def _extract_json(text: str) -> dict:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise BadRequest("大纲生成失败：模型未返回 JSON")
    raw = re.sub(r"```[a-zA-Z]*", "", text[start : end + 1]).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BadRequest(f"大纲生成失败：JSON 解析错误 {exc}") from exc
    if not isinstance(data, dict):
        raise BadRequest("大纲生成失败：返回结构不是对象")
    return data


def _violations_text(report: dict) -> str:
    lines = [f"{v['name']}：{v['detail'] or '不满足'}" for v in report["violations"]]
    return "；".join(lines) or "未知违规"


def _user_prompt(prompt: str, genre: str, episodes: int, minutes: int, title: str = "") -> str:
    return (
        f"剧名：{title or '由你起'}\n"
        f"一句话点子：{prompt}\n"
        f"题材：{genre or '你来定'}\n"
        f"总集数：{episodes} 集 × 每集 {minutes} 分钟（episodes 数组必须正好 {episodes} 集）\n"
        f"爽点表：major 至少 3 个，均匀分布在 1..{episodes} 集的前 2/3，相邻爽点间隔 ≤ 3 集\n"
        "请直接输出五件套 JSON。"
    )


# ─── 路由 ─────────────────────────────────────────

class ScriptCreateIn(BaseModel):
    title: str = ""
    prompt: str
    genre: str = ""
    episodes: int = 30
    minutes_per_episode: int = 3


@router.post("")
async def create_script(
    payload: ScriptCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """新建剧本：秒建作品（集=章），不调 LLM。骨架五件套走 /outline/stream 流式生成。"""
    if not payload.prompt.strip():
        raise BadRequest("一句话点子不能为空")
    if not 1 <= payload.episodes <= MAX_EPISODES:
        raise BadRequest(f"集数需在 1–{MAX_EPISODES} 之间")

    story = Story(
        user_id=user.id,
        title=(payload.title or "未命名剧本").strip(),
        description=payload.prompt.strip()[:500],
        length_type="script",
        genre=(payload.genre or "").strip(),
        audience="all",
    )
    db.add(story)
    db.flush()
    volume = Volume(
        user_id=user.id,
        story_id=story.id,
        volume_number=1,
        title="第一季",
    )
    db.add(volume)
    db.flush()
    for ep in range(1, payload.episodes + 1):
        db.add(Chapter(
            user_id=user.id,
            story_id=story.id,
            volume_id=volume.id,
            chapter_number=ep,
            title=f"第{ep}集",
        ))
    # 占位大纲：存生成参数，pending 标记骨架未生成
    placeholder = {
        "pending": True,
        "params": {
            "episodes": payload.episodes,
            "minutesPerEpisode": payload.minutes_per_episode,
            "genre": payload.genre.strip(),
            "prompt": payload.prompt.strip(),
        },
    }
    db.add(ScriptOutline(
        user_id=user.id,
        story_id=story.id,
        outline=json.dumps(placeholder, ensure_ascii=False),
    ))
    db.commit()
    db.refresh(story)
    return {"story": story_service.serialize_story(story), "outline": placeholder}


def _load_script_outline(story_id: int, db: Session, user: User) -> tuple[Story, dict]:
    story = db.query(Story).filter(Story.id == story_id, Story.user_id == user.id).first()
    if story is None:
        raise BadRequest("剧本作品不存在")
    row = db.query(ScriptOutline).filter(ScriptOutline.story_id == story_id).first()
    if row is None:
        raise BadRequest("该作品没有大纲，请先新建剧本")
    try:
        outline = json.loads(row.outline)
    except json.JSONDecodeError as exc:
        raise BadRequest("大纲存储损坏") from exc
    return story, outline


@router.get("/{story_id}/outline")
def get_outline(story_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _, outline = _load_script_outline(story_id, db, user)
    if outline.get("pending"):
        return {"outline": outline, "pending": True, "passed": False, "gates": [], "violations": []}
    return {"outline": outline, "pending": False, **script_quality.validate_outline(outline)}


@router.post("/{story_id}/validate")
def validate_outline(story_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _, outline = _load_script_outline(story_id, db, user)
    if outline.get("pending"):
        raise BadRequest("骨架尚未生成，请先调用 /outline/stream")
    return script_quality.validate_outline(outline)


@router.post("/{story_id}/outline/stream")
async def stream_outline(
    story_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """流式生成骨架五件套：stage 进度事件 → delta 原文 → 质量门 → 落盘 → outline/gates/done。"""
    story, outline = _load_script_outline(story_id, db, user)
    params = outline.get("params") or {}
    episodes = int(params.get("episodes") or 30)
    minutes = int(params.get("minutesPerEpisode") or 3)
    genre = params.get("genre") or ""
    prompt = params.get("prompt") or (story.description or "")
    title_hint = "" if story.title == "未命名剧本" else story.title

    async def gen():
        yield sse_event("stage", {"stage": "generating", "text": "正在生成骨架五件套（人物表 / 场景表 / 爽点表 / 分集梗概）…"})

        acc = ""
        async for delta in stream_with_system(
            messages=[{"role": "user", "content": _user_prompt(prompt, genre, episodes, minutes, title_hint)}],
            cfg=cfg,
            system_prompt=OUTLINE_SYSTEM_PROMPT,
            max_tokens=12000,
            disable_reasoning=True,
        ):
            acc += delta
            yield sse_event("delta", delta)

        try:
            data = _extract_json(acc)
        except BadRequest as exc:
            yield sse_event("error", str(exc))
            return

        data.setdefault("params", {})
        data["params"].update({
            "episodes": episodes,
            "minutesPerEpisode": minutes,
            "genre": genre,
            "adaptMode": "原创",
        })
        if not data.get("source"):
            data["source"] = title_hint or prompt[:20]
        data = script_quality.normalize_outline(data)
        report = script_quality.validate_outline(data)

        if not report["passed"]:
            yield sse_event("stage", {"stage": "retrying", "text": "质量门未过，按违规逐条修复重试…"})
            fix_prompt = (
                f"上一版大纲未过质量门，违规如下：{_violations_text(report)}。"
                "请只修复这些问题并重新输出完整 JSON。"
            )
            acc2 = ""
            async for delta in stream_with_system(
                messages=[{"role": "user", "content": fix_prompt}],
                cfg=cfg,
                system_prompt=OUTLINE_SYSTEM_PROMPT,
                max_tokens=12000,
                disable_reasoning=True,
            ):
                acc2 += delta
                yield sse_event("delta", delta)
            try:
                data = _extract_json(acc2)
            except BadRequest as exc:
                yield sse_event("error", str(exc))
                return
            data.setdefault("params", {})
            data["params"].update({
                "episodes": episodes,
                "minutesPerEpisode": minutes,
                "genre": genre,
                "adaptMode": "原创",
            })
            if not data.get("source"):
                data["source"] = title_hint or prompt[:20]
            data = script_quality.normalize_outline(data)
            report = script_quality.validate_outline(data)

        if not report["passed"]:
            yield sse_event("error", f"大纲未过质量门：{_violations_text(report)}")
            return

        yield sse_event("stage", {"stage": "saving", "text": "质量门通过，正在写入作品…"})
        if story.title == "未命名剧本" and data.get("source"):
            story.title = str(data["source"])[:255]
        row = db.query(ScriptOutline).filter(ScriptOutline.story_id == story_id).first()
        if row is not None:
            row.outline = json.dumps(data, ensure_ascii=False)
            db.commit()
        yield sse_event("outline", data)
        yield sse_event("gates", report)
        yield sse_event("done", "")

    return sse_response(gen())


class ScriptEpisodeIn(BaseModel):
    instruction: str = ""


@router.post("/{story_id}/episodes/{ep}/stream")
async def stream_episode(
    story_id: int,
    ep: int,
    payload: ScriptEpisodeIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """写某一集剧本：按大纲该集三栏 + 爽点流式生成节拍流正文，落盘到对应章。"""
    _, outline = _load_script_outline(story_id, db, user)
    if outline.get("pending"):
        raise BadRequest("骨架尚未生成")
    episodes = outline.get("episodes") or []
    if ep < 1 or ep > len(episodes):
        raise BadRequest(f"集数越界：共 {len(episodes)} 集")
    ep_data = episodes[ep - 1]

    params = outline.get("params") or {}
    minutes = int(params.get("minutesPerEpisode") or 3)
    beats_here = [b for b in (outline.get("beats") or []) if int(b.get("episode") or 0) == ep]
    characters = outline.get("characters") or []
    scenes = outline.get("scenes") or []
    scene_names = {s["id"]: s.get("name", "") for s in scenes}

    char_lines = "、".join(
        f"{c.get('name')}（{c.get('role', '')}）" for c in characters
        if c.get("tier") in ("lead", "support")
    )
    beat_lines = "；".join(
        f"第{b.get('episode')}集[{b.get('type')}] {b.get('setup')} → {b.get('payoff')}"
        for b in beats_here
    ) or "本集无登记爽点"
    scene_ids = ep_data.get("sceneIds") or []
    scene_text = "、".join(scene_names.get(sid, sid) for sid in scene_ids)

    system_prompt = (
        "你是短剧剧本写手。按给定的本集梗概写一集剧本正文，格式必须严格遵循：\n"
        "1. 场次行：「场 N · 地点 · 时段 · 内/外」\n"
        "2. 动作节拍行：以「△」开头，一句画面动作\n"
        "3. 台词行：「角色名（语气）：台词」，单句不超过 35 字\n"
        "4. 动作与台词交替（节拍流），每场至少一个△动作节拍\n"
        "5. 开场 3 个节拍内必须落下第一句台词（钩子要冷开场）\n"
        "6. 只输出剧本正文，不要解释、不要 markdown。"
    )
    user_prompt = (
        f"剧名：{outline.get('source', '')}\n"
        f"本集：第 {ep} 集（全剧 {len(episodes)} 集，单集 {minutes} 分钟预算）\n"
        f"梗概：{ep_data.get('synopsis', '')}\n"
        f"钩子：{ep_data.get('hook', '')}\n"
        f"悬念：{ep_data.get('suspense', '')}\n"
        f"本集爽点：{beat_lines}\n"
        f"可用场景：{scene_text}\n"
        f"出场角色：{char_lines}\n"
        f"写作要求：{payload.instruction or '节奏紧，钩子压前3拍，结尾留悬念'}"
    )

    chapter = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id, Chapter.chapter_number == ep)
        .first()
    )

    async def gen():
        acc = ""
        async for delta in stream_with_system(
            messages=[{"role": "user", "content": user_prompt}],
            cfg=cfg,
            system_prompt=system_prompt,
            max_tokens=6000,
            disable_reasoning=True,
        ):
            acc += delta
            yield sse_event("delta", delta)
        if chapter is not None and acc.strip():
            chapter.novel_content = acc.strip()
            chapter.title = f"第{ep}集"
            db.commit()
        report = script_quality.validate_episode_text(acc, minutes_per_episode=minutes)
        yield sse_event("gates", report)
        yield sse_event("done", "")

    return sse_response(gen())
