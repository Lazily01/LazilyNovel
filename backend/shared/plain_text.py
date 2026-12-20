"""Canonical author HTML to grounding/search text; decode entities once."""
from html import unescape
import re


def html_to_plain(html: str | None) -> str:
    if not html:
        return ''
    text = re.sub(r'</(?:p|div|h[1-6]|li|blockquote|tr)>', '\n', html, flags=re.IGNORECASE)
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'<[^>]+>', '', text)
    text = unescape(text).replace('\u00a0', ' ')
    text = re.sub(r'[ \t]+\n', '\n', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()
