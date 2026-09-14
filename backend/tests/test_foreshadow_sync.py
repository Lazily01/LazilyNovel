"""伏笔状态互通（图谱 ↔ 蓝图）纯函数测试。"""
from app.services.foreshadow_sync import _names_match, reconcile_with_blueprint


def test_names_match():
    """名称互相包含即匹配（去标点空白）；短串要求全等防误匹配。"""
    assert _names_match("根龙对桂花的心思", "根龙对桂花的心思尚未揭示")
    assert _names_match("许三观要娶亲！", "根龙说许三观要娶亲这事")
    assert _names_match("玉佩", "玉佩")       # 短串全等
    assert not _names_match("玉佩", "玉佩项链的来历")  # 短串不包含
    assert not _names_match("", "玉佩")
    assert not _names_match("玉佩", None)


def test_reconcile_promotes_blueprint_resolved():
    """蓝图已 resolved 的条目，图谱 pending 提升为 paid_off；其余状态不动。"""
    items = [
        {"uuid": "a", "name": "根龙对桂花的心思", "latest_status": "pending",
         "attributes": {"status": "pending"}},
        {"uuid": "b", "name": "无关伏笔", "latest_status": "pending",
         "attributes": {"status": "pending"}},
        {"uuid": "c", "name": "已收过的", "latest_status": "paid_off",
         "attributes": {"status": "paid_off"}},
    ]
    with_fakes = _with_blueprint_stub(
        [{"seed": "根龙对桂花的心思", "status": "resolved"}],
        lambda: reconcile_with_blueprint(1, items),
    )
    result = with_fakes
    assert result[0]["latest_status"] == "paid_off"
    assert result[0]["attributes"]["status"] == "paid_off"
    assert result[1]["latest_status"] == "pending"   # 蓝图没提的不动
    assert result[2]["latest_status"] == "paid_off"  # 已收的保持


def _with_blueprint_stub(entries, fn):
    """monkeypatch load_blueprint_foreshadowing，隔离 DB。"""
    import app.services.foreshadow_sync as mod

    orig = mod.load_blueprint_foreshadowing
    mod.load_blueprint_foreshadowing = lambda story_id: entries
    try:
        return fn()
    finally:
        mod.load_blueprint_foreshadowing = orig
