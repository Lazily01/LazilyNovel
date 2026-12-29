import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import TrashDialog, { isTestDraftTitle } from '../TrashDialog';
import type { Story } from '../../../lib/api';

const listTrashedStories = vi.fn();
const restoreStory = vi.fn();
const purgeStory = vi.fn();

vi.mock('../../../lib/api', () => ({
  listTrashedStories: (...args: unknown[]) => listTrashedStories(...args),
  restoreStory: (...args: unknown[]) => restoreStory(...args),
  purgeStory: (...args: unknown[]) => purgeStory(...args),
}));

const formal: Story = {
  id: 1, title: '雨夜代驾', genre: '都市悬疑', chapter_count: 10, total_words: 19637,
  deleted_at: '2026-10-31T04:43:00', created_at: '2026-10-01T00:00:00',
};
const testDraft: Story = {
  id: 2, title: '__E2E_规则博弈__', genre: '无限流', chapter_count: 3, total_words: 6500,
  deleted_at: '2026-12-09T09:43:00', created_at: '2026-12-09T00:00:00', length_type: 'script',
};

describe('TrashDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listTrashedStories.mockResolvedValue([testDraft, formal]);
  });

  it('识别测试残留前缀且不误伤正式书', () => {
    expect(isTestDraftTitle('__E2E_规则博弈__')).toBe(true);
    expect(isTestDraftTitle('【自动验收】长夜广播')).toBe(true);
    expect(isTestDraftTitle('雨夜代驾')).toBe(false);
  });

  it('open=false 不渲染也不请求；默认只展示正式作品，测试草稿折叠', async () => {
    const { rerender } = render(<TrashDialog open={false} onClose={() => {}} onRestored={() => {}} />);
    expect(screen.queryByRole('heading', { name: '回收站' })).toBeNull();
    rerender(<TrashDialog open onClose={() => {}} onRestored={() => {}} />);

    await waitFor(() => expect(screen.getByText('雨夜代驾')).toBeTruthy());
    expect(screen.queryByText('__E2E_规则博弈__')).toBeNull();

    // 切到「全部」后展开测试残留折叠组
    await userEvent.click(screen.getByRole('button', { name: /全部/ }));
    expect(screen.getByText('自动测试残留与验收草稿')).toBeTruthy();
    await userEvent.click(screen.getByText('自动测试残留与验收草稿'));
    expect(screen.getByText('__E2E_规则博弈__')).toBeTruthy();
  });

  it('永久删除需二次确认，确认后调用 purge 并移除卡片', async () => {
    purgeStory.mockResolvedValue({ ok: true, deleted_story_id: 1 });
    render(<TrashDialog open onClose={() => {}} onRestored={() => {}} />);
    await waitFor(() => expect(screen.getByText('雨夜代驾')).toBeTruthy());

    await userEvent.click(screen.getByRole('button', { name: /彻底删除/ }));
    expect(screen.getByText('永久删除后无法恢复')).toBeTruthy();
    expect(purgeStory).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole('button', { name: '确认永久删除' }));
    await waitFor(() => expect(purgeStory).toHaveBeenCalledWith(1));
    await waitFor(() => expect(screen.queryByText('雨夜代驾')).toBeNull());
  });
});
