/** AssistantChatPanel 拆分后的纯工具函数。 */

/** 纯文本转编辑器可识别的 HTML（按空行分段，一段一个 <p>，段内多句；转义特殊字符） */
export function textToHtml(text: string): string {
  const paras = text
    .split(/\n\s*\n/)
    .map((p) => p.replace(/\s*\n\s*/g, '').trim())
    .filter(Boolean);
  if (!paras.length) return '<p></p>';
  return paras
    .map((p) => `<p>${p.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</p>`)
    .join('');
}

/** 兑底保存前轻度清洗：去掉 Markdown 标题行（正文里出现概率极低） */
export function stripMarkdownHeadings(text: string): string {
  return text
    .split('\n')
    .filter((line) => !/^#{1,6}\s/.test(line.trim()))
    .join('\n')
    .trim();
}

/** 工具名 → 中文标签（工作过程卡片展示） */
export function toolLabel(name: string): string {
  const map: Record<string, string> = {
    search_character: '查询角色',
    search_world_state: '查询世界状态',
    search_chapter_content: '阅读章节正文',
    get_story_outline: '阅读大纲',
    plan_chapter: '规划本章节拍',
    write_chapter: '撰写章节正文',
    create_chapter: '创建新章节',
    append_to_chapter: '续写章节',
    rewrite_chapter: '重写章节',
    revise_chapter: '修订章节',
    check_chapter: '一致性自检',
    check_appeal: '商业验收',
    update_progress: '更新创作进度',
  };
  return map[name] ?? '调用工具';
}

/** 会话标题展示：最多 6 个字，超出省略号（「新对话」无辨识度，列表里靠内容标题区分）。 */
export function shortTitle(title: string, max = 6): string {
  const t = (title || '').trim();
  if (!t) return '新对话';
  return t.length > max ? `${t.slice(0, max)}…` : t;
}

export const QUOTE_PREVIEW_MAX = 80;
