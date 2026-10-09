import { fireEvent, render, screen, waitFor, cleanup } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import HomeV2 from '../HomeV2';
import { toast } from 'sonner';
const mocks = vi.hoisted(() => ({
  shelf: { stories: [{ id: 1, title: '测试作品', chapter_count: 0 }], loading: false, dialogs: null, openNew: vi.fn() },
  chapters: vi.fn(), facts: vi.fn(),
}));
vi.mock('../../../../hooks/useStoryShelf', () => ({ useStoryShelf: () => mocks.shelf }));
vi.mock('../../../../lib/api', () => ({ fetchDashboardStats: () => Promise.resolve(null) }));
vi.mock('../../../../lib/api/chapters', () => ({ listChapters: mocks.chapters }));
vi.mock('../../../../lib/api/stories', () => ({ getGraphStatus: () => Promise.resolve(null), listForeshadowing: mocks.facts }));
vi.mock('../../../../lib/api/generationJobs', () => ({ listGenerationJobs: () => Promise.resolve([]) }));
vi.mock('../../../../lib/api/storyDrafts', () => ({ listStoryDrafts: () => Promise.resolve([]) }));
vi.mock('../../../../lib/api/scriptWriting', () => ({ getScriptOutline: vi.fn() }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
const props = { onSelectStory: vi.fn(), onOpenApiKey: vi.fn(), onNavigate: vi.fn() };
beforeEach(() => { localStorage.clear(); vi.clearAllMocks(); mocks.shelf.stories = [{ id: 1, title: '测试作品', chapter_count: 0 }]; mocks.chapters.mockResolvedValue([]); mocks.facts.mockResolvedValue({ foreshadowing: [] }); });
afterEach(cleanup);
it('does not invent facts, statistics, or successful generation', async () => {
  render(<HomeV2 {...props} />);
  await screen.findByText('暂无伏笔记录，分析章节后会显示在这里。');
  expect(screen.queryByText(/青铜指环|林墨|0 设定违规|2,180/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '打开写作助手' }));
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
it('keeps a loading failure distinct from no foreshadowing', async () => {
  mocks.facts.mockRejectedValue(new Error('offline'));
  render(<HomeV2 {...props} />);
  await screen.findByText('伏笔加载失败，请进入世界观重试。');
  expect(screen.queryByText('暂无伏笔记录，分析章节后会显示在这里。')).not.toBeInTheDocument();
});
