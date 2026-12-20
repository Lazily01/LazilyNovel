#!/usr/bin/env python3
"""监控黄金时代重抽任务进度，完成后输出最终状态。"""
import json
import time
import urllib.request

TASK_ID = "72bc15f2-6899-4e33-bf90-32b6991cbe54"
URL = f"http://127.0.0.1:8000/api/analysis/tasks/{TASK_ID}"


def fetch():
    with urllib.request.urlopen(URL, timeout=10) as r:
        return json.loads(r.read())


last_ch = -1
while True:
    try:
        t = fetch()
    except Exception as e:
        print(f"[monitor] 查询失败: {e}")
        time.sleep(20)
        continue
    ch = t.get("current_chapter", 0)
    status = t.get("status")
    if ch != last_ch:
        print(f"[monitor] 状态={status} 当前章节={ch}/41  "
              f"失败章节={t.get('failed_chapters', [])}")
        last_ch = ch
    if status in ("completed", "failed", "cancelled"):
        print(f"[monitor] 任务结束: {status}")
        print(f"[monitor] 最终: {json.dumps(t, ensure_ascii=False)[:500]}")
        break
    time.sleep(30)
