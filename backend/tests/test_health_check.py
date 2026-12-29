"""作品体检报告测试：伏笔分类 / 角色消失 / 字数异常 / 章节缺口。"""
from __future__ import annotations

import sys
import types
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.services import health_check


class _FakeChapter:
    def __init__(self, number: int, title: str, content: str):
        self.chapter_number = number
        self.title = title
        self.novel_content = content


class _FakeQuery:
    """极简 query mock：只支持 filter().order_by().all()。"""

    def __init__(self, chapters: list[_FakeChapter]):
        self._rows = chapters

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDb:
    def __init__(self, chapters: list[_FakeChapter], blueprint: dict | None, word_count: int | None = None):
        self._chapters = chapters
        self._bp = blueprint
        self._wc = word_count

    def query(self, model):
        if model is health_check.Chapter:
            return _FakeQuery(self._chapters)
        return _FakeQuery([])


def _bp_with(story: str | None = None) -> dict:
    bp = {
        "length_type": "long",
        "spec": {"target_words": 2000},
        "foreshadowing": [
            {"seed": "来电者的声音与主角一模一样", "setup_chapter": 1, "payoff_chapter": 25, "status": "live"},
            {"seed": "十年前案卷里的未接来电", "setup_chapter": 5, "payoff_chapter": 10, "status": "live"},
            {"seed": "平安符里的纸条", "setup_chapter": 30, "payoff_chapter": 50, "status": "pending"},
            {"seed": "已回收的伏笔", "setup_chapter": 1, "payoff_chapter": 3, "status": "resolved"},
        ],
        "characters_state": [
            {"name": "林晚", "state": "主角"},
            {"name": "许闻声", "state": "刑警"},
            {"name": "失踪角色", "state": "配角"},
        ],
        "acts": [],
    }
    return bp


def test_foreshadowing_classification(monkeypatch):
    """伏笔四态：已收/超期未收/已埋未收/未埋。"""
    bp = _bp_with()
    db = _FakeDb([
        _FakeChapter(1, "第一章", "<p>" + "来电者的声音与主角一模一样" * 50 + "</p>"),
        _FakeChapter(2, "第二章", "<p>" + "平安符" * 50 + "</p>"),
        _FakeChapter(3, "第三章", "<p>" + "已回收" * 50 + "</p>"),
    ], bp)
    # written=3：伏笔1 setup=1<=3 已埋未收(payoff25>3)→green；伏笔2 setup5>3 未埋→blue；
    # 伏笔3 setup30>3 未埋→blue；伏笔4 resolved→green
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)
    report = health_check.build_health_report(db, 1)
    fs = {f["seed"][:4]: f for f in report["foreshadowing"]}
    assert fs["来电者的"]["level"] == "green"
    assert "超期" not in fs["来电者的"]["label"]
    assert fs["十年前案"]["level"] == "blue"
    assert fs["平安符里"]["level"] == "blue"
    assert fs["已回收的"]["level"] == "green"


def test_overdue_foreshadowing_red(monkeypatch):
    """payoff<=已写 且未收 → 红。"""
    bp = _bp_with()
    bp["foreshadowing"] = [
        {"seed": "该收没收的伏笔", "setup_chapter": 1, "payoff_chapter": 2, "status": "live"},
    ]
    db = _FakeDb([
        _FakeChapter(1, "第一章", "<p>" + "正文" * 100 + "</p>"),
        _FakeChapter(2, "第二章", "<p>" + "正文" * 100 + "</p>"),
        _FakeChapter(3, "第三章", "<p>" + "正文" * 100 + "</p>"),
    ], bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)
    report = health_check.build_health_report(db, 1)
    f = report["foreshadowing"][0]
    assert f["level"] == "red"
    assert "超期" in f["label"]


