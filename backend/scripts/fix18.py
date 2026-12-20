"""补写第18章（长跑阶段1收尾）。"""
import asyncio
import json
import re
import time

import httpx

BASE = "http://127.0.0.1:8000/api"
STORY_ID = 59
N = 18


async def sse_collect(client, url, payload):
    events = []
    cur_ev = None
    cur_data = []
    async with client.stream("POST", url, json=payload) as r:
        async for line in r.aiter_lines():
            if line == "":
                if cur_ev is not None:
                    events.append((cur_ev, "\n".join(cur_data)))
                cur_ev = None
                cur_data = []
            elif line.startswith("event: "):
                cur_ev = line[7:]
            elif line.startswith("data: "):
                cur_data.append(line[6:])
    if cur_ev is not None:
        events.append((cur_ev, "\n".join(cur_data)))
    return events


async def main():
    async with httpx.AsyncClient(timeout=900) as c:
        conv = (await c.post(f"{BASE}/stories/{STORY_ID}/conversations", json={})).json()
        conv_id = conv["id"]
        t0 = time.time()
        msg = (f"请写第{N}章正文：先 get_story_outline 看大纲，再 plan_chapter 规划节拍，"
               f"然后 write_chapter 写正文，写完 check_chapter 自检并报告。"
               f"这章写完后还要调 update_progress 更新创作进度账本（这是第一卷收尾章）。")
        events = await sse_collect(c, f"{BASE}/conversations/{conv_id}/messages", {"content": msg})
        plan = 0
        for ev, data in events:
            if ev == "tool":
                try:
                    td = json.loads(data)
                    print(f"  [{td.get('status')}] {td.get('name')}")
                    if td.get("name") == "plan_chapter" and td.get("status") == "done":
                        plan += 1
                except Exception:
                    pass
            elif ev == "done":
                try:
                    print("  回复:", (json.loads(data).get("message") or "")[:200])
                except Exception:
                    pass
        chs = (await c.get(f"{BASE}/stories/{STORY_ID}/chapters")).json()
        for ch in chs:
            if ch["chapter_number"] == N:
                plain = re.sub(r"<[^>]+>", "", ch.get("novel_content") or "")
                words = len(re.sub(r"\s", "", plain))
                bad = len(re.findall(r"女孩|男人|老人|年轻人", plain))
                print(f"第{N}章: {words}字 | plan成功{plan}次 | 泛称{bad} | 耗时{round(time.time()-t0,1)}s")


asyncio.run(main())
