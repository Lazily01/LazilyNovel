import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import BlueprintModal from '../BlueprintModal';
import type { Blueprint } from '../../../lib/api/blueprint';
import { getBlueprint, rollBlueprint, saveChapterStory } from '../../../lib/api/blueprint';
import { getChapterWordCount, getStoryBible } from '../../../lib/api/stories';
import { ApiError } from '../../../lib/api/client';

vi.mock('../../../lib/api/blueprint', () => ({
  getBlueprint: vi.fn(), rollBlueprint: vi.fn(), saveChapterStory: vi.fn(),
}));
vi.mock('../../../lib/api/stories', () => ({ getChapterWordCount: vi.fn(), getStoryBible: vi.fn() }));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }));

const blueprint = (version: number, chapterStory = '旧章故事'): Blueprint => ({
  version,
  length_type: 'long',
  premise: '测试主线',
  progress: { written_chapters: 0, latest_chapter: 0 },
  acts: [{
    name: '第一篇', range: [1, 1],
    volumes: [{ name: '第一卷', range: [1, 1], goal: '推进故事', climax: '卷末转折', chapters: [
      { number: 1, name: '开篇', summary: '起点', story: chapterStory },
    ] }],
  }],
});

describe('BlueprintModal single-chapter story save', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Element.prototype.scrollTo = vi.fn();
    vi.mocked(rollBlueprint).mockResolvedValue({ ok: true });
    vi.mocked(getChapterWordCount).mockResolvedValue({ word_count: 2000 });
    vi.mocked(getStoryBible).mockResolvedValue({ bible: {}, contract: {} });
  });

  it('keeps the draft on 409, refreshes the version, then saves against the new blueprint', async () => {
    vi.mocked(getBlueprint)
      .mockResolvedValueOnce({ blueprint: blueprint(1), total_words: 2000, length_type: 'long' })
      .mockResolvedValueOnce({ blueprint: blueprint(3, '别人刚改的章故事'), total_words: 2000, length_type: 'long' });
    vi.mocked(saveChapterStory)
      .mockRejectedValueOnce(new ApiError(409, 'CONFLICT', '蓝图已更新'))
      .mockResolvedValueOnce({ ok: true, version: 4 });

    render(
      <BlueprintModal open storyId={131} chapterNumber={1} onClose={vi.fn()} onOpenWorld={vi.fn()} />,
    );
    fireEvent.click(await screen.findByRole('button', { name: '更多工具' }));
    fireEvent.click(await screen.findByTitle('第1章 开篇'));
    fireEvent.click(screen.getByRole('button', { name: '改写' }));
    const editor = screen.getByRole('textbox') as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: '我的未保存草稿' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
      '大纲已更新，本次未覆盖', expect.any(Object),
    ));
    await waitFor(() => expect(getBlueprint).toHaveBeenCalledTimes(2));
    expect(editor).toHaveValue('我的未保存草稿');
    expect(saveChapterStory).toHaveBeenCalledWith(131, 1, '我的未保存草稿', 1);

    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(saveChapterStory).toHaveBeenLastCalledWith(
      131, 1, '我的未保存草稿', 3,
    ));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('本章故事已保存'));
  });
});