def test_character_disappearance(monkeypatch):
    """角色 gap：>=20 红、>=10 黄。"""
    bp = _bp_with()
    long_text = "正文" * 400  # 1600字 > 2000*0.5 不触发字数黄
    chapters = [_FakeChapter(n, f"第{n}章", f"<p>{long_text}</p>") for n in range(1, 31)]
    # 林晚每章都在；许闻声只在第1章；失踪角色从未出场
    chapters[0].novel_content = f"<p>{long_text} 林晚 许闻声</p>"
    for c in chapters[1:]:
        c.novel_content = f"<p>{long_text} 林晚</p>"
    db = _FakeDb(chapters, bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)
    report = health_check.build_health_report(db, 1)
    cs = {c["name"]: c for c in report["characters"]}
    assert cs["林晚"]["level"] == "green"
    assert cs["许闻声"]["gap"] == 29
    assert cs["许闻声"]["level"] == "red"
    assert cs["失踪角色"]["level"] == "red"


def test_word_count_anomalies(monkeypatch):
    """字数 <50% 黄、>200% 红。"""
    bp = _bp_with()
    chapters = [
        _FakeChapter(1, "正常", "<p>" + "字" * 2000 + "</p>"),
        _FakeChapter(2, "太短", "<p>" + "字" * 500 + "</p>"),
        _FakeChapter(3, "太长", "<p>" + "字" * 5000 + "</p>"),
    ]
    db = _FakeDb(chapters, bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)
    report = health_check.build_health_report(db, 1)
    by_num = {c["number"]: c for c in report["chapters"]}
    assert 1 not in by_num
    assert by_num[2]["level"] == "yellow"
    assert by_num[3]["level"] == "red"


def test_chapter_gaps(monkeypatch):
    """章节号不连续 → gaps。"""
    bp = _bp_with()
    chapters = [
        _FakeChapter(1, "一", "<p>" + "字" * 2000 + "</p>"),
        _FakeChapter(3, "三", "<p>" + "字" * 2000 + "</p>"),
        _FakeChapter(5, "五", "<p>" + "字" * 2000 + "</p>"),
    ]
    db = _FakeDb(chapters, bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)
    report = health_check.build_health_report(db, 1)
    assert report["gaps"] == [2, 4]
    assert report["summary"]["red"] == 2  # 两个缺口红


def test_foreshadowing_deadline_uses_latest_written_chapter_number(monkeypatch):
    """章节号有缺口时，第 3 章已写就应判定第 3 章期限已到。"""
    bp = _bp_with()
    bp["foreshadowing"] = [
        {"seed": "第三章该收的伏笔", "setup_chapter": 1, "payoff_chapter": 3, "status": "live"},
    ]
    db = _FakeDb([
        _FakeChapter(1, "第一章", "<p>开端</p>"),
        _FakeChapter(3, "第三章", "<p>故事已经写到第三章</p>"),
    ], bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)

    report = health_check.build_health_report(db, 1)

    assert report["summary"]["written"] == 2
    assert report["foreshadowing"][0]["level"] == "red"


def test_character_gap_counts_only_written_chapters_after_last_appearance(monkeypatch):
    bp = _bp_with()
    bp["characters_state"] = [{"name": "林晚"}]
    db = _FakeDb([
        _FakeChapter(1, "第一章", "<p>林晚登场</p>"),
        _FakeChapter(21, "第二十一章", "<p>其他人物</p>"),
    ], bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)

    report = health_check.build_health_report(db, 1)

    assert report["characters"][0]["gap"] == 1
    assert report["characters"][0]["level"] == "green"


def test_character_gap_still_warns_after_twenty_written_chapters_with_sparse_numbers(monkeypatch):
    bp = _bp_with()
    bp["characters_state"] = [{"name": "林晚"}]
    chapters = [_FakeChapter(5, "第五章", "<p>林晚登场</p>")]
    chapters.extend(_FakeChapter(n, f"第{n}章", "<p>其他人物</p>") for n in range(100, 120))
    db = _FakeDb(chapters, bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)

    report = health_check.build_health_report(db, 1)

    assert report["characters"][0]["gap"] == 20
    assert report["characters"][0]["level"] == "red"


