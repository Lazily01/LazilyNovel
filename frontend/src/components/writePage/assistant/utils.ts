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

/** 判断一段模型回复是否「像小说正文」，而不是写给作者的解释/操作建议/问答说明。
 * 只作为通用 suggestSave 草稿卡的额外门槛；写作引擎显式保留的草稿不经过此过滤。 */
export function looksLikeProseDraft(text: string): boolean {
  const t = text.trim();
  if (t.length < 300) return false;
  if (/^(写入失败|抱歉|这次没有|当前我没有|我无法|很抱歉|未能完成|没有写入|本次没有)/.test(t)) return false;
  const lines = t.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  if (!lines.length) return false;
  const markdownLineRatio = lines.filter((l) => /^(?:#{1,6}\s|[-*•]\s|\d+[.、)]\s|\*\*|>)/.test(l)).length / lines.length;
  if (markdownLineRatio > 0.2) return false;
  const metaSignals = ['未落库', '没有写入', '可选的下一步', '你倾向哪种', '你倾向于哪种', '建议你可以', '本次我没有执行', '如需我继续'];
  if (metaSignals.filter((s) => t.includes(s)).length >= 1) return false;
  // 正文基本以中文叙述或对白引号组成，含连续英文代码标识（write_chapter、chapter_number 等）说明是工程说明
  if (/\b(?:write_chapter|chapter_number|tool_calls|content_version)\b/.test(t)) return false;
  return true;
}
