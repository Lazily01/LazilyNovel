"""分层抽取：只有关键章跑完整 grounding，其余章保留主抽取结果。

实测（166 第 2 章）：17 次调用 / 136s 里 134s 花在 grounding 复核，
主抽取只要约 8s。分层的目的就是把这段成本从非关键章上拿掉。
"""
from __future__ import annotations


def test_should_deep_review_rule(monkeypatch):
    import src.services.analysis_service.pipeline as pipeline

    monkeypatch.setattr(pipeline, "_GROUNDING_EVERY", 5)

    assert pipeline._should_deep_review(1, 1, 10, False) is True, "首章必须完整复核"
    assert pipeline._should_deep_review(10, 1, 10, False) is True, "末章必须完整复核"
    assert pipeline._should_deep_review(5, 1, 10, False) is True, "每 N 章一次"
    assert pipeline._should_deep_review(3, 1, 10, False) is False, "非关键章走轻量"
    assert pipeline._should_deep_review(3, 1, 10, True) is True, "force 重抽必须完整复核"


def test_chapter_fact_review_mode_defaults_to_full():
    from src.models.chapter_fact import ChapterFact

    fact = ChapterFact(chapter_id=1, novel_id="1")
    assert fact.review_mode == "full", "旧数据/默认路径不能被误判成轻量"


def test_classify_memory_reports_light_instead_of_pending():
    from app.services.memory_upgrade import classify_memory
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION

    data = {
        "memory_contract_version": MEMORY_CONTRACT_VERSION,
        "source_digest": "digest-1",
        "review_mode": "light",
        "chapter_id": 1,
        "novel_id": "1",
    }
    assert classify_memory(data, "digest-1") == "light"
