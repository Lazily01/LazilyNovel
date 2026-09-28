import { useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import ChapterTitleBar from '../ChapterTitleBar';

vi.mock('../../../lib/api/client', () => ({ request: () => Promise.resolve({ calls: 0 }) }));

it('commits a changed title on blur even when the parent previews it immediately', () => {
  const onTitleCommit = vi.fn();

  function PreviewingParent() {
    const [title, setTitle] = useState('');
    return (
      <ChapterTitleBar
        storyId={127}
        chapterNumber={1}
        title={title}
        maxNumber={1}
        onTitleInput={setTitle}
        onTitleCommit={onTitleCommit}
        onChapterNumberCommit={() => {}}
      />
    );
  }

  render(<PreviewingParent />);
  const input = screen.getByPlaceholderText('请输入标题…');
  fireEvent.change(input, { target: { value: '旧车站的倒计时' } });
  fireEvent.blur(input);

  expect(onTitleCommit).toHaveBeenCalledWith('旧车站的倒计时');
});
