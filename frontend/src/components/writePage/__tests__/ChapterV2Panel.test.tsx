import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import ChapterV2Panel from '../ChapterV2Panel';
import { resetAssistantStore } from '../assistantStore';

const mockGenerateShortOutline = vi.fn();
const mockReviewChapterEvidence = vi.fn();
const mockRefineParagraph = vi.fn();
const mockStreamV2Draft = vi.fn();

vi.mock('../../../lib/api/chapterV2', async () => {
  const actual = await vi.importActual<typeof import('../../../lib/api/chapterV2')>('../../../lib/api/chapterV2');
  return {
    ...actual,
    generateShortOutline: (...args: unknown[]) => mockGenerateShortOutline(...args),
    reviewChapterEvidence: (...args: unknown[]) => mockReviewChapterEvidence(...args),
    refineParagraphForFinding: (...args: unknown[]) => mockRefineParagraph(...args),
    streamV2Draft: (...args: unknown[]) => mockStreamV2Draft(...args),
  };
});

describe('ChapterV2Panel', () => {
  beforeEach(() => {
    resetAssistantStore();
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('生成短细纲、允许编辑并切换一键直出模式', async () => {
    mockGenerateShortOutline.mockResolvedValue({
      chapter: 2,
      title: '碎表',
      has_card: true,
      upcoming_preview: '- 第3章《地下诊室》',
      items: [
        { id: 'so-1', tag: '原目标', text: '拆开怀表发现刻字' },
        { id: 'so-2', tag: '前文完成', text: '客人已离开诊所' },
      ],
    });

    render(<ChapterV2Panel mode="outline" storyId={7} chapterNumber={2} />);
    fireEvent.click(screen.getByRole('button', { name: /生成细纲/ }));

    await waitFor(() => {
      expect(screen.getByDisplayValue('拆开怀表发现刻字')).toBeInTheDocument();
    });
    expect(screen.getByText(/防剧透参考/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '一键直出' }));
    expect(screen.getByRole('button', { name: /一键直出第 2 章正文/ })).toBeInTheDocument();
  });

  it('举证审稿支持定位原文以及生成/采纳/撤回单段 Diff', async () => {
    const onLocateQuote = vi.fn();
    const onApplyParagraphDiff = vi.fn().mockReturnValue(true);

    mockReviewChapterEvidence.mockResolvedValue({
      chapter: 2,
      summary: '发现 1 处连续性冲突',
      dropped_unverified: 1,
      hygiene: [],
      findings: [
        {
          id: 'ev-1',
          category: 'continuity',
          severity: 'error',
          title: '左手伤情矛盾',
          quote: '用完好如初的左手拧开表盖',
          description: '上一章左手缠着纱布',
          suggestion: '改为右手拧开',
          verified: true,
          start: 10,
          end: 22,
        },
      ],
    });
    mockRefineParagraph.mockResolvedValue({
      paragraph_index: 1,
      start_offset: 10,
      end_offset: 30,
      quote: '用完好如初的左手拧开表盖',
      before: '林晚用完好如初的左手拧开表盖。',
      after: '林晚用右手慢慢拧开表盖。',
    });

    render(
      <ChapterV2Panel
        mode="review"
        storyId={7}
        chapterNumber={2}
        getChapterContent={() => '夜色沉重。\n\n林晚用完好如初的左手拧开表盖。\n\n手机突然震动起来。' + '补'.repeat(20)}
        onLocateQuote={onLocateQuote}
        onApplyParagraphDiff={onApplyParagraphDiff}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /开始审稿/ }));
    await waitFor(() => {
      expect(screen.getByText('左手伤情矛盾')).toBeInTheDocument();
    });
    expect(screen.getByText(/已过滤 1 条无原文依据的提示/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /定位原文/ }));
    expect(onLocateQuote).toHaveBeenCalledWith('用完好如初的左手拧开表盖');

    fireEvent.click(screen.getByRole('button', { name: /生成修改对比/ }));
    await waitFor(() => {
      expect(screen.getByText('林晚用右手慢慢拧开表盖。')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /采纳此段/ }));
    expect(onApplyParagraphDiff).toHaveBeenCalledWith('林晚用完好如初的左手拧开表盖。', '林晚用右手慢慢拧开表盖。');

    fireEvent.click(screen.getByRole('button', { name: /撤回修改/ }));
    expect(onApplyParagraphDiff).toHaveBeenLastCalledWith('林晚用右手慢慢拧开表盖。', '林晚用完好如初的左手拧开表盖。');
  });
});
