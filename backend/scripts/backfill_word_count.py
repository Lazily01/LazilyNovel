"""一次性回填：把 word_count 缓存列按统一口径重算（含与正文对不上的存量行）。

启动自愈只补 NULL 行，修不了「非空但对不上」（正文 8 万字、word_count=45）这类
漂移，所以需要在现网手工跑一次本脚本。逻辑在 app/services/word_count_backfill。

    python -m scripts.backfill_word_count
"""
from app.core.database import SessionLocal
from app.services.word_count_backfill import backfill_word_count

with SessionLocal() as db:
    report = backfill_word_count(db)
    print(f"回填完成：{report}")
