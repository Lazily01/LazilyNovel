"""验证「一次策划生成 + 人行一致」：建书 → 蓝图 → 写第 1 章。

2026-09-22 砍掉规划链的重复生成后，这条探针守三个命题：
1. 策划案是唯一的规划来源 —— 蓝图由它确定性派生，日志里出现「蓝图由策划案派生（零 LLM）」，
   且**不出现**「正在生成完整蓝图」（旧路径的第二次 LLM 调用）；
2. 蓝图人物名单与圣经主角同名（此前实测三个名字打架：陆沉/韩江/林深）；
3. 写出的第 1 章正文里出现规划主角名（护栏 check_chapter_names 的判据）。

走真实 HTTP 路径：/api/ai/gen-outline → /api/ai/apply-outline → 对话写第 1 章。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BASE = "http://localhost:8000"

PREMISE = {
    "prompt": "县城调解员陈默接手一桩老楼加装电梯的邻里纠纷，"
              "发现楼里住着二十年前替他父亲顶罪的人。",
    "title": "老楼春秋",
    "genre": "都市",
    "audience": "男频",
    "length": "长篇",
    "style": "短句推进，口语化，市井烟火气",
    "protagonist": "",
    "opening": "",
    "golden_finger": "听得见当事人没能说出口的那句话（只读情绪，不读事实）",
    "platform": "番茄",
    "viewpoint": "第三人称",
    "word_count": 2200,
    "total_chapters": 12,
}


def _sse_lines(resp, on_event):
    event, data_parts = None, []
    for raw in resp.iter_lines(decode_unicode=True):
        if raw is None:
            continue
        line = raw.rstrip("\r")
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_parts.append(line[5:].strip())
        elif line == "" and event is not None:
            payload = "\n".join(data_parts)
            data_parts = []
            if on_event(event, payload) is False:
                return
            event = None


def gen_outline() -> dict:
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
        raise RuntimeError(f"gen-outline 失败: {done['error'][:300]}")
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


def apply_outline(plan: dict) -> int:
    payload = {
        "title": PREMISE["title"], "style_note": PREMISE["style"],
        "premise": PREMISE["prompt"], "genre": PREMISE["genre"],
        "audience": PREMISE["audience"], "length": PREMISE["length"],
        "outline": plan.get("outline") or [],
        "bible": {**(plan.get("bible") or {}), "word_count": PREMISE["word_count"]},
        "dna": "", "beats": "",
    }
    r = requests.post(f"{BASE}/api/ai/apply-outline", json=payload, timeout=900)
    r.raise_for_status()
    return int(r.json()["story_id"])


def wait_bootstrap(story_id: int, timeout: int = 300) -> dict:
    """轮询任务中心，等 story_bootstrap 结束（成功或失败都返回）。"""
    t0 = time.time()
    last: dict = {}
    while time.time() - t0 < timeout:
        try:
            rows = requests.get(f"{BASE}/api/tasks?limit=50", timeout=20).json()
        except Exception:
            rows = {}
        items = rows.get("tasks") if isinstance(rows, dict) else rows
        for it in items or []:
            meta = it.get("metadata") or {}
            if it.get("task_type") == "story_bootstrap" and str(meta.get("story_id")) == str(story_id):
                last = it
                if it.get("status") in ("completed", "failed", "success", "error"):
                    return it
        time.sleep(5)
    return last


def write_first_chapter(story_id: int) -> dict:
    conv = requests.post(f"{BASE}/api/stories/{story_id}/conversations", json={}, timeout=60)
    conv.raise_for_status()
    conv_id = int(conv.json()["id"])
    info: dict = {"tools": [], "error": "", "elapsed_s": 0}

    def on_event(ev, data):
        try:
            d = json.loads(data) if data else {}
        except Exception:
            d = {}
        if ev == "tool" and isinstance(d, dict) and d.get("status") == "start":
            info["tools"].append(str(d.get("name") or ""))
        elif ev == "error":
            info["error"] = str(d)[:300]
        return None

    t0 = time.time()
    with requests.post(
        f"{BASE}/api/conversations/{conv_id}/messages",
        json={"content": "请写第1章正文"}, stream=True, timeout=900,
    ) as r:
        r.raise_for_status()
        _sse_lines(r, on_event)
    info["elapsed_s"] = round(time.time() - t0)
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-write", action="store_true", help="只验蓝图，不写第 1 章")
    ap.add_argument("--log", default="logs/backend.out.log", help="后端日志路径（查两次生成）")
    args = ap.parse_args()

    log_path = Path(args.log)
    log_len_before = log_path.stat().st_size if log_path.exists() else 0

    print("① 生成策划案（一句话创作的第一步）…")
    plan = gen_outline()
    bible = plan.get("bible") or {}
    vols = plan.get("outline") or []
    hero = (bible.get("protagonist") or {}).get("name") or ""
    print(f"   策划：主角={hero or '(缺)'} 卷={len(vols)} "
          f"卷目标={'有' if vols and vols[0].get('goal') else '无'} "
          f"禁止提前={len(bible.get('forbidden') or [])}条")
    assert hero, "策划案没有主角名 —— 写手只能自己编名字"
    assert vols and vols[0].get("goal"), "策划案没给卷目标（写手每章要读它）"

    print("② 建书（apply-outline）…")
    story_id = apply_outline(plan)
    print(f"   story_id={story_id}")

    print("③ 等后台补全（蓝图/卷章/图谱）…")
    task = wait_bootstrap(story_id)
    print(f"   任务状态={task.get('status')} message={task.get('message') or task.get('error') or ''}")

    bp = requests.get(f"{BASE}/api/stories/{story_id}/blueprint", timeout=60).json()
    bp = bp.get("blueprint") if isinstance(bp, dict) and "blueprint" in bp else bp
    names = [str(c.get("name") or "") for c in (bp.get("characters_state") or [])]
    acts = bp.get("acts") or []
    chapters = []
    for act in acts:
        for v in act.get("volumes") or []:
            chapters.extend(v.get("chapters") or [])
    print(f"   蓝图：人物={names} 篇={len(acts)} 章纲={len(chapters)}")

    # 日志断言：只允许一次规划生成
    tail = ""
    if log_path.exists():
        with log_path.open("r", encoding="utf-8", errors="replace") as f:
            f.seek(log_len_before)
            tail = f.read()
    derived = "蓝图由策划案派生" in tail
    second_call = "正在生成完整蓝图" in tail
    print(f"   日志：派生蓝图={'是' if derived else '否'} · 第二次蓝图生成={'有' if second_call else '无'}")

    ok = True
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        print(f"   ✗ 蓝图人物名单里有重名：{sorted(dupes)}"); ok = False
    else:
        print("   ✓ 人物名单无重名")
    if not bp.get("discipline"):
        print("   ✗ 蓝图没有创作纪律（文风一句话没进蓝图）"); ok = False
    else:
        print(f"   ✓ 创作纪律：{bp['discipline'][0][:40]}")
    if not (bp.get("spec") or {}).get("target_words"):
        print("   ✗ spec.target_words=0（每章字数没进蓝图）"); ok = False
    else:
        print(f"   ✓ 每章目标字数：{bp['spec']['target_words']}")
    if not names:
        print("   ✗ 蓝图没有人物名单（写手会自己编名字）"); ok = False
    elif names[0] != hero:
        print(f"   ✗ 蓝图主角「{names[0]}」≠ 策划主角「{hero}」"); ok = False
    else:
        print(f"   ✓ 蓝图主角与策划一致：{hero}")
    if not chapters:
        print("   ✗ 蓝图没有章纲（确定性转换没生效）"); ok = False
    else:
        print(f"   ✓ 章纲由策划案派生：{len(chapters)} 章")
    if second_call:
        print("   ✗ 日志里出现了第二次蓝图生成（重复生成没砍干净）"); ok = False
    if "命名提醒" in tail:
        for line in tail.splitlines():
            if "命名提醒" in line:
                print(f"   ! {line.strip()[:160]}")

    if not args.skip_write:
        print("④ 写第 1 章（对话 agent）…")
        info = write_first_chapter(story_id)
        print(f"   工具={info['tools']} 用时={info['elapsed_s']}s 错误={info['error'] or '无'}")
        rows = requests.get(f"{BASE}/api/stories/{story_id}/chapters", timeout=60).json()
        text = ""
        for c in rows:
            if int(c.get("chapter_number") or 0) == 1:
                text = re.sub(r"<[^>]+>", "", c.get("novel_content") or "")
        print(f"   第 1 章字数={len(text)}")
        if len(text) < 200:
            print("   ✗ 第 1 章没有正文"); ok = False
        elif hero in text:
            print(f"   ✓ 正文用的是规划主角名「{hero}」")
        else:
            print(f"   ✗ 正文里没有规划主角名「{hero}」—— 名字又分裂了"); ok = False

    print("结论：" + ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
