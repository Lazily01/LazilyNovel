"""故事圣经写入第 0 章时，关系类型不能臆造亲密度。"""


def test_seed_relationships_preserve_explicit_kinship_and_acquaintance():
    from src.services.graph_seed import _build_fact

    fact = _build_fact("qa-seed", {
        "protagonist": {"name": "秦岚"},
        "supporting_cast": [
            {"name": "秦川", "role": "秦岚的哥哥，失踪三年"},
            {"name": "老陈", "role": "车站检票员，哥哥的旧识"},
        ],
    })
    relations = {
        (relation.person_a, relation.person_b, relation.relation_type)
        for relation in fact.relationships
    }
    assert relations == {("秦岚", "秦川", "亲属"), ("秦川", "老陈", "旧识")}


def test_seed_relationships_do_not_flatten_romance_into_alliance():
    from src.services.graph_seed import _relation_type
    from src.services.relation_utils import classify_relation_category

    assert _relation_type("主角的恋人") == "恋人"
    assert _relation_type("暗恋主角") == "爱慕"
    assert _relation_type("主角的盟友") == "盟友"
    assert classify_relation_category("旧识") == "social"


def test_seed_does_not_attach_unnamed_relative_acquaintance_to_hero():
    from src.services.graph_seed import _build_fact

    fact = _build_fact("qa-seed", {
        "protagonist": {"name": "秦岚"},
        "supporting_cast": [{"name": "老陈", "role": "哥哥的旧识"}],
    })
    assert fact.relationships == []


def test_seed_uses_contract_ids_and_keeps_all_planned_foreshadows():
    from src.services.graph_seed import _build_fact

    contract = {
        "characters": [{
            "character_id": "char_lin",
            "name": "林策",
            "role": "protagonist",
        }],
        "foreshadowing": [
            {
                "foreshadow_id": f"fs_{i}",
                "seed": f"伏笔{i}",
                "setup_chapter": i,
                "payoff_chapter": i + 5,
                "payoff": "回收",
                "owner_character_id": "char_lin",
            }
            for i in range(1, 11)
        ],
    }
    fact = _build_fact("qa-seed", {
        "protagonist": {"name": "林策"},
        "creation_contract": contract,
    })

    assert fact.characters[0].character_id == "char_lin"
    assert len(fact.foreshadowing) == 10
    assert fact.foreshadowing[0].plan_foreshadow_id == "fs_1"
    assert fact.foreshadowing[-1].plan_foreshadow_id == "fs_10"
