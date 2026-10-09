"""One author HTML source must produce one grounding text across consumers."""
from app.services.chapter_text import html_to_text
from src.db.main_app_bridge import html_to_plain


def test_numeric_entities_are_decoded_once_after_stripping_markup():
    source = '<p>他说：&#x27;别走&#39;，&amp;lt;符号&amp;gt;。</p>'
    assert html_to_text(source) == "他说：'别走'，&lt;符号&gt;。"
    assert html_to_plain(source) == html_to_text(source)


def test_table_breaks_and_trailing_spaces_do_not_change_source_digest_by_consumer():
    source = '<table><tr><td>宁安 </td></tr><tr><td>林悦</td></tr></table>'
    assert html_to_plain(source) == html_to_text(source) == '宁安\n林悦'


def test_normalized_source_text_does_not_redefine_product_word_count():
    from shared.text_stats import count_content_words
    source = '<p>他说&#39;别走&#39;。</p>'
    assert html_to_plain(source) == "他说'别走'。"
    assert count_content_words(source) == len('他说&#39;别走&#39;。')