def test_no_blueprint_still_works(monkeypatch):
    """无蓝图 → 不炸，返回空分区。"""
    db = _FakeDb([_FakeChapter(1, "一", "<p>正文</p>")], None)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: None)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)
    report = health_check.build_health_report(db, 1)
    assert report["foreshadowing"] == []
    assert report["characters"] == []
    assert report["summary"]["written"] == 1


def test_foreshadowing_setup_is_not_green_when_seed_text_is_missing(monkeypatch):
    """章号到了不等于埋了：正文没写出种子的关键内容，就不能报绿。"""
    bp = _bp_with()
    bp["foreshadowing"] = [{
        "seed": "女尸指甲缝里的蓝色纤维，来自赵永年黑色奔驰的脚垫",
        "setup_chapter": 1, "payoff_chapter": 5, "status": "live",
    }]
    db = _FakeDb([
        _FakeChapter(1, "第一章", "<p>女尸手里攥着身份证，指甲缝里有一线蓝色纤维。</p>"),
    ], bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)

    report = health_check.build_health_report(db, 1)

    item = report["foreshadowing"][0]
    assert item["level"] == "yellow"
    assert "未检出" in item["label"] or "部分命中" in item["label"]


def test_planned_character_missing_from_first_chapter_is_not_green(monkeypatch):
    """计划人物在第一章一次没出现：一章时就该黄，不能报「最近第0章出场」。"""
    bp = _bp_with()
    bp["characters_state"] = [{"name": "陈国栋"}, {"name": "林晓"}]
    db = _FakeDb([_FakeChapter(1, "第一章", "<p>林晓走进殡仪馆。</p>")], bp)
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)

    report = health_check.build_health_report(db, 1)

    by_name = {c["name"]: c for c in report["characters"]}
    assert by_name["林晓"]["level"] == "green"
    assert by_name["陈国栋"]["level"] == "yellow"
    assert "尚未出场" in by_name["陈国栋"]["label"]


def test_draft_is_visible_but_does_not_trigger_payoff(monkeypatch):
    bp = {"foreshadowing": [{"seed": "旧钥匙", "setup_chapter": 1, "payoff_chapter": 2}]}
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)
    db = _FakeDb([_FakeChapter(1, "开端", "<p>他拿起旧钥匙。</p>"), _FakeChapter(2, "草稿", "12312")], bp)
    report = health_check.build_health_report(db, 1)
    assert report["summary"]["written"] == 1
    assert report["drafts"][0]["evidence"][0]["context"] == "12312"
    assert report["foreshadowing"][0]["level"] == "green"
    assert report["foreshadowing"][0]["evidence"][0]["key"] == "旧钥匙"
    assert [c["number"] for c in report["chapters"]] == [1]


def test_character_evidence_distinguishes_alias_candidate_and_collision(monkeypatch):
    bp = {
        "characters_state": [{"name": n} for n in ("医生苏晴", "店主老李", "保安老李", "唐明")],
        "aliases": {"唐明": ["小唐"]},
    }
    monkeypatch.setattr(health_check.blueprint_service, "get_story_blueprint", lambda db, sid: bp)
    monkeypatch.setattr(health_check.story_service, "get_bible_word_count", lambda db, sid: None)
    db = _FakeDb([_FakeChapter(1, "一", "<p>小唐看见苏晴。老李喊住了苏晴。</p>")], bp)
    doctor, owner, guard, tang = health_check.build_health_report(db, 1)["characters"]
    assert doctor["candidate"] == "苏晴" and doctor["level"] == "yellow"
    assert doctor["last_chapter"] == 0
    assert doctor["evidence"][0]["times"] == 2
    assert not owner["evidence"] and not guard["evidence"]
    assert tang["last_chapter"] == 1 and tang["level"] == "green"
