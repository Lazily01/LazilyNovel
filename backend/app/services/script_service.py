"""短剧相关的小工具（原「小说改编为剧本」链已随实验室下线，只留共用工具）。

`html_to_plain` 仍被剧本写作端点（routers/script_writing.py）用着：它读某章的
HTML 正文时要去标签。**不要连它一起删。**
"""
from __future__ import annotations

import re


def html_to_plain(html: str) -> str:
    """去除 HTML 标签，返回纯文本。"""
    text = re.sub(r"<[^>]+>", "\n", html)
    text = re.sub(r"&[a-z]+;", lambda m: {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"'}.get(m.group(0), ""), text)
    # 合并多余空行
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ─── 僵尸骨架回收（2026-09-27）───────────────────────────
# 短剧骨架生成挂在服务进程里（/outline/stream → 后台任务），进程被 kill
# （部署/重启/OOM）后收尾不会执行，ScriptOutline 行永远停在 pending+低进度，
# 前端轮询永远转圈（实测：服务重启后 60 集骨架卡 5% 不再推进）。
# generation_jobs 的启动回收（generation_job_service.reap_stale_jobs）覆盖不到
# 这张表，这里补同一语义：pending 且静默超时的骨架标记 failed，路由与任务区
# 据此如实显示「生成失败」，作者可重新生成。


def reap_stale_script_outlines(*, older_than_seconds: int = 600) -> int:
    """启动时回收僵死的短剧骨架：pending 且静默超时的标记 failed，返回条数。

    幂等：只处理 pending=True 且尚无 failed 标记的行，重复执行无副作用。
    回收失败不得阻塞启动，调用方自行兜底。
    """
    import datetime
    import json

    from app.core.database import SessionLocal
    from app.models.script_outline import ScriptOutline

    from app.utils.helpers import utc_now
    cutoff = utc_now() - datetime.timedelta(seconds=older_than_seconds)
    reaped = 0
    with SessionLocal() as db:
        rows = (
            db.query(ScriptOutline)
            .filter(
                ScriptOutline.progress < 100,
                ScriptOutline.updated_at < cutoff,
            )
            .all()
        )
        for row in rows:
            try:
                outline = json.loads(row.outline)
            except json.JSONDecodeError:
                continue
            if not isinstance(outline, dict) or not outline.get("pending") or outline.get("failed"):
                continue
            outline["failed"] = True
            outline["error"] = "服务重启导致骨架生成中断，请重新生成"
            row.outline = json.dumps(outline, ensure_ascii=False)
            reaped += 1
        db.commit()
    return reaped
