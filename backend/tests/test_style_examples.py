"""原文范例索引完整性。"""
from app.services.style_examples import examples_for_family
from app.services.style_families import list_families


def test_every_family_has_at_least_one_reference_example():
    for family in list_families():
        examples = examples_for_family(family["id"])
        assert examples, family["id"]
        assert all(item.get("scene") and item.get("path") for item in examples)
