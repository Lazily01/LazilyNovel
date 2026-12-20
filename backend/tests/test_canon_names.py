"""设定名硬约束：角色名提取、错名检测、确定性修复。"""
from __future__ import annotations

from app.services.canon_names import canon_names, canon_prompt_block, canon_roles, role_name_mismatches
from app.services.chapter_contract import build_chapter_contract, check_contract
from app.services.chapter_repair import deterministic_canon_fix

BP = {
    "premise": "县城殡仪馆入殓师林晓，在女尸手中发现姐姐林岚失踪十年的身份证。",
    "characters_state": [
        {"name": "林晓"},
        {"name": "陈国栋"},
        {"name": "小周"},
        {"name": "赵永年"},
    ],
}


def test_role_names_are_extracted_from_premise_and_roster():
    assert canon_roles(BP) == {"姐姐": "林岚"}
    assert canon_names(BP) == ["林晓", "陈国栋", "小周", "赵永年", "林岚"]
    block = canon_prompt_block(BP)
    assert "姐姐的名字是「林岚」" in block
    assert "不得改成别的名字" in block


def test_wrong_role_name_is_detected_but_correct_name_is_not():
    roles = canon_roles(BP)
    assert role_name_mismatches("她姐姐叫顾湘。", roles)[0]["written"] == "顾湘"
    assert role_name_mismatches("姐姐林岚失踪十年。", roles) == []
    assert role_name_mismatches("姐姐的身份证在她手里。", roles) == []
    # 「是护士/老板点头」是身份/动作，不是名字；绝不能触发全局改名。
    assert role_name_mismatches("姐姐是护士，老板点头。", roles) == []


def test_professions_are_not_extracted_as_kinship_names():
    assert canon_roles({"premise": "姐姐是护士，老板点头。"}) == {}
    assert canon_roles({"premise": "姐姐叫林岚，老板是赵永年。"}) == {"姐姐": "林岚"}
    # 动作字不能粘进名字（历史 bug：林岚推开房门 → 名字被读成「林岚推」）
    assert canon_roles({"premise": "姐姐林岚推开房门。"}) == {"姐姐": "林岚"}
    assert role_name_mismatches("她姐姐顾湘推门进来。", {"姐姐": "林岚"})[0]["written"] == "顾湘"
    assert role_name_mismatches("姐姐明天回家。", {"姐姐": "林岚"}) == []


def test_contract_flags_role_rename_and_deterministic_fix_restores_canon():
    contract = build_chapter_contract(
        story_id=1, chapter_number=1, bp=BP, bible={}, story=None, target_words=2000,
    )
    body = "<p>她姐姐叫顾湘，林晓把身份证塞进兜里。</p>"
    results = check_contract(body, contract)
    failed = {r.item_id for r in results if not r.ok}
    assert any(item.startswith("canon_role_") for item in failed)

    fixed = deterministic_canon_fix(body, results, contract)
    assert fixed is not None
    fixed_body, note = fixed
    assert "顾湘" not in fixed_body
    assert "林岚" in fixed_body
    assert "顾湘" in note and "林岚" in note


def test_canon_snapshot_versions_aliases_and_chapter_visibility():
    from app.services.canon_names import build_canon_snapshot

    bp = {
        "premise": "姐姐林岚失踪十年。",
        "characters_state": [
            {"name": "林晓", "first_chapter": 1},
            {"name": "陈国栋", "first_chapter": 3},
        ],
        "aliases": {"林岚": ["岚姐"]},
    }
    first = build_canon_snapshot(bp)
    second = build_canon_snapshot(bp)
    assert first.version == second.version
    assert "陈国栋" in first.names
    assert "陈国栋" not in first.visible_names(1)
    assert "陈国栋" in first.visible_names(3)
    assert "陈国栋" not in first.prompt_block(1)
    # 别名不是错名
    assert first.validate("她姐姐叫岚姐。") == []
    assert first.validate("她姐姐叫顾湘。")[0]["written"] == "顾湘"
