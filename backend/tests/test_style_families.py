"""声音家族数据与 24 个文风包的映射回归。"""
from app.services.style_families import family_for_pack, get_family, list_families
from app.services.writing_packs import get_pack


def test_eight_voice_families_and_vectors_are_complete():
    families = list_families()
    assert len(families) == 8
    for family in families:
        vector = family.get("voice_vector") or {}
        assert family["id"]
        assert family["name"]
        assert family["packs"]
        for key in (
            "avg_sentence_len",
            "paragraph_len_median",
            "short_para_ratio",
            "dialogue_ratio",
            "simile_per_1000",
            "body_reaction_per_1000",
        ):
            assert key in vector, (family["id"], key)


def test_all_24_packs_have_layer_and_voice_family_fields():
    ids = [
        "action-not-psych", "dual-hero-tension", "fanfic-canon", "fantasy-romance",
        "female-growth", "game-esports", "guyan-elegant", "history-scheme",
        "infinity-rules", "light-novel-heal", "literary-restraint", "period-family",
        "romance-sweet", "scifi-apocalypse", "script-strong", "suspense-mystery",
        "tomato-fast", "tomato-serial-burst", "tomato-short-hook", "transmigrate-quick",
        "urban-war-god", "wuxia-dataflow", "xianxia-classical", "xuanhuan-levelup",
    ]
    for pack_id in ids:
        pack = get_pack("styles", pack_id)
        assert pack is not None, pack_id
        assert pack.get("layer")
        assert "voice_family" in pack


def test_key_pack_mapping_and_family_lookup():
    assert get_family("hot-short-burst")["name"] == "热爽短打"
    assert family_for_pack("tomato-fast")["id"] == "hot-short-burst"
    assert family_for_pack("romance-sweet")["id"] == "sweet-romcom"
    assert family_for_pack("suspense-mystery")["id"] == "cold-restraint"
