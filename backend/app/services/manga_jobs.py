"""
漫画生成长任务管理。

设计：
- 任务状态/进度落 MangaJob 表（多 worker / 重启可恢复）
- 实时事件用进程内 broker 广播（多 SSE 订阅者共享）
- SSE 重连：先从 DB 拉历史（已生成的图 + 当前进度），再订阅广播
- 重启回收：worker 启动时把所有 running/pending 状态标 failed

并发要点：
- 同一 chapter 同时只能有一个 active job（DB 查询 + 内存锁双保险）
- 不同 chapter 完全独立，可并行
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.background import spawn
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.manga import MangaImage, MangaJob, MangaJobStatus
from app.services.image_model import ImageModelConfig, generate_manga_image
from app.utils.helpers import utc_now

logger = get_logger("services.manga_jobs")


# ─── 进程内事件 broker ──────────────────────────────
@dataclass
class _JobBroker:
    """每个 active job 一个 broker。事件广播给所有 SSE 订阅者。"""

    chapter_id: int
    history: list[dict] = field(default_factory=list)
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    done: bool = False
    cancelled: bool = False

    def publish(self, event: dict) -> None:
        self.history.append(event)
        # 限制历史长度防内存膨胀
        if len(self.history) > 500:
            self.history = self.history[-500:]
        for q in list(self.subscribers):
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(event)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)


# 全局 broker registry：chapter_id -> _JobBroker
# PR3 之后会换成 Redis Pub/Sub
_BROKERS: dict[int, _JobBroker] = {}
_BROKERS_LOCK = asyncio.Lock()


# ─── 任务参数 ──────────────────────────────────────
@dataclass(slots=True)
class MangaJobInput:
    chapter_id: int
    user_id: int | None
    scenes: list[str]
    color_mode: str
    quality: str | None
    character_profiles: str
    ref_image_paths: list[Path]
    image_cfg: ImageModelConfig


# ─── 公共 API ───────────────────────────────────────
async def start_or_attach_job(payload: MangaJobInput, db: Session) -> MangaJob:
    """
    启动一个新 job；如果该章节已有 active job，则附着它（不重复启动）。
    """
    async with _BROKERS_LOCK:
        existing = (
            db.query(MangaJob)
            .filter(
                MangaJob.chapter_id == payload.chapter_id,
                MangaJob.status.in_([MangaJobStatus.pending, MangaJobStatus.running]),
            )
            .order_by(MangaJob.id.desc())
            .first()
        )
        if existing and payload.chapter_id in _BROKERS:
            return existing

        # 把脏的 active 状态（broker 已不在）重置为 failed
        if existing:
            existing.status = MangaJobStatus.failed
            existing.error = "任务已中断（进程重启）"
            existing.finished_at = utc_now()
            db.commit()

        job = MangaJob(
            chapter_id=payload.chapter_id,
            user_id=payload.user_id,
            status=MangaJobStatus.pending,
            total=len(payload.scenes),
            progress=0,
            color_mode=payload.color_mode,
            quality=payload.quality,
            scenes_json=json.dumps(payload.scenes, ensure_ascii=False),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        broker = _JobBroker(chapter_id=payload.chapter_id)
        _BROKERS[payload.chapter_id] = broker

        spawn(_run_job(job.id, payload, broker), name=f"manga-job-{job.id}")
        return job


async def stream_job(chapter_id: int, db: Session) -> AsyncGenerator[dict, None]:
    """
    SSE 流：先回放历史（让重连客户端看到已完成的图），再订阅实时事件。
    """
    # 历史快照：DB 中已存的 images + 当前 progress
    job = (
        db.query(MangaJob)
        .filter(MangaJob.chapter_id == chapter_id)
        .order_by(MangaJob.id.desc())
        .first()
    )
    if not job:
        yield {"event": "error", "data": json.dumps({"error": "No job found"}, ensure_ascii=False)}
        return

    scenes = json.loads(job.scenes_json) if job.scenes_json else []
    yield {"event": "scenes", "data": json.dumps({"scenes": scenes}, ensure_ascii=False)}

    # H8：刷新 job 状态，避免过期缓存（expire_on_commit=False + identity map）
    # 导致 _run_job 已完成仍误判为 running、走入 broker 缺失分支误报「任务状态异常」
    db.refresh(job)

    def _image_event(img: MangaImage) -> dict:
        return {
            "event": "image",
            "data": json.dumps(
                {
                    "id": img.id,
                    "image_number": img.image_number,
                    "image_path": img.image_path,
                    "prompt": img.prompt or "",
                },
                ensure_ascii=False,
            ),
        }

    sent_image_ids: set[int] = set()
    images = (
        db.query(MangaImage)
        .filter(MangaImage.chapter_id == chapter_id)
        .order_by(MangaImage.image_number)
        .all()
    )
    for img in images:
        sent_image_ids.add(img.id)
        yield _image_event(img)

    if job.status == MangaJobStatus.succeeded:
        yield {
            "event": "done",
            "data": json.dumps({"message": "漫画生成完成！"}, ensure_ascii=False),
        }
        return
    if job.status in (MangaJobStatus.failed, MangaJobStatus.cancelled):
        yield {
            "event": "error",
            "data": json.dumps({"error": job.error or "任务已中止"}, ensure_ascii=False),
        }
        return

    # 仍在运行：订阅 broker
    broker = _BROKERS.get(chapter_id)
    if not broker:
        # 没有 broker 但 DB 状态还是 running → 异常情况，标失败
        # H8：broker 没了但状态仍 running，可能 _run_job 刚完成已移除 broker，再确认终态
        db.refresh(job)
        if job.status == MangaJobStatus.succeeded:
            # M7：补发 DB 快照之后刚提交的图
            fresh = (
                db.query(MangaImage)
                .filter(MangaImage.chapter_id == chapter_id, ~MangaImage.id.in_(sent_image_ids))
                .order_by(MangaImage.image_number)
                .all()
            )
            for img in fresh:
                yield _image_event(img)
            yield {"event": "done", "data": json.dumps({"message": "漫画生成完成！"}, ensure_ascii=False)}
            return
        if job.status in (MangaJobStatus.failed, MangaJobStatus.cancelled):
            yield {"event": "error", "data": json.dumps({"error": job.error or "任务已中止"}, ensure_ascii=False)}
            return
        yield {"event": "error", "data": json.dumps({"error": "任务状态异常，请重新启动"}, ensure_ascii=False)}
        return

    queue = broker.subscribe()
    try:
        # M7：history 不再跳过 image 事件，按 id 去重（DB 快照可能漏掉刚提交的图）
        for ev in broker.history:
            if ev.get("event") == "image":
                try:
                    img_id = json.loads(ev.get("data") or "{}").get("id")
                    if img_id in sent_image_ids:
                        continue
                    if img_id is not None:
                        sent_image_ids.add(img_id)
                except Exception:
                    pass
            yield ev
        while True:
            ev = await queue.get()
            yield ev
            if ev.get("event") in {"done", "error"}:
                return
    finally:
        broker.unsubscribe(queue)


async def cancel_job(chapter_id: int, db: Session) -> bool:
    """主动取消（PR3 暴露 endpoint）。"""
    job = (
        db.query(MangaJob)
        .filter(
            MangaJob.chapter_id == chapter_id,
            MangaJob.status.in_([MangaJobStatus.pending, MangaJobStatus.running]),
        )
        .first()
    )
    if not job:
        return False
    job.status = MangaJobStatus.cancelled
    job.error = "用户取消"
    job.finished_at = utc_now()
    db.commit()

    broker = _BROKERS.get(chapter_id)
    if broker:
        # 置位取消标志，让 _run_job 在下一张图前停止（不覆盖 cancelled 状态）
        broker.cancelled = True
        broker.publish({"event": "error", "data": json.dumps({"error": "用户取消"}, ensure_ascii=False)})
    return True


def cleanup_stale_jobs() -> int:
    """worker 启动时调一次。把所有 active 状态的 job 标记为 failed。"""
    db = SessionLocal()
    try:
        result = db.execute(
            update(MangaJob)
            .where(MangaJob.status.in_([MangaJobStatus.pending, MangaJobStatus.running]))
            .values(
                status=MangaJobStatus.failed,
                error="进程重启时中止",
                finished_at=utc_now(),
            )
        )
        db.commit()
        count = result.rowcount or 0
        if count:
            logger.warning("cleanup_stale_jobs: 重置 %s 个未完成任务", count)
        return count
    finally:
        db.close()


# ─── 内部：实际跑任务 ──────────────────────────────
async def _run_job(
    job_id: int,
    payload: MangaJobInput,
    broker: _JobBroker,
) -> None:
    db = SessionLocal()
    try:
        job = db.get(MangaJob, job_id)
        if not job:
            return

        job.status = MangaJobStatus.running
        db.commit()

        broker.publish(
            {"event": "scenes", "data": json.dumps({"scenes": payload.scenes}, ensure_ascii=False)}
        )

        existing = {
            img.image_number: img
            for img in db.query(MangaImage).filter(MangaImage.chapter_id == payload.chapter_id).all()
        }

        for i, scene_prompt in enumerate(payload.scenes, start=1):
            # 用户取消：立即停止，保持 DB 的 cancelled 状态
            if broker.cancelled:
                return

            if i in existing:
                img = existing[i]
                broker.publish(
                    {
                        "event": "image",
                        "data": json.dumps(
                            {
                                "id": img.id,
                                "image_number": i,
                                "image_path": img.image_path,
                                "prompt": img.prompt or scene_prompt,
                            },
                            ensure_ascii=False,
                        ),
                    }
                )
                job.progress = i
                db.commit()
                continue

            broker.publish(
                {
                    "event": "progress",
                    "data": json.dumps(
                        {"current": i, "total": job.total, "prompt": scene_prompt},
                        ensure_ascii=False,
                    ),
                }
            )
            job.current_image_number = i
            db.commit()

            try:
                image_path = await generate_manga_image(
                    chapter_id=payload.chapter_id,
                    image_number=i,
                    scene_prompt=scene_prompt,
                    all_scenes=payload.scenes,
                    character_profiles=payload.character_profiles,
                    ref_image_paths=payload.ref_image_paths,
                    color_mode=payload.color_mode,
                    cfg=payload.image_cfg,
                )
            except Exception as exc:
                logger.exception("generate image failed chapter=%s n=%s", payload.chapter_id, i)
                job.status = MangaJobStatus.failed
                job.error = f"第 {i} 张生成失败: {exc}"
                job.finished_at = utc_now()
                db.commit()
                broker.publish(
                    {"event": "error", "data": json.dumps({"error": job.error}, ensure_ascii=False)}
                )
                return

            manga = MangaImage(
                user_id=payload.user_id,
                chapter_id=payload.chapter_id,
                image_number=i,
                image_path=image_path,
                prompt=scene_prompt,
            )
            db.add(manga)
            job.progress = i
            db.commit()
            db.refresh(manga)

            broker.publish(
                {
                    "event": "image",
                    "data": json.dumps(
                        {
                            "id": manga.id,
                            "image_number": i,
                            "image_path": image_path,
                            "prompt": scene_prompt,
                        },
                        ensure_ascii=False,
                    ),
                }
            )

        # 生成期间可能被取消（await 图生成时置位），此时保持 cancelled 状态
        if broker.cancelled:
            return

        job.status = MangaJobStatus.succeeded
        job.finished_at = utc_now()
        db.commit()
        broker.publish(
            {"event": "done", "data": json.dumps({"message": "漫画生成完成！"}, ensure_ascii=False)}
        )

    except Exception as exc:
        logger.exception("manga job crashed chapter=%s", payload.chapter_id)
        try:
            job = db.get(MangaJob, job_id)
            if job and job.status not in (MangaJobStatus.succeeded, MangaJobStatus.cancelled):
                job.status = MangaJobStatus.failed
                job.error = str(exc)
                job.finished_at = utc_now()
                db.commit()
        except Exception:
            db.rollback()
        broker.publish({"event": "error", "data": json.dumps({"error": str(exc)}, ensure_ascii=False)})
    finally:
        broker.done = True
        async with _BROKERS_LOCK:
            _BROKERS.pop(payload.chapter_id, None)
        db.close()
