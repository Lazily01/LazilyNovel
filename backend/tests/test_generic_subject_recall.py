"""Lexical subject cues are proposals, never unreviewed roster additions."""
from src.extraction.participant_review import _role_subject_cues


def test_inactive_dialogue_role_is_still_a_proposal_not_a_published_person():
    lines=['住院部灯亮着，门口保安亭里的老头在看手机，没抬头。']
    cues=_role_subject_cues(lines)
    assert {'reference':'门口保安亭里的老头','source_id':'S0001'}in cues


def test_pictured_role_cue_does_not_imply_real_presence():
    cues=_role_subject_cues(['照片里的老头站在屋檐下。'])
    assert cues and cues[0]['source_id']=='S0001'
    assert 'participation'not in cues[0]


def test_cue_never_invents_a_name_from_an_occupation():
    cues=_role_subject_cues(['窗边的护士坐着。'])
    assert all(c['reference']in '窗边的护士坐着。'for c in cues)


def test_guard_arrival_and_customer_service_roles_are_literal_queries():
    cues = _role_subject_cues(['管教过来开了门。', '店员递来收据。'])
    assert {'reference': '管教', 'source_id': 'S0001'} in cues
    assert {'reference': '店员', 'source_id': 'S0002'} in cues


def test_observer_verb_is_not_part_of_the_observed_persons_name():
    cues = _role_subject_cues(['林渊听见管教过来开了门。'])
    assert {'reference': '管教', 'source_id': 'S0001'} in cues
    assert not any('听见' in c['reference'] for c in cues)
def test_passive_passenger_tilt_is_a_literal_query_not_a_proven_identity():
    from src.extraction.participant_review import _role_subject_cues

    cues = _role_subject_cues(["那乘客歪在后座上，头发全湿了。"])
    assert cues == [{"reference": "那乘客", "source_id": "S0001"}]


def test_dash_between_observer_and_seen_role_is_not_part_of_person_label():
    cues = _role_subject_cues(["他往后视镜里扫了一眼——那乘客歪在后座上。"])
    assert cues == [{"reference": "那乘客", "source_id": "S0001"}]
