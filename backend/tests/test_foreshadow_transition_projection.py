"""伏笔流转展示不能与同一事实列表的保守状态相矛盾。"""

from app.services.memory_facts import _align_transition_entries_to_list


def test_first_paid_off_without_prior_written_clue_stays_pending_in_transitions():
    entries = [
        {"chapter": 2, "name": "旧票B的泥点", "status": "paid_off", "content": "月台有相似泥点"},
        {"chapter": 1, "name": "哥哥失踪之谜", "status": "pending", "content": "哥哥不知去向"},
        {"chapter": 3, "name": "哥哥失踪之谜", "status": "paid_off", "content": "亲笔信证实离站"},
    ]
    listed = [
        {"name": "旧票B的泥点", "status": "pending"},
        {"name": "哥哥失踪之谜", "status": "paid_off"},
    ]

    result = _align_transition_entries_to_list(entries, listed)

    assert [(item["name"], item["status"]) for item in result] == [
        ("旧票B的泥点", "pending"),
        ("哥哥失踪之谜", "pending"),
        ("哥哥失踪之谜", "paid_off"),
    ]
    assert entries[0]["status"] == "paid_off"  # 投影不改事实来源


def test_similar_but_distinct_ticket_name_is_not_used_to_infer_payoff():
    entries = [{"chapter": 2, "name": "新票A的泥点", "status": "paid_off", "content": "新票A"}]
    listed = [{"name": "旧票B的泥点", "status": "pending"}]

    result = _align_transition_entries_to_list(entries, listed)

    assert result[0]["status"] == "paid_off"  # 不臆测两张票是同一伏笔
