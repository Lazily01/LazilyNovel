import { fireEvent, render, screen, waitFor, cleanup, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import HomeV2 from '../HomeV2';
import { toast } from 'sonner';
const mocks = vi.hoisted(() => ({
  shelf: { stories: [{ id: 1, title: '测试作品', chapter_count: 0 }], loading: false, dialogs: null, openNew: vi.fn() },
  chapters: vi.fn(), facts: vi.fn(), drafts: vi.fn(),
}));
vi.mock('../../../../hooks/useStoryShelf', () => ({ useStoryShelf: () => mocks.shelf }));
vi.mock('../../../../lib/api', () => ({ fetchDashboardStats: () => Promise.resolve(null) }));
vi.mock('../../../../lib/api/chapters', () => ({ listChapters: mocks.chapters }));
vi.mock('../../../../lib/api/stories', () => ({ getGraphStatus: () => Promise.resolve(null), listForeshadowing: mocks.facts }));
vi.mock('../../../../lib/api/generationJobs', () => ({ listGenerationJobs: () => Promise.resolve([]) }));
vi.mock('../../../../lib/api/storyDrafts', () => ({ listStoryDrafts: mocks.drafts }));
vi.mock('../../../../lib/api/scriptWriting', () => ({ getScriptOutline: vi.fn() }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
const props = { onSelectStory: vi.fn(), onOpenApiKey: vi.fn(), onNavigate: vi.fn() };
beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  mocks.shelf.stories = [{ id: 1, title: '测试作品', chapter_count: 0 }];
  mocks.chapters.mockResolvedValue([]);
  mocks.facts.mockResolvedValue({ foreshadowing: [] });
  mocks.drafts.mockResolvedValue([]);
});
afterEach(cleanup);
it('does not invent facts, statistics, or successful generation', async () => {
  render(<HomeV2 {...props} />);
  await screen.findByRole('button', {name:'进入写作页'});
  expect(screen.queryByText(/青铜指环|林墨|0 设定违规|2,180/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '进入写作页' }));
  expect(props.onSelectStory).toHaveBeenCalled(); expect(toast.info).not.toHaveBeenCalled();
});
it('never resurrects removed stories from the old cache', () => {
  localStorage.setItem('lazily_cached_stories_v2', JSON.stringify([{id: 88, title: '已删除作品'}]));
  mocks.shelf.stories = [];
  render(<HomeV2 {...props} />);
  expect(screen.queryByText('已删除作品')).not.toBeInTheDocument();
  expect(screen.getByText('第一个故事，从一个念头开始。')).toBeInTheDocument();
});
it('persists notes immediately and clearing cannot be undone by a pending timer', async () => {
  render(<HomeV2 {...props} />);
  const note = screen.getByRole('textbox', { name: '' });
  fireEvent.change(note, { target: { value: '新的便签' } });
  expect(localStorage.getItem('lazily_custom_sticky_note')).toBe('新的便签');
  fireEvent.click(screen.getByRole('button', { name: '清空' }));
  expect(localStorage.getItem('lazily_custom_sticky_note')).toBe('');
  await waitFor(() => expect(screen.getByText('已保存到本机')).toBeInTheDocument());
});
it('does not request or render the retired foreshadowing card', async () => {
  mocks.facts.mockRejectedValue(new Error('offline'));
  render(<HomeV2 {...props} />);
  await screen.findByText('创作动态与任务');
  expect(mocks.facts).not.toHaveBeenCalled();
  expect(screen.queryByText('写之前，瞄一眼')).toBeNull();
  expect(screen.queryByText('暂无伏笔记录，分析章节后会显示在这里。')).not.toBeInTheDocument();
});

it('filters activity records by pending and archived categories', async () => {
  mocks.drafts.mockResolvedValue([
    { id: 1, kind: 'gen_wizard', title: '待恢复甲', status: 'pending', story_id: null, updated_at: '2026-11-01T00:00:00Z' },
    { id: 2, kind: 'gen_wizard', title: '待恢复乙', status: 'pending', story_id: null, updated_at: '2026-11-01T00:00:00Z' },
    { id: 3, kind: 'gen_wizard', title: '已建书甲', status: 'created', story_id: 1, updated_at: '2026-11-01T00:00:00Z' },
    { id: 4, kind: 'gen_wizard', title: '已建书乙', status: 'created', story_id: 1, updated_at: '2026-11-01T00:00:00Z' },
  ]);
  render(<HomeV2 {...props} />);

  fireEvent.click(await screen.findByRole('button', { name: /全部 \(4\)/ }));
  const dialog = within(screen.getByRole('dialog'));
  fireEvent.click(dialog.getByRole('button', { name: /待恢复\s*2/ }));
  expect(dialog.getByText('《待恢复甲》')).toBeInTheDocument();
  expect(dialog.queryByText('《已建书甲》')).not.toBeInTheDocument();

  fireEvent.click(dialog.getByRole('button', { name: /已归档\s*2/ }));
  expect(dialog.getByText('《已建书甲》')).toBeInTheDocument();
  expect(dialog.queryByText('《待恢复甲》')).not.toBeInTheDocument();

  fireEvent.click(dialog.getByRole('button', { name: /已归档\s*2/ }));
  expect(dialog.getByText('《待恢复甲》')).toBeInTheDocument();
  expect(dialog.getByText('《已建书甲》')).toBeInTheDocument();
});
