import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Chapter } from '../../lib/api';
import type { Volume } from '../../lib/api/stories';

// 「未达标标记 + 修这一章」这条链路的回归测试：
// 这两件事以前只在后端存在，作者在界面上既看不见也点不到。
const checkContracts = vi.fn();
const repairChapter = vi.fn();
vi.mock('../../lib/api/contracts', () => ({
  checkContracts: (...args: unknown[]) => checkContracts(...args),
  repairChapter: (...args: unknown[]) => repairChapter(...args),
}));

const toastSuccess = vi.fn();
const toastInfo = vi.fn();
vi.mock('sonner', () => ({
  toast: {
    success: (...args: unknown[]) => toastSuccess(...args),
    info: (...args: unknown[]) => toastInfo(...args),
    error: vi.fn(),
  },
}));

import VolumeChapterTree, { describeRepair } from '../VolumeChapterTree';

const volume: Volume = {
  id: 1,
  story_id: 7,
  volume_number: 1,
  title: '第一卷',
  created_at: '2026-09-23T00:00:00Z',
};

const chapters: Chapter[] = [
  {
    id: 11,
    story_id: 7,
    volume_id: 1,
    chapter_number: 1,
    title: '第一章 落水',
    novel_content: '正文一'.repeat(50),
    created_at: '2026-09-23T00:00:00Z',
    messages: [],
  },
  {
    id: 12,
    story_id: 7,
    volume_id: 1,
    chapter_number: 2,
    title: '第二章 上岸',
    novel_content: '正文二已达标'.repeat(50),
    created_at: '2026-09-23T00:00:00Z',
    messages: [],
  },
];

function renderTree(onChapterRepaired = vi.fn(), onPickChapter = vi.fn()) {
  render(
    <VolumeChapterTree
      storyId={7}
      volumes={[volume]}
      chapters={chapters}
      currentChapterId={11}
      onPickChapter={onPickChapter}
      onCreateVolume={vi.fn()}
      onRenameVolume={vi.fn()}
      onDeleteVolume={vi.fn()}
      onCreateChapter={vi.fn()}
      onRenameChapter={vi.fn()}
      onDeleteChapter={vi.fn()}
      onReorderVolumes={vi.fn()}
      onReorderChapters={vi.fn()}
      onChapterRepaired={onChapterRepaired}
    />,
  );
  return { onChapterRepaired, onPickChapter };
}

describe('章节目录：交付清单未达标标记', () => {
  beforeEach(() => {
    checkContracts.mockReset();
    repairChapter.mockReset();
    toastSuccess.mockReset();
    toastInfo.mockReset();
  });

  it('只给未达标的章节打标记，明细放在 title 里', async () => {
    checkContracts.mockResolvedValue([
      {
        chapter_number: 1,
        ok: false,
        failed: [
          { item_id: 'word_count', severity: 'hard', detail: '字数 1200 未达 2000' },
          { item_id: 'hook', severity: 'style', detail: '章末没有钩子' },
        ],
      },
      { chapter_number: 2, ok: true, failed: [] },
    ]);

    renderTree();

    const badge = await screen.findByText('未达标', {}, { timeout: 4000 });
    expect(badge.closest('[title]')?.getAttribute('title')).toContain('字数 1200 未达 2000');
    expect(badge.closest('[title]')?.getAttribute('title')).toContain('章末没有钩子');
    expect(screen.getAllByText('未达标')).toHaveLength(1);
  });

  it('核对失败不该惊动作者（不抛错、不弹提示）', async () => {
    checkContracts.mockRejectedValue(new Error('network down'));

    renderTree();

    await waitFor(() => expect(checkContracts).toHaveBeenCalled(), { timeout: 4000 });
    expect(screen.queryByText('未达标')).toBeNull();
  });

  it('点击章节行任意位置都能切换，不只限于标题文字', () => {
    checkContracts.mockResolvedValue([]);
    const { onPickChapter } = renderTree();

    const title = screen.getByText('第2章 上岸');
    const row = title.closest('.wp2-slip-item');
    expect(row).not.toBeNull();

    fireEvent.click(row as Element);

    expect(onPickChapter).toHaveBeenCalledWith(chapters[1]);
  });

  it('点「修这一章」：改好了才通知上层重载正文', async () => {
    checkContracts.mockResolvedValue([
      {
        chapter_number: 1,
        ok: false,
        failed: [{ item_id: 'word_count', severity: 'hard', detail: '字数不足' }],
      },
    ]);
    repairChapter.mockResolvedValue({
      ok: true,
      changed: true,
      plan_reason: 'hard-failed',
      accept_reason: 'hard-improved',
      before: { failed: [1, 2, 3], hard_failed: ['word_count'] },
      after: { failed: [], hard_failed: [] },
    });

    const { onChapterRepaired } = renderTree();
    await screen.findByText('未达标', {}, { timeout: 4000 });

    fireEvent.click(screen.getAllByTitle(/修这一章/)[0]);

    await waitFor(() => expect(repairChapter).toHaveBeenCalledWith(7, 1), { timeout: 4000 });
    expect(onChapterRepaired).toHaveBeenCalledWith(11, 1);
    expect(toastSuccess).toHaveBeenCalledWith('第 1 章已修好', {
      description: '未达标 3 → 0 项',
    });
  });

  it('没改动就不重载正文，并把原因说成人话', async () => {
    checkContracts.mockResolvedValue([
      {
        chapter_number: 1,
        ok: false,
        failed: [{ item_id: 'hook', severity: 'style', detail: '章末没有钩子' }],
      },
    ]);
    repairChapter.mockResolvedValue({
      ok: true,
      changed: false,
      plan_reason: 'no-hard-failure',
    });

    const { onChapterRepaired } = renderTree();
    await screen.findByText('未达标', {}, { timeout: 4000 });

    fireEvent.click(screen.getAllByTitle(/修这一章/)[0]);

    await waitFor(() => expect(toastInfo).toHaveBeenCalled(), { timeout: 4000 });
    expect(onChapterRepaired).not.toHaveBeenCalled();
    expect(toastInfo.mock.calls[0][1].description).toContain('不自动改写');
  });
});

describe('describeRepair 文案', () => {
  it('改好了给出前后对比', () => {
    expect(
      describeRepair({
        changed: true,
        before: { failed: [1, 2, 3, 4] },
        after: { failed: [1] },
      }),
    ).toBe('未达标 4 → 1 项（剩余的改不动：多半是字数/风格类）');
    expect(describeRepair({ changed: true, before: { failed: [1] }, after: { failed: [] } })).toBe(
      '未达标 1 → 0 项',
    );
  });

  it('没改动时每种原因都有人话解释', () => {
    for (const reason of [
      'nothing-failed',
      'no-hard-failure',
      'no-instruction',
      'revision-unchanged',
      'hard-regressed',
      'template-regressed',
      'no-improvement',
    ]) {
      const text = describeRepair({ changed: false, plan_reason: reason });
      expect(text.length).toBeGreaterThan(4);
      expect(text).not.toContain('undefined');
    }
    // 认不出的原因也有兜底，不能把内部枚举词丢给作者
    expect(describeRepair({ changed: false, plan_reason: 'brand-new-reason' })).toBe(
      '未发现需要修的地方',
    );
  });
});
