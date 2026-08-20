/**
 * 轻量 Markdown 渲染（向导创作材料用）：标题/列表/表格/引用。
 * 所有文本内容先转义再拼标签，无 XSS 风险。
 */
export function renderMd(text: string): string {
  const esc = (s: string) =>
    s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

  const lines = text.split('\n');
  let html = '';
  let listOpen = false;
  let i = 0;
  const closeList = () => {
    if (listOpen) {
      html += '</ul>';
      listOpen = false;
    }
  };
  while (i < lines.length) {
    const t = lines[i].trim();
    if (t.startsWith('|')) {
      closeList();
      const rows: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith('|')) rows.push(lines[i++].trim());
      const cells = (r: string) => r.slice(1, -1).split('|').map((c) => c.trim());
      const header = cells(rows[0] ?? '');
      const body = rows.slice(2);
      html +=
        '<table><thead><tr>' +
        header.map((c) => `<th>${esc(c)}</th>`).join('') +
        '</tr></thead><tbody>' +
        body
          .map((r) => '<tr>' + cells(r).map((c) => `<td>${esc(c)}</td>`).join('') + '</tr>')
          .join('') +
        '</tbody></table>';
      continue;
    }
    if (t.startsWith('### ')) { closeList(); html += `<h3>${esc(t.slice(4))}</h3>`; i++; continue; }
    if (t.startsWith('## ')) { closeList(); html += `<h2>${esc(t.slice(3))}</h2>`; i++; continue; }
    if (t.startsWith('# ')) { closeList(); html += `<h1>${esc(t.slice(2))}</h1>`; i++; continue; }
    if (t.startsWith('> ')) { closeList(); html += `<blockquote>${esc(t.slice(2))}</blockquote>`; i++; continue; }
    if (t.startsWith('- ')) {
      if (!listOpen) { html += '<ul>'; listOpen = true; }
      const item = t.slice(2);
      const m = item.match(/^(.+?[：:])\s*(.*)$/);
      html += '<li>' + (m && m[2] ? `<b>${esc(m[1])}</b>${esc(m[2])}` : esc(item)) + '</li>';
      i++;
      continue;
    }
    if (t === '') { closeList(); i++; continue; }
    closeList();
    html += `<p>${esc(t)}</p>`;
    i++;
  }
  closeList();
  return html;
}
