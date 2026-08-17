import time
import urllib.request

ENDPOINTS = [
    "novels/34/foreshadowing",
    "novels/34/encyclopedia/entries",
    "novels/34/encyclopedia/stats",
    "novels/34/map?chapter_start=1&chapter_end=300",
    "novels/34/analysis/latest",
]
for ep in ENDPOINTS:
    t0 = time.time()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:8000/api/analysis/{ep}", timeout=30) as r:
            r.read()
        dt = time.time() - t0
        print(f"{ep}: {dt:.2f}s")
    except Exception as e:
        print(f"{ep}: FAIL {e}")
