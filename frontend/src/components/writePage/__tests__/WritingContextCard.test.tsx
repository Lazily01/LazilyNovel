import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import WritingContextCard from '../WritingContextCard';
import { getWritingContext, summarizeRecentChapters } from '../../../lib/api/stories';

vi.mock('../../../lib/api/stories', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/api/stories')>();
  return {
    ...actual,
    getWritingContext: vi.fn(),
    summarizeRecentChapters: vi.fn(),
  };
});

vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api')>();
  return {
    ...actual,
    listChapters: vi.fn().mockResolvedValue([
      { id: 136, chapter_number: 136 },
      { id: 137, chapter_number: 137 },
      { id: 138, chapter_number: 138 },
    ]),
  };
});

const mockedGet = vi.mocked(getWritingContext);
const mockedSummarize = vi.mocked(summarizeRecentChapters);

const ctx = {
  chapter_id: 138,
  chapter_title: '第138章 码头',
  recent_chapters: [
    { chapter_number: 137, title: '第137章 等船', word_count: 3200, summary: '' },
    { chapter_number: 136, title: '第136章 出发', word_count: 2800, summary: '' },
  ],
  current_characters: [
    { name: '林晓', summary: '' },
    { name: '陈默', summary: '' },
  ],
  pending_foreshadowing: [
    { name: '玉佩', summary: '第40章出现的玉佩', uuid: 'f1', appeared_chapter: 40, age_chapters: 98 },
  ],
};

describe('WritingContextCard', () => {
  it('collapses by default; expands to show characters and foreshadowing', async () => {
    mockedGet.mockResolvedValue(ctx);
    render(<WritingContextCard storyId={1} chapterId={138} chapterTitle="第138章 码头" />);

    await waitFor(() => {
      expect(screen.getByText('开写状态')).toBeInTheDocument();
    });
    // 折叠态：一行摘要（章节数/角色数/伏笔数），详情不可见
    expect(screen.getByText(/2章 · 2个角色 · 1个伏笔/)).toBeInTheDocument();
    expect(screen.queryByText('第137章 等船')).toBeNull();

    // 展开
    fireEvent.click(screen.getByText('开写状态'));
    expect(screen.getByText('第137章 等船')).toBeInTheDocument();
    expect(screen.getByText('林晓')).toBeInTheDocument();
    expect(screen.getByText('已隔 98 章')).toBeInTheDocument();
  });

  it('shows summarize button when summaries are missing, and fills them on click', async () => {
    mockedGet.mockResolvedValue(ctx);
    mockedSummarize.mockResolvedValue({
      summaries: [
        { chapter_number: 137, title: '第137章 等船', word_count: 3200, summary: '林晓在码头等船，陈默赶来汇合。' },
        { chapter_number: 136, title: '第136章 出发', word_count: 2800, summary: '两人从客栈出发前往码头。' },
      ],
    });
    render(<WritingContextCard storyId={1} chapterId={138} chapterTitle="第138章 码头" />);

    await waitFor(() => {
      expect(screen.getByText('开写状态')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByText('开写状态'));

    expect(screen.getByText('生成摘要')).toBeInTheDocument();
    fireEvent.click(screen.getByText('生成摘要'));

    await waitFor(() => {
      expect(screen.getByText(/林晓在码头等船/)).toBeInTheDocument();
    });
    // 摘要齐全后按钮消失
    expect(screen.queryByText('生成摘要')).toBeNull();
  });

  it('renders go-settings hint when graph is not synced', async () => {
    mockedGet.mockRejectedValue(new Error('not found'));
    render(<WritingContextCard storyId={1} chapterId={1} onGoSettings={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByText('开写状态')).toBeInTheDocument();
    });
    // 卡片默认折叠，展开后可见降级提示
    fireEvent.click(screen.getByText('开写状态'));
    expect(screen.getByText(/还没同步作品记忆/)).toBeInTheDocument();
  });
});
