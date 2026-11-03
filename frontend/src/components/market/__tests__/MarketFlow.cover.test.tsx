import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import MarketFlow from '../MarketFlow';
import type { RankBook } from '../../../lib/api/market';

const fetchMarketRank = vi.fn();

vi.mock('../../../lib/api/market', () => ({
  fetchMarketRank: (...args: unknown[]) => fetchMarketRank(...args),
  getMarketTask: vi.fn(),
  submitMarketCandidates: vi.fn(),
  submitMarketDissect: vi.fn(),
}));
vi.mock('../../../lib/api', () => ({
  listStoryDrafts: vi.fn(), getStoryDraft: vi.fn(), saveStoryDraft: vi.fn(), applyOutline: vi.fn(),
}));
vi.mock('../../../lib/api/chapters', () => ({ genOutlineStream: vi.fn(), genMaterialsStream: vi.fn() }));
vi.mock('../../../lib/auth/authStore', () => ({
  authStore: { getState: () => ({ user: { has_active_text_endpoint: true } }) },
}));

function rankBook(rank: number, cover?: string): RankBook {
  return {
    rank, title: `书${rank}`, author: '作者', category: '都市/都市高手', category1: '都市',
    words: '10万字', heat: '1万', status: '完结', latest_chapter: '第1章',
    book_id: `10000${rank}`, intro: '', cover,
  };
}

function mount() {
  return render(<MarketFlow onOpenApiKey={vi.fn()} onNavigate={vi.fn()} onBuilt={vi.fn()} />);
}

describe('榜单封面', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it('封面加载失败时回退到首字，不留空白占位', async () => {
    fetchMarketRank.mockResolvedValue({
      label: '榜单', date: '2026-10-30',
      books: [rankBook(1, 'https://cdn.qimao.com/a.jpg'), rankBook(2, 'https://cdn.qimao.com/b.jpg')],
    });
    const { container } = mount();
    await waitFor(() => expect(container.querySelectorAll('.mk2-pod-cover img')).toHaveLength(2));

    container.querySelectorAll('.mk2-pod-cover img').forEach((img) => fireEvent.error(img));

    await waitFor(() => expect(container.querySelectorAll('.mk2-pod-cover i')).toHaveLength(2));
    expect(container.querySelector('.mk2-pod-cover i')?.textContent).toBe('都');
  });

  it('旧缓存没有封面字段时静默补抓一次实抓', async () => {
    fetchMarketRank
      .mockResolvedValueOnce({ label: '榜单', date: '2026-10-30', books: [rankBook(1), rankBook(2)] })
      .mockResolvedValueOnce({
        label: '榜单', date: '2026-10-30',
        books: [rankBook(1, 'https://cdn.qimao.com/a.jpg'), rankBook(2, 'https://cdn.qimao.com/b.jpg')],
      });
    const { container } = mount();

    await waitFor(() => expect(container.querySelectorAll('.mk2-pod-cover img')).toHaveLength(2));
    expect(fetchMarketRank.mock.calls.some((call) => call[0]?.force === true)).toBe(true);
  });

  it('切换平台时按当前平台重新请求榜单', async () => {
    fetchMarketRank.mockResolvedValue({
      label: '榜单', date: '2026-10-30',
      books: [rankBook(1, 'https://example.com/a.jpg')],
    });
    mount();
    await waitFor(() => expect(fetchMarketRank).toHaveBeenCalledWith(
      expect.objectContaining({ platform: 'qimao' }),
    ));

    fireEvent.click(screen.getByRole('tab', { name: /番茄/ }));

    await waitFor(() => expect(fetchMarketRank).toHaveBeenCalledWith(
      expect.objectContaining({ platform: 'fanqie' }),
    ));
  });

  it('点击平台分类时向后台请求对应分类榜', async () => {
    fetchMarketRank.mockResolvedValue({
      label: '番茄新书榜 · 都市高武',
      date: '2026-10-30',
      books: [rankBook(1, 'https://example.com/a.jpg')],
      categories: [
        { id: '1014', name: '都市高武' },
        { id: '257', name: '玄幻脑洞' },
      ],
      active_category: '1014',
      supports_all: false,
    });
    mount();
    await waitFor(() => expect(screen.getByRole('button', { name: '玄幻脑洞' })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: '玄幻脑洞' }));

    await waitFor(() => expect(fetchMarketRank).toHaveBeenCalledWith(
      expect.objectContaining({ category: '257' }),
    ));
  });

  it('调整 TOP 数量时保留已选分类', async () => {
    fetchMarketRank.mockResolvedValue({
      label: '番茄新书榜 · 都市高武',
      date: '2026-10-30',
      books: [rankBook(1, 'https://example.com/a.jpg')],
      categories: [
        { id: '1014', name: '都市高武' },
        { id: '257', name: '玄幻脑洞' },
      ],
      active_category: '1014',
      supports_all: false,
    });
    mount();
    await waitFor(() => expect(screen.getByRole('button', { name: '玄幻脑洞' })).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '玄幻脑洞' }));
    await waitFor(() => expect(fetchMarketRank).toHaveBeenCalledWith(
      expect.objectContaining({ category: '257' }),
    ));

    fireEvent.click(screen.getByRole('button', { name: 'TOP 10' }));

    await waitFor(() => expect(fetchMarketRank).toHaveBeenCalledWith(
      expect.objectContaining({ category: '257', top: 10 }),
    ));
  });
});
