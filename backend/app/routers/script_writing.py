"""剧本写作路由：新建剧本（秒建作品）→ 骨架五件套流式生成 → 逐集写剧本。

剧本作品复用 Story 体系：length_type="script"，集=章（Chapter），卷=季（Volume）。
大纲五件套存 ScriptOutline（outline.json 兼容结构），质量门在 app.services.script_quality。

创建是同步秒回的（不调 LLM）；骨架生成走 SSE 流式（/outline/stream），
前端可边生成边展示进度，完成后骨架落盘。
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from app.services.writing_packs import pov_value
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.background import spawn
from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.exceptions import BadRequest
from shared.models.chapter import Chapter
from app.models.script_outline import ScriptOutline
from shared.models.story import Story, Volume
from shared.models.user import User
from app.routers._sse import sse_event, sse_response
from app.services import script_quality
from app.services import story_service
from app.services.script_service import html_to_plain  # noqa: F401  (源小说摘录用,与script.py同源)
from app.services.text_model import TextModelConfig, stream_with_system

logger = get_logger("routers.script_writing")

router = APIRouter(prefix="/api/scripts", tags=["script-writing"], dependencies=[Depends(get_current_user)])

MAX_EPISODES = 120

# 五件套 JSON 输出上限：30 集三栏全量约 1–1.5 万 token，32k 足够 60 集紧凑输出；
# 不用 262144 大上限，防止推理模型陷入超长思考。
OUTLINE_MAX_TOKENS = 32768

# 五件套顶层组件 key：进度按「已实际输出几个」推进（真实信号，非估算）
OUTLINE_SECTIONS = ("characters", "scenes", "beats", "episodes", "adaptation")


async def _extract_episode_facts(story_id: int, ep: int) -> None:
    """写后抽取本集事实进世界观图谱（后台，静默失败不阻塞写作）。"""
    from app.services import memory_facts

    try:
        await memory_facts.start_fact_extraction(
            story_id,
            chapter_start=ep,
            chapter_end=ep,
            force=False,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("episode 抽取跳过 story=%s ep=%s: %s", story_id, ep, exc)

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


def _user_prompt(prompt: str, genre: str, episodes: int, minutes: int, title: str = "", source_desc: str = "") -> str:
    head = (
        f"剧名：{title or '由你起'}\n"
        f"{'原著的改编要求' if source_desc else '一句话点子'}：{prompt}\n"
        f"题材：{genre or '你来定'}\n"
        f"总集数：{episodes} 集 × 每集 {minutes} 分钟（episodes 数组必须正好 {episodes} 集）\n"
        f"爽点表：major 至少 3 个，均匀分布在 1..{episodes} 集的前 2/3，相邻爽点间隔 ≤ 3 集\n"
    )
    if source_desc:
        return head + (
            f"【原著原料】\n{source_desc}\n\n"
            "【改编规则】短剧只装一条主线加至多一条副线：能砍的线写进 adaptation.cut（每条带 why），"
            "功能重复的人物合并进 adaptation.merge；保留的东西写进 adaptation.keep 并尽量附 evidence（原著片段）；"
            "爽点表从原著抽（打脸/揭破/反转/隐忍爆发），仍是相邻间隔 ≤ 3 集。\n"
            "请直接输出五件套 JSON。"
        )
    return head + "请直接输出五件套 JSON。"


# ─── 路由 ─────────────────────────────────────────

class ScriptCreateIn(BaseModel):
    title: str = Field(default="", max_length=120)
    audience: str = "all"
    viewpoint: str = "第三人称"
    platform: str = ""
    prompt: str
    genre: str = ""
    episodes: int = 30
    minutes_per_episode: int = 3
    # 改编模式：指定源长篇，骨架生成时注入原著原料（角色/章节/简介）
    source_story_id: int | None = None


@router.post("")
def create_script(
    payload: ScriptCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """新建剧本：秒建作品（集=章），不调 LLM。骨架五件套走 /outline/stream 流式生成。"""
    if not payload.prompt.strip():
        raise BadRequest("一句话点子不能为空")
    if not 1 <= payload.episodes <= MAX_EPISODES:
        raise BadRequest(f"集数需在 1–{MAX_EPISODES} 之间")

    source_title = ""
    if payload.source_story_id:
        source = db.query(Story).filter(
            Story.id == payload.source_story_id,
            Story.user_id == user.id,
            Story.deleted_at.is_(None),
        ).first()
        if source is None:
            raise BadRequest("源作品不存在或不属于你")
        source_title = source.title

    story = Story(
        user_id=user.id,
        title=(payload.title or "未命名短剧").strip(),
        description=payload.prompt.strip()[:500],
        length_type="script",
        genre=(payload.genre or "").strip(),
        audience={"男频": "male", "女频": "female", "male": "male", "female": "female"}.get(payload.audience, "all"),
        perspective=pov_value(payload.viewpoint) or "third",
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
            "platform": payload.platform.strip(),
            "viewpoint": payload.viewpoint,
            "audience": payload.audience,
            "sourceStoryId": payload.source_story_id,
            "sourceTitle": source_title,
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


def _load_script_outline(db: Session, story_id: int) -> dict:
    """读剧本骨架大纲行。调用方必须已通过 get_owned_story 校验作品所有权。"""
    row = db.query(ScriptOutline).filter(ScriptOutline.story_id == story_id).first()
    if row is None:
        raise BadRequest("该作品没有大纲，请先新建短剧")
    try:
        outline = json.loads(row.outline)
    except json.JSONDecodeError as exc:
        raise BadRequest("大纲存储损坏") from exc
    return outline


@router.get("/{story_id}/outline")
def get_outline(story: Story = Depends(get_owned_story), db: Session = Depends(get_db)):
    outline = _load_script_outline(db, story.id)
    progress = (
        db.query(ScriptOutline.progress)
        .filter(ScriptOutline.story_id == story.id)
        .scalar()
    ) or 0
    if outline.get("pending"):
        # failed 标记由启动回收器写入（script_service.reap_stale_script_outlines）：
        # 服务重启杀掉骨架后台任务后，前端要能显示「生成失败」而不是永远转圈
        return {
            "outline": outline,
            "pending": True,
            "failed": bool(outline.get("failed")),
            "error": outline.get("error"),
            "passed": False,
            "gates": [],
            "violations": [],
            "progress": progress,
        }
    return {"outline": outline, "pending": False, "progress": progress, **script_quality.validate_outline(outline)}


@router.post("/{story_id}/validate")
def validate_outline(story: Story = Depends(get_owned_story), db: Session = Depends(get_db)):
    outline = _load_script_outline(db, story.id)
    if outline.get("pending"):
        raise BadRequest("骨架尚未生成，请先调用 /outline/stream")
    return script_quality.validate_outline(outline)


def _write_script_progress(story_id: int, value: int) -> None:
    """进度锚点落库。同步函数，只在 to_thread 里调用。"""
    from app.core.database import SessionLocal

    with SessionLocal() as _db:
        _row = _db.query(ScriptOutline).filter(ScriptOutline.story_id == story_id).first()
        if _row is not None:
            _row.progress = max(_row.progress or 0, value)
            _db.commit()


def _save_script_outline(story_id: int, data: dict) -> None:
    """骨架五件套落盘（含剧名兜底）。同步函数，只在 to_thread 里调用。"""
    from app.core.database import SessionLocal

    with SessionLocal() as sdb:
        story_row = sdb.get(Story, story_id)
        if story_row is not None and story_row.title == "未命名短剧" and data.get("source"):
            story_row.title = str(data["source"])[:255]
        row = sdb.query(ScriptOutline).filter(ScriptOutline.story_id == story_id).first()
        if row is not None:
            row.outline = json.dumps(data, ensure_ascii=False)
            row.progress = 100
            sdb.commit()


def _collect_source_material(source_id: int, user_id: int) -> str:
    """改编原料：源作品简介 / 角色设定 / 前 10 章摘录。同步函数，只在 to_thread 里调用。

    source_id 来自请求参数，在这里复用「只允许读自己作品」的归属校验。
    """
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        src = db.query(Story).filter(Story.id == source_id, Story.user_id == user_id, Story.deleted_at.is_(None)).first()
        if src is None:
            return ""
        parts = [f"书名：《{src.title}》"]
        if (src.description or "").strip():
            parts.append((src.description or "").strip())
        profiles = (src.character_profiles or "").strip()
        if profiles:
            parts.append("【角色设定】\n" + profiles[:1200])
        src_chapters = (
            db.query(Chapter)
            .filter(Chapter.story_id == src.id)
            .order_by(Chapter.chapter_number)
            .limit(10)
            .all()
        )
        excerpts = []
        for ch in src_chapters:
            plain = html_to_plain(ch.novel_content or "") or ""
            if not plain.strip():
                continue
            excerpts.append(f"【{ch.title or f'第{ch.chapter_number}章'}】\n{plain[:400]}")
        if excerpts:
            parts.append("【前若干章摘录】\n" + "\n\n".join(excerpts))
        return "\n\n".join(p for p in parts if p)


def _save_episode_body(story_id: int, ep: int, body: str, to_html) -> None:
    """把生成的这一集正文落盘到对应章。同步函数，只在 to_thread 里调用。

    to_html 由调用方传入（它自带内容转义逻辑），避免这里重复一份实现。
    """
    from app.core.database import SessionLocal
    from app.services.chapter_text import snapshot_chapter_revision

    with SessionLocal() as sdb:
        ch = (
            sdb.query(Chapter)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number == ep)
            .first()
        )
        if ch is not None:
            # 与其他全部正文写入口同一纪律：覆盖前先快照旧稿，重新生成某一集
            # 也不得无痕抹掉上一版（后台任务模式 throttle=False，必留）。
            # 旧稿为空（首写）无可恢复的东西，不建空快照——与 PUT/替换入口一致。
            if (ch.novel_content or "").strip():
                snapshot_chapter_revision(sdb, ch, ch.novel_content, throttle=False)
            ch.novel_content = to_html(body)
            ch.title = f"第{ep}集"
            sdb.commit()


async def _run_outline_generation(
    cfg: TextModelConfig,
    *,
    story_id: int,
    prompt: str,
    genre: str,
    episodes: int,
    minutes: int,
    title_hint: str,
    source_desc: str = "",
    previous: dict | None = None,
    adjust: str = "",
    emit,
) -> None:
    """后台任务：生成骨架五件套 → 质量门 → 落盘。

    独立于 SSE 响应运行（客户端断开也不中断），事件经 emit(event, data) 输出。
    落盘用独立 Session：请求断开后请求级 db 已关闭。
    """

    params = (previous or {}).get("params") or {}

    async def set_progress(value: int) -> None:
        """进度锚点落库（任务中心按此显示百分比）。失败不阻塞生成。

        落库放线程池：生成过程中每输出约 400 字就写一次，同步写落在事件循环里
        会持续抢占——同一时间用户在页面上的任何请求都要排队等它。
        """
        try:
            await asyncio.to_thread(_write_script_progress, story_id, value)
        except Exception:
            logger.debug("update script outline progress failed story=%s", story_id, exc_info=True)
        try:
            emit("progress", value)
        except Exception:
            pass

    async def run_once(user_content: str) -> str:
        # 真实进度信号：五件套顶层 key 已输出几个 → 5% + 每件 13%（全出现=70%）。
        # 不按字数估算——只以 LLM 实际输出内容为准。
        acc = ""
        async for delta in stream_with_system(
            messages=[{"role": "user", "content": user_content}],
            cfg=cfg,
            system_prompt=OUTLINE_SYSTEM_PROMPT,
            max_tokens=OUTLINE_MAX_TOKENS,
            # 骨架五件套输出长，开思考会先闷头推理数分钟、前端 0 字卡 5%。
            # 显式关思考并设首字/空闲超时，首字秒级到达。
            disable_reasoning=True,
            first_token_timeout=45,
            timeout=180,
        ):
            acc += delta
            emit("delta", delta)
            # 每 ~400 字检查一次已输出的五件套组件（避免高频扫描长串）
            if len(acc) % 400 < len(delta):
                done = sum(1 for k in OUTLINE_SECTIONS if f'"{k}"' in acc)
                await set_progress(min(70, 5 + done * 13))
        return acc

    def finalize(raw: dict) -> tuple[dict, dict]:
        """补 params/剧名 → 确定性自愈 → 质量门校验。"""
        raw.setdefault("params", {})
        raw["params"].update({
            **params,
            "prompt": prompt,
            "episodes": episodes,
            "minutesPerEpisode": minutes,
            "genre": genre,
            "adaptMode": "改编" if source_desc else "原创",
        })
        if not raw.get("source"):
            raw["source"] = title_hint or prompt[:20]
        healed = script_quality.normalize_outline(raw)
        return healed, script_quality.validate_outline(healed)

    emit("stage", {"stage": "generating", "text": "正在生成骨架五件套（人物表 / 场景表 / 爽点表 / 分集梗概）…"})
    await set_progress(5)

    # 第一次生成；上游连接中断（长输出常见）就完整重试一次
    first_prompt = _user_prompt(prompt, genre, episodes, minutes, title_hint, source_desc)
    for key, label in (("audience", "读者"), ("viewpoint", "视角"), ("platform", "目标平台")):
        if params.get(key):
            first_prompt += f"\n{label}：{params[key]}"
    if adjust and previous and not previous.get("pending"):
        base = {key: previous.get(key) for key in ("source", *OUTLINE_SECTIONS)}
        first_prompt += (
            "\n以下是原骨架。仅根据作者意见修改相关字段，其他人物、情节、集序和 ID 原样保留。"
            f"\n{json.dumps(base, ensure_ascii=False)}\n作者微调意见：{adjust}"
        )
    try:
        acc = await run_once(first_prompt)
    except Exception as exc:
        logger.warning("outline first generation interrupted story=%s: %s", story_id, exc)
        emit("stage", {"stage": "retrying", "text": "生成连接中断，正在完整重试…"})
        acc = await run_once(first_prompt)

    # JSON 损坏（多为输出截断）就紧凑重试一次
    await set_progress(75)
    try:
        data, report = finalize(_extract_json(acc))
    except BadRequest:
        emit("stage", {"stage": "retrying", "text": "输出 JSON 损坏或截断，正在紧凑重试…"})
        acc = await run_once(
            first_prompt + "\n上一版输出的 JSON 损坏或被截断。请重新输出完整五件套 JSON："
            "内容紧凑、所有字段齐全，一个字段都不要省略。",
        )
        data, report = finalize(_extract_json(acc))

    # 自愈层没修掉的违规才交给 LLM 逐条修复（一次）
    await set_progress(80)
    if not report["passed"]:
        emit("stage", {"stage": "retrying", "text": "质量门未过，按违规逐条修复重试…"})
        acc = await run_once(
            first_prompt + f"\n上一版大纲：{json.dumps(data, ensure_ascii=False)}\n上一版大纲未过质量门，违规如下：{_violations_text(report)}。"
            "请只修复这些问题并重新输出完整 JSON。",
        )
        data, report = finalize(_extract_json(acc))

    if not report["passed"]:
        raise BadRequest(f"大纲未过质量门：{_violations_text(report)}")

    emit("stage", {"stage": "saving", "text": "质量门通过，正在写入作品…"})
    await set_progress(95)

    await asyncio.to_thread(_save_script_outline, story_id, data)
    emit("outline", data)
    emit("gates", report)
    emit("done", "")


class ScriptAdjustment(BaseModel):
    adjust: str = Field(default="", max_length=2000)


@router.post("/{story_id}/outline/stream")
async def stream_outline(
    payload: ScriptAdjustment | None = None,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """流式生成骨架五件套：stage 进度事件 → delta 原文 → 质量门 → 落盘 → outline/gates/done。

    后台任务模式：客户端断开不会中断生成与落盘（不白花 LLM 费用）。
    """
    story_id = story.id
    outline = _load_script_outline(db, story_id)
    params = outline.get("params") or {}
    episodes = int(params.get("episodes") or 30)
    minutes = int(params.get("minutesPerEpisode") or 3)
    genre = params.get("genre") or ""
    prompt = params.get("prompt") or (story.description or "")
    title_hint = "" if story.title == "未命名短剧" else story.title

    # 改编模式：从源长篇收集原料（简介 / 角色设定 / 前若干章摘录）
    source_desc = ""
    source_id = params.get("sourceStoryId")
    if source_id:
        # 读源作品 + 前 10 章正文 + 逐章去标签：同步重活，放线程池
        source_desc = await asyncio.to_thread(_collect_source_material, source_id, user.id)

    async def gen():
        queue: asyncio.Queue = asyncio.Queue()

        def emit(event: str, data) -> None:
            queue.put_nowait((event, data))

        async def run():
            try:
                await _run_outline_generation(
                    cfg,
                    story_id=story_id,
                    prompt=prompt,
                    genre=genre,
                    episodes=episodes,
                    minutes=minutes,
                    title_hint=title_hint,
                    source_desc=source_desc,
                    previous=outline,
                    adjust=payload.adjust.strip() if payload else "",
                    emit=emit,
                )
            except BadRequest as exc:
                emit("error", str(exc))
            except Exception as exc:
                logger.warning("outline stream failed story=%s: %s", story_id, exc)
                emit("error", f"大纲生成失败：{exc}")
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(run(), context=contextvars.Context())
        while True:
            item = await queue.get()
            if item is None:
                break
            event, data = item
            yield sse_event(event, data)
        await task

    return sse_response(gen())


class ScriptEpisodeIn(BaseModel):
    instruction: str = ""


@router.post("/{story_id}/episodes/{ep}/stream")
async def stream_episode(
    ep: int,
    payload: ScriptEpisodeIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """写某一集剧本：按大纲该集三栏 + 爽点流式生成节拍流正文，落盘到对应章。

    后台任务模式：生成 + 质量门 + 落盘在独立任务里跑，SSE 只订阅进度——
    客户端断开不会中断生成与落盘（不白花 LLM 费用）。
    """
    story_id = story.id
    outline = _load_script_outline(db, story_id)
    if outline.get("pending"):
        raise BadRequest("骨架尚未生成")

    from app.services.script_writer import episode_handoff, generate_episode_with_quality, script_text_to_html
    from shared.plain_text import html_to_plain

    previous = db.query(Chapter.novel_content).filter_by(story_id=story_id, chapter_number=ep - 1).scalar() if ep > 1 else ""
    handoff = episode_handoff(html_to_plain(previous or ""), outline)

    async def gen():
        holder: dict = {}
        queue: asyncio.Queue = asyncio.Queue()

        async def run():
            try:
                body, report, revised = await generate_episode_with_quality(
                    cfg, outline, ep, payload.instruction, on_delta=queue.put_nowait, anchors=handoff,
                )
                holder["body"], holder["report"], holder["revised"] = body, report, revised
                # 落盘用独立 Session：客户端断开后请求级 db 已关闭；正文转 HTML + 写库
                # 是同步重活，放线程池（这一集几千字，转义与写库都不该占事件循环）
                # 台词未登记等提示项不阻断本集落库，避免稿纸 0 字；仅正文为空才拦截。
                if not body.strip():
                    holder["error"] = "本集未保存：正文为空"
                    return
                if body.strip():
                    await asyncio.to_thread(
                        _save_episode_body, story_id, ep, body.strip(), script_text_to_html
                    )
                    # 写后联动世界记忆：后台抽取本集事实进图谱（与 agent 写集一致）
                    spawn(
                        _extract_episode_facts(story_id, ep),
                        name=f"sync-episode-{story_id}-{ep}",
                    )
            except ValueError as exc:
                holder["error"] = str(exc)
            except Exception as exc:
                logger.warning("episode stream failed story=%s ep=%s: %s", story_id, ep, exc)
                holder["error"] = f"剧本生成失败：{exc}"
            finally:
                await queue.put(None)

        task = asyncio.create_task(run(), context=contextvars.Context())
        while True:
            delta = await queue.get()
            if delta is None:
                break
            yield sse_event("delta", delta)
        await task
        if holder.get("error"):
            yield sse_event("error", holder["error"])
            return
        yield sse_event("gates", holder["report"])
        yield sse_event("done", "")

    return sse_response(gen())
