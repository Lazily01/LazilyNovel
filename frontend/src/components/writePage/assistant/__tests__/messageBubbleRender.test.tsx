import { describe, expect, it } from 'vitest';
import { renderToString } from 'react-dom/server';

import MessageBubble from '../MessageBubble';
import type { ConversationMessage } from '../../../../lib/api/conversations';

const aiMsg = (content: string): ConversationMessage => ({
  id: 1,
  role: 'assistant',
  content,
  quote: null,
  created_at: '2026-01-01T00:00:00Z',
});

describe('MessageBubble RichContent 渲染', () => {
  it('CJK 标点后的粗体正常渲染（remark-cjk-friendly）', () => {
    const html = renderToString(<MessageBubble msg={aiMsg('重复：**「一口」**出现偏多')} />);
    expect(html).toContain('<strong>');
    expect(html).not.toContain('**');
  });

  it('句中【第N章】渲染为 chip，段落保持完整不被劈开', () => {
    const html = renderToString(<MessageBubble msg={aiMsg('见【第1章】描述')} />);
    expect(html).toContain('第1章');
    expect(html).toContain('title="AI 回答引用的作品出处（引用溯源）"');
    expect((html.match(/<p>/g) ?? []).length).toBe(1);
  });

  it('普通表格仍按 GFM 渲染', () => {
    const html = renderToString(
      <MessageBubble msg={aiMsg('| A | B |\n| - | - |\n| 1 | 2 |')} />,
    );
    expect(html).toContain('<table>');
  });
});
