"""Item actions do not establish sole ownership or loss of damaged objects."""
from src.extraction.context_summary_builder import ContextSummaryBuilder
from src.models.chapter_fact import ChapterFact


def test_damaged_but_still_carried_item_does_not_become_holder_none():
    facts = [ChapterFact(novel_id='qa', chapter_id=1, item_events=[
        {'item_name': '旧丹', 'item_type': '丹药', 'action': '获得', 'actor': '宁安', 'description': '从袋里取出'},
        {'item_name': '旧丹', 'item_type': '丹药', 'action': '损毁', 'actor': '宁安', 'description': '丹壳裂了，仍握在宁安手里'},
    ])]
    items = ContextSummaryBuilder()._aggregate_items(facts, facts)
    assert items['旧丹'].get('holder') != '无'
    assert '仍握在宁安手里' in str(items['旧丹'])


def test_same_named_distinct_items_keep_their_source_records_not_one_derived_holder():
    facts = [ChapterFact(novel_id='qa', chapter_id=1, item_events=[
        {'item_name': '车票', 'item_type': '凭据', 'action': '获得', 'actor': '宁安', 'description': '从排水沟找到新票'},
        {'item_name': '车票', 'item_type': '凭据', 'action': '保存', 'actor': '林悦', 'description': '旧湿票仍在家里抽屉'},
    ])]
    items = ContextSummaryBuilder()._aggregate_items(facts, facts)
    assert '新票' in str(items['车票']) and '旧湿票' in str(items['车票'])
    assert 'holder' not in items['车票']
