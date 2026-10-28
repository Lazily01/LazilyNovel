import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import ChapterTitleBar from '../ChapterTitleBar';

function renderBar() {
  return render(
    <ChapterTitleBar
      chapterNumber={3}
      title="冷库"
      maxNumber={40}
      onTitleCommit={() => {}}
      onChapterNumberCommit={() => {}}
    />,
  );
}

describe('ChapterTitleBar', () => {
  it('只渲染章节号与标题，不再显示调用次数 / token / 费用等运行遥测', () => {
    const { container } = renderBar();

    expect(screen.getByDisplayValue('冷库')).toBeTruthy();
    const text = container.textContent ?? '';
    expect(text).not.toContain('次调用');
    expect(text).not.toContain('tok');
    expect(text).not.toContain('¥');
    expect(container.querySelector('[title*="模型耗时"]')).toBeNull();
  });
});
