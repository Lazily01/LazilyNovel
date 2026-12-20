import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fetchMarketBook, type BookDetail } from '../../../lib/api/market';
import BookPreviewModal from '../BookPreviewModal';
vi.mock('../../../lib/api/market', () => ({ fetchMarketBook: vi.fn() }));
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));
const book: BookDetail = { book_id: 'preview-1', title: '测试标杆书', author: '测试作者', intro: '现有缓存简介', date: '2026-09-30', chapters: [{ n: 1, title: '第一章', text: '现有缓存正文' }] };
beforeEach(() => vi.resetAllMocks());
describe('BookPreviewModal', () => {
  it('reads a cached book without refetching, keeps intro/text separate and passes the actual book onward', async () => {
    const onBenchmark = vi.fn();
    render(<BookPreviewModal bookId={book.book_id} initialBook={book} onClose={vi.fn()} onBenchmark={onBenchmark} />);
    expect(fetchMarketBook).not.toHaveBeenCalled();
    expect(screen.getByText('现有缓存简介')).toBeInTheDocument();
    expect(screen.queryByText('现有缓存正文')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '正文' }));
    expect(screen.getByText('现有缓存正文')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '设为标杆并拆解' }));
    expect(onBenchmark).toHaveBeenCalledWith(book);
  });
  it('keeps a readable cached book when fetching more chapters fails', async () => {
    vi.mocked(fetchMarketBook).mockRejectedValue(new Error('读取中断'));
    render(<BookPreviewModal bookId={book.book_id} platform="qidian" initialBook={book} onClose={vi.fn()} onBenchmark={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: '正文' }));
    await userEvent.click(screen.getByRole('button', { name: '前5章' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('读取中断');
    expect(fetchMarketBook).toHaveBeenCalledWith(book.book_id, 5, 'qidian');
    expect(screen.getByText('现有缓存正文')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重新获取' })).toBeEnabled();
  });
});
