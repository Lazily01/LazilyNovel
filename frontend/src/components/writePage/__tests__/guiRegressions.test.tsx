import { describe, expect, it, vi } from 'vitest';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { parseIdeas } from '../../homePage/genWizard/StoryIdeaInput';
import { insertSelectionText } from '../useAICard';
import { createSmoothStreamRevealer } from '../assistant/smoothStream';

vi.mock('../editorConfig', () => ({ computeSelectionRect: vi.fn() }));

describe('写作页 GUI 回归', () => {
  it('三方向兼容编号、标题、连续行和异常的右括号', () => {
    expect(parseIdeas('1. **【守夜】**灵堂守夜。2. 【密室】暗房谜案。3. 【托孤】隐藏身世。', 3)
      .map(x => x.idea)).toEqual(['灵堂守夜。', '暗房谜案。', '隐藏身世。']);
    expect(parseIdeas('【完善】第四天收到一条密信。】', 1)[0].idea).toBe('第四天收到一条密信。');
    expect(parseIdeas('1. 第一条：他们逃走了。\n2. 第二条：他们留下了。\n3. 第三条：写信求援。', 3)).toHaveLength(3);
    expect(() => parseIdeas('【一】甲【二】乙', 3)).toThrow();
  });

  it('浏览器不派发动画帧时，流结束仍能显示完整文字', async () => {
    const raf = vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(1);
    try {
      const draw = vi.fn();
      const stream = createSmoothStreamRevealer(draw);
      stream.setTarget('一'.repeat(1100));
      await stream.finish('最终稿');
      expect(draw).toHaveBeenLastCalledWith('最终稿');
    } finally { raf.mockRestore(); }
  });

  it('只替换选择范围，段落与尖括号原样保留', () => {
    const ed = new Editor({ extensions: [StarterKit], content: '<p>甲原文乙</p>' });
    insertSelectionText(ed, 2, 4, 'A\n\nB\n<门>\nD\nE');
    expect(ed.getHTML()).toBe('<p>甲A</p><p>B</p><p>&lt;门&gt;</p><p>D</p><p>E乙</p>');
    ed.destroy();
  });

  it('插入下方不吞掉原段落', () => {
    const ed = new Editor({ extensions: [StarterKit], content: '<p>原文</p><p>后文</p>' });
    insertSelectionText(ed, 3, 3, '甲\n乙', true);
    expect(ed.getHTML()).toBe('<p>原文</p><p>甲</p><p>乙</p><p>后文</p>');
    ed.destroy();
  });
});
