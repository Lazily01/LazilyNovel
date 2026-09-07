"""一次性回填：正文非空但 word_count 缺失/为0 的章节，按统一口径重算。"""
from app.core.database import SessionLocal
from app.services.chapter_text import count_content_words
from shared.models.chapter import Chapter

with SessionLocal() as db:
    rows = (
        db.query(Chapter)
        .filter((Chapter.word_count.is_(None)) | (Chapter.word_count == 0))
        .all()
    )
    fixed = 0
    for ch in rows:
        content = ch.novel_content or ""
        if not content.strip():
            continue
        wc = count_content_words(content)
        if wc > 0:
            ch.word_count = wc
            fixed += 1
    db.commit()
    print(f"回填完成：{fixed} 章（共检查 {len(rows)} 章）")
