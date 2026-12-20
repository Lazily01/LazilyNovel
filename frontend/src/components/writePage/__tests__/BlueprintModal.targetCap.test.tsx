/**
 * 蓝图弹窗「去写作页写第 N+1 章」的目标上限守卫。
 *
 * 2026-09-27 桌面验收（QA 132，spec.total_chapters=10 十章全部写完）发现：进度页
 * 仍推「去写作页写第 11 章」——把作者往超写目标的方向引。守卫规则：
 *   - spec.total_chapters 缺省（未声明目标）→ 保留按钮（不假装知道作者想写多少）；
 *   - 当前章 < 目标 → 保留；
 *   - 当前章 ≥ 目标 → 隐藏按钮，改为「已写满目标 N 章」的明示。
 *
 * 注意：弹窗内 ch 取 max(chapterNumber, progress.latest_chapter)（anchorCh），
 * 所以「写到第几章」由 progress 驱动，不是 chapterNumber 单独决定。
 */
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import BlueprintModal from '../BlueprintModal';
import type { Blueprint } from '../../../lib/api/blueprint';
import { getBlueprint, rollBlueprint } from '../../../lib/api/blueprint';
import { getChapterWordCount, getStoryBible } from '../../../lib/api/stories';

vi.mock('../../../lib/api/blueprint', () => ({
  getBlueprint: vi.fn(), rollBlueprint: vi.fn(), saveChapterStory: vi.fn(),
}));
vi.mock('../../../lib/api/stories', () => ({ getChapterWordCount: vi.fn(), getStoryBible: vi.fn() }));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }));

function blueprintWith(opts: { total?: number; planned: number; written: number }): Blueprint {
  const acts = [{
    name: '第一篇', range: [1, opts.planned] as [number, number],
    volumes: [{ name: '第一卷', range: [1, opts.planned] as [number, number], goal: '推进', climax: '收束', chapters:
      Array.from({ length: opts.planned }, (_, i) => ({ number: i + 1, name: `章名${i + 1}`, summary: `概要${i + 1}` })) }],
  }];
  return {
    version: 1, length_type: 'long',
    spec: opts.total === undefined ? undefined : { total_chapters: opts.total } as Blueprint['spec'],
    premise: '测试', acts,
    progress: { written_chapters: opts.written, latest_chapter: opts.written },
  };
}

async function openAt(chapterNumber: number, bp: Blueprint) {
  vi.mocked(getBlueprint).mockResolvedValue({ blueprint: bp, total_words: 1000, length_type: 'long' });
  render(
    <BlueprintModal
      open storyId={132} chapterNumber={chapterNumber}
      onClose={vi.fn()} onOpenWorld={vi.fn()} onGoChapter={vi.fn()}
    />,
  );
  // 等蓝图异步加载、时间线真实渲染出来
  await screen.findByTitle('第1章 章名1');
}

describe('蓝图目标写满后不再建议下一章', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Element.prototype.scrollTo = vi.fn();
    vi.mocked(rollBlueprint).mockResolvedValue({ ok: true });
    vi.mocked(getChapterWordCount).mockResolvedValue({ word_count: 1500 });
    vi.mocked(getStoryBible).mockResolvedValue({ bible: {}, contract: {} });
  });

  it('十章目标写满（QA 132 案例）：不出现「写第 11 章」，改为明示已写满', async () => {
    await openAt(10, blueprintWith({ total: 10, planned: 10, written: 10 }));
    expect(screen.queryByRole('button', { name: '去写作页写第 11 章' })).toBeNull();
    expect(screen.getByText('已写满目标 10 章，是否续写由你决定')).toBeTruthy();
  });

  it('未写满：按钮照常出现', async () => {
    await openAt(3, blueprintWith({ total: 10, planned: 10, written: 3 }));
    expect(screen.getByRole('button', { name: '去写作页写第 4 章' })).toBeTruthy();
  });

  it('未声明目标（spec 缺省）：不设上限，按钮照常出现', async () => {
    await openAt(10, blueprintWith({ planned: 10, written: 10 }));
    expect(screen.getByRole('button', { name: '去写作页写第 11 章' })).toBeTruthy();
  });
});
