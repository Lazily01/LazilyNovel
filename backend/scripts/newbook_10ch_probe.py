"""「新书一条龙」十连章探针（2026-09-21/22）。

用户诉求：老书全是测试不用管，验证**新书**从建到写 10 章的真实体验。
走产品真实 HTTP 路径（向导 gen-outline → apply-outline 建书 → 对话 agent 写章），
每章记录检查点：

- 工具序列（检查/修订/重写次数是否守预算；是否出现「预算已用完」）
- 章节字数 + 漂移报告（「距距初稿累计漂移 X」是否出现在工具结果里）
- 抽取产出：该章 facts 的 characters[].appearance 是否真带处境状态
  （appearance 提示词 2026-09-21 才放宽，这是它第一次在真章上跑）
- 下一章锚点：是否出现「人物状态（正文必须延续…）」硬约束行

产出 JSON 落 analysis_engine/data/review/eval_results/newbook10_<ts>.json。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

BASE = "http://localhost:8000"
OUT_DIR = Path(__file__).resolve().parents[1] / "analysis_engine/data/review/eval_results"

# 无金手指、状态变化明确（受伤/拘押/追查）的都市悬疑——顺便测「不靠金手指写得动吗」
PREMISE = {
    "prompt": "代驾司机雨夜载了一位满身是血的乘客，乘客在江边跳车坠江，只留下一个牛皮纸袋；"
              "天亮后他发现坠江者是自己欠债的债主，而当晚监控恰好损坏，他成了唯一嫌疑人。",
    "title": "雨夜代驾",
    "genre": "都市悬疑",
    "audience": "男频",
    "length": "长篇",
    "style": "节奏紧凑、细节扎实的现实向悬疑",
    "protagonist": "江砚，28岁代驾司机，父亲重病欠债，为还债跑夜班；克制、观察力极强",
    "opening": "雨夜接单，乘客满身是血抱着牛皮纸袋；车到江边乘客跳车坠江，纸袋留在后座。"
               "天亮后江砚发现坠江者是自己的债主，警方到场，监控坏了。",
    "golden_finger": "无金手指——靠观察力和推理推进，不设超自然能力",
    "platform": "番茄",
    "viewpoint": "第三人称",
    "word_count": 2500,
    "total_chapters": 12,
}


def _sse_lines(resp, on_event):
    """逐事件读 SSE；on_event(event, data) 返回 False 可提前结束。"""
    event, data_parts = None, []
    for raw in resp.iter_lines(decode_unicode=True):
        if raw is None:
            continue
        line = raw.rstrip("\r")
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            # 保留 delta 原样：strip() 会吃掉词间空格，长 JSON 的 key 跨 chunk
            # 时可能被拼坏（2026-10-29 实测）。SSE 的 "data: " 前缀统一去掉 6 字符。
            data_parts.append(line[6:] if line.startswith("data: ") else line[5:])
        elif line == "" and event is not None:
            payload = "\n".join(data_parts)
            data_parts = []
            if on_event(event, payload) is False:
                return
            event = None


def gen_outline() -> dict:
    """向导第一步：生成卷章大纲（SSE，delta 累积成 JSON）。"""
    buf: list[str] = []
    done: dict = {}

    def on_event(ev, data):
        if ev == "delta":
            buf.append(data)
        elif ev == "error":
            done["error"] = data
        elif ev == "done":
            return False
        return None

    with requests.post(f"{BASE}/api/ai/gen-outline", json=PREMISE, stream=True, timeout=600) as r:
        r.raise_for_status()
        _sse_lines(r, on_event)
    text = "".join(buf)
    if done.get("error"):
        raise RuntimeError(f"gen-outline 失败: {done['error'][:200]}")
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


def apply_outline(outline: dict) -> tuple[int, str | None]:
    payload = {
        "title": PREMISE["title"], "style_note": PREMISE["style"], "premise": PREMISE["prompt"],
        "genre": PREMISE["genre"], "audience": PREMISE["audience"], "length": PREMISE["length"],
        "outline": outline.get("outline") or outline.get("volumes") or [],
        "bible": outline.get("bible") or {},
        "total_chapters": int(PREMISE.get("total_chapters") or 0),
        "word_count": int(PREMISE.get("word_count") or 0),
        "dna": outline.get("dna") or "", "beats": outline.get("beats") or "",
    }
    r = requests.post(f"{BASE}/api/ai/apply-outline", json=payload, timeout=900)
    r.raise_for_status()
    data = r.json()
    return int(data["story_id"]), data.get("planning_task_id")


def wait_for_bootstrap(task_id: str | None, timeout_s: int = 600) -> str:
    """等建书后台补全（材料/后续卷章）完成，避免正文先写、材料后到。"""
    if not task_id:
        return "no-task"
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = requests.get(f"{BASE}/api/tasks/{task_id}", timeout=30)
            r.raise_for_status()
            data = r.json()
            status = data.get("status")
            if status in ("completed", "failed", "cancelled"):
                print(f"[i] 建书补全 {status}: {(data.get('message') or '')[:80]}", flush=True)
                return str(status)
            print(f"[i] 建书补全中 {data.get('progress')}% {(data.get('message') or '')[:60]}", flush=True)
        except Exception as exc:  # noqa: BLE001 轮询失败继续等
            print(f"[i] 建书补全状态读取失败: {exc}", flush=True)
        time.sleep(5)
    return "timeout"


def write_chapter(conv_id: int, ch: int, log: dict, instruction: str | None = None) -> dict:
    """对话 agent 写第 ch 章（服务端 turn，接口返回后任务继续跑）。"""
    info: dict = {"chapter": ch, "tools": [], "refusals": [], "drifts": [], "chars": 0,
                  "elapsed_s": 0, "error": ""}
    t0 = time.time()
    # 消息必须像真实作者：带「自检」等字眼会触发意图闸（工具全开），
    # 那测的就不是默认路径了（2026-09-22 被自己的探针污染过一次）
    body = {
        "content": instruction or f"请调用 write_chapter 写第{ch}章并落库。",
        "request_id": str(uuid.uuid4()),
    }

    r = requests.post(f"{BASE}/api/conversations/{conv_id}/turns", json=body, timeout=60)
    r.raise_for_status()
    turn = r.json()
    turn_id = int(turn["id"])
    data = turn
    deadline = t0 + 2400
    while time.time() < deadline:
        if data.get("status") in ("succeeded", "failed", "cancelled", "interrupted"):
            break
        time.sleep(3)
        resp = requests.get(f"{BASE}/api/conversation-turns/{turn_id}", timeout=30)
        resp.raise_for_status()
        data = resp.json()
    for ev in data.get("tool_events") or []:
        if ev.get("status") != "start":
            continue
        name = str(ev.get("name") or "")
        info["tools"].append(name)
        msg = str(ev.get("message") or "")
        if "预算已用完" in msg:
            info["refusals"].append(f"{name}: {msg[:80]}")
    info["status"] = data.get("status")
    if data.get("status") != "succeeded":
        info["error"] = str(data.get("error") or data.get("reply") or "")[:200]
    info["elapsed_s"] = round(time.time() - t0, 1)
    return info


def db_checks(story_id: int, ch: int) -> dict:
    """写后核查：字数 + 抽取的 appearance（处境状态）+ 下一章锚点状态行。"""
    import app.models.manga  # noqa: F401 注册 SQLAlchemy 关系
    from app.core.database import SessionLocal
    from shared.models.chapter import Chapter

    out: dict = {}
    import time as _t

    def _chars() -> tuple[int, str]:
        with SessionLocal() as db:
            c = (db.query(Chapter)
                 .filter(Chapter.story_id == story_id, Chapter.chapter_number == ch).first())
            if not c:
                return 0, ""
            return len(re.sub(r"<[^>]+>", "", c.novel_content or "")), c.title or ""

    n, title = _chars()
    if n == 0:            # 落库有延迟：等一拍再读一次，避免把已成章记成 0 字
        _t.sleep(8)
        n, title = _chars()
    out["chapter_chars"] = n
    out["title"] = title

    async def _async_checks():
        from app.services.memory_facts import get_character_conditions
        conds = await get_character_conditions(story_id, None, ch)
        return conds

    import asyncio

    try:
        conds = asyncio.run(_async_checks())
        out["conditions_after"] = [
            {"name": c["name"], "chapter": c["chapter"], "cond": c["condition"][:50]}
            for c in conds[:6]
        ]
    except Exception as exc:
        out["conditions_after"] = [{"error": str(exc)[:120]}]
    return out


def anchor_check(story_id: int, next_ch: int) -> list[str]:
    """下一章生产锚点里的人物状态硬约束行。"""
    import asyncio
    from scripts.ab_memory_chapter import _ctx, _load_chapter_context

    async def _run():
        info = await _load_chapter_context(_ctx(story_id), next_ch)
        text = info.get("anchors") or ""
        return [ln.strip() for ln in text.splitlines() if "截至第" in ln]

    try:
        return asyncio.run(_run())[:6]
    except Exception as exc:
        return [f"锚点构建失败: {exc}"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--chapters", type=int, default=10)
    ap.add_argument("--start-chapter", type=int, default=1)
    ap.add_argument("--story-id", type=int, default=0, help="复用已有书（跳过建书）")
    ap.add_argument("--outline-file", default="", help="复用已生成的大纲 JSON（省一次 4 分钟生成）")
    args = ap.parse_args()

    report: dict = {"ts": int(time.time()), "premise": PREMISE, "chapters": []}
    story_id = args.story_id
    if not story_id:
        outline_path = Path(args.outline_file) if args.outline_file else None
        if outline_path and outline_path.exists():
            outline = json.loads(outline_path.read_text(encoding="utf-8"))
            print(f"[i] 复用大纲 {outline_path}", flush=True)
        else:
            print("[i] 向导第一步：生成大纲（首字可能要等 3~5 分钟，属已知现象）…", flush=True)
            outline = gen_outline()
            cached = OUT_DIR / f"newbook10_outline_{int(time.time())}.json"
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            cached.write_text(json.dumps(outline, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"[i] 大纲已存 {cached}（重试可 --outline-file 复用）", flush=True)
        n_ch = sum(len(v.get("chapters") or []) for v in (outline.get("outline") or []))
        print(f"[i] 大纲 {n_ch} 章；建书中…", flush=True)
        story_id, planning_task_id = apply_outline(outline)
        report["outline_chapters"] = n_ch
        print(f"[i] 新书 story_id={story_id}；等后台补全…", flush=True)
        report["bootstrap"] = wait_for_bootstrap(planning_task_id)
    report["story_id"] = story_id

    r = requests.post(f"{BASE}/api/stories/{story_id}/conversations",
                      json={"title": "十连章探针"}, timeout=60)
    r.raise_for_status()
    conv_id = int(r.json()["id"])
    report["conversation_id"] = conv_id
    print(f"[i] 对话 id={conv_id}", flush=True)

    for ch in range(args.start_chapter, args.chapters + 1):
        print(f"\n===== 写第 {ch} 章 =====", flush=True)
        info = write_chapter(conv_id, ch, report)
        info.update(db_checks(story_id, ch))
        if info.get("chapter_chars", 0) == 0 and info.get("status") == "succeeded":
            # 模型偶发把整章写在回复里而不是调 write_chapter；真实作者会补一句
            # 「写到章节里」。记录第一次失败，再给一次明确落库指令。
            print("[i] 检测到章节未落库，补一次明确写章指令…", flush=True)
            first = dict(info)
            retry = write_chapter(
                conv_id, ch, report,
                instruction=f"请调用 write_chapter 写第{ch}章并落库，不要把正文只写在回复里。",
            )
            retry.update(db_checks(story_id, ch))
            info = retry
            info["first_attempt"] = first
        nxt = anchor_check(story_id, ch + 1)
        info["next_anchor_state_lines"] = nxt
        report["chapters"].append(info)
        tools = info["tools"]
        print(f"[i] 工具 {len(tools)} 次: {', '.join(tools) or '无'}", flush=True)
        print(f"[i] 字数 {info.get('chapter_chars')} / 耗时 {info['elapsed_s']}s / "
              f"拒绝 {len(info['refusals'])}", flush=True)
        for c in info.get("conditions_after") or []:
            print(f"    状态: {c.get('name')} (第{c.get('chapter')}章) {c.get('cond','')[:40]}", flush=True)
        print(f"    下一章锚点状态行 {len(nxt)} 条", flush=True)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out = OUT_DIR / f"newbook10_{report['ts']}.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n[i] 全部完成，报告 {OUT_DIR}/newbook10_{report['ts']}.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
