import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { consistencyCheck } from '../../../lib/api/stories';
import ConsistencyPanel from '../ConsistencyPanel';

vi.mock('../../../lib/api/stories', () => ({
  consistencyCheck: vi.fn(),
  reviseSentence: vi.fn(),
}));

describe('ConsistencyPanel preconditions', () => {
  it('disables checks until story memory is ready', () => {
    render(
      <ConsistencyPanel
        chapterId={1}
        getChapterContent={() => '正文'.repeat(30)}
        memoryReady={false}
      />,
    );

    const button = screen.getByRole('button', { name: '检查与设定的冲突' });
    expect(button).toBeDisabled();
    expect(screen.getAllByText('请先在「设定」中同步作品记忆。')).toHaveLength(2);
    expect(consistencyCheck).not.toHaveBeenCalled();
  });

  it('disables checks for chapters shorter than the minimum length', () => {
    render(
      <ConsistencyPanel
        chapterId={1}
        getChapterContent={() => '太短'}
        memoryReady={true}
      />,
    );

    const button = screen.getByRole('button', { name: '检查与设定的冲突' });
    expect(button).toBeDisabled();
    expect(screen.getAllByText('正文至少需要 40 字，才能进行有效检查。')).toHaveLength(2);

    fireEvent.click(button);
    expect(consistencyCheck).not.toHaveBeenCalled();
  });
});
