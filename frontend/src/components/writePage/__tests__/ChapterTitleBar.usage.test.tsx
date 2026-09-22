import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import ChapterTitleBar from '../ChapterTitleBar';

// 章节标题栏右侧那行小字是作者唯一能看到的成本面板：调用次数、失败次数、等待时长。
// 「为什么这章等了这么久」的答案就在这儿，所以这里锁住它显示什么、以及不显示什么。
const request = vi.fn();
vi.mock('../../../lib/api/client', () => ({ request: (...args: unknown[]) => request(...args) }));

function usage(overrides: Record<string, unknown> = {}) {
  return {
    chapter_number: 3,
    calls: 5,
    failed_calls: 2,
    tokens: 24_000,
    cost_cents: 420,
    seconds: 300,
    llm_seconds: 142.4,
    slowest_ms: 61_000,
    timed_calls: 4,
    models: ['deepseek-chat'],
    by_purpose: [
      { purpose: 'draft', calls: 3, failed: 2, tokens: 20_000 },
      { purpose: 'revise', calls: 2, failed: 0, tokens: 4_000 },
    ],
    ...overrides,
  };
}

function renderBar() {
  return render(
    <ChapterTitleBar
      storyId={1}
      chapterNumber={3}
      title="冷库"
      maxNumber={40}
      onTitleCommit={() => {}}
      onChapterNumberCommit={() => {}}
    />,
  );
}

describe('ChapterTitleBar 用量面板', () => {
  it('显示调用次数、花费、按用途拆分、等待时长与失败次数', async () => {
    request.mockResolvedValueOnce(usage());
    const { container } = renderBar();

    await waitFor(() => expect(container.textContent).toContain('5 次调用'));
    const text = container.textContent ?? '';
    expect(text).toContain('¥4.20');
    expect(text).toContain('24.0k tok');
    expect(text).toContain('写3 改2');    // 按用途拆分（写/改分开，否则看不出钱花在哪）
    expect(text).toContain('失败 2 次');
    expect(text).toContain('等 2 分');    // 142.4s → 「2 分」
  });

  it('标题提示里写清「耗时无数据」而不是假装 0', async () => {
    // 迁移前的历史行没有 duration_ms。这种时候必须说「无数据」，
    // 否则作者会以为模型只花了 0 秒 —— 那是撒谎。
    request.mockResolvedValueOnce(usage({ timed_calls: 0, llm_seconds: 0, slowest_ms: 0 }));
    const { container } = renderBar();

    await waitFor(() => expect(container.textContent).toContain('5 次调用'));
    const tip = [...container.querySelectorAll('[title]')]
      .map((el) => el.getAttribute('title') ?? '')
      .find((t) => t.includes('本章')) ?? '';
    expect(tip).toContain('模型耗时无数据');
  });

  it('没有用量记录时不占位、不显示 0 次调用', async () => {
    request.mockResolvedValueOnce(usage({ calls: 0, failed_calls: 0, by_purpose: [] }));
    const { container } = renderBar();

    await waitFor(() => expect(request).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(container.textContent).not.toContain('次调用');
    expect(container.textContent).not.toContain('失败');
  });

  it('用量接口报错时安静降级，不影响标题栏本身', async () => {
    request.mockRejectedValueOnce(new Error('500'));
    renderBar();

    await waitFor(() => expect(screen.getByDisplayValue('冷库')).toBeTruthy());
  });
});
