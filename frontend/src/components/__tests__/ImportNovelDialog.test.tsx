import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import ImportNovelDialog from '../ImportNovelDialog';
import { importNovelFile, importNovelText, uploadStoryCover } from '../../lib/api/stories';

vi.mock('../../lib/api/stories', () => ({
  importNovelFile: vi.fn(),
  importNovelText: vi.fn(),
  uploadStoryCover: vi.fn(),
}));

vi.mock('sonner', () => ({
  toast: {
    error: vi.fn(),
    info: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
  },
}));

describe('ImportNovelDialog', () => {
  it('keeps an empty import on the input step with a field error', () => {
    render(<ImportNovelDialog open onClose={vi.fn()} onImported={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: '核对导入信息' }));
    expect(screen.getByRole('alert')).toHaveTextContent('先粘贴正文');
    expect(screen.getByLabelText('小说文本')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.queryByRole('button', { name: '开始导入' })).not.toBeInTheDocument();
  });
  it('fills the title from the file name and uploads the selected cover', async () => {
    const imported = {
      id: 7,
      title: 'EPUB 内置书名',
      description: '',
      chapter_count: 12,
      graph_building: false,
    };
    vi.mocked(importNovelFile).mockResolvedValue(imported);
    vi.mocked(uploadStoryCover).mockResolvedValue({ cover_image: 'covers/cover.png' });
    const onImported = vi.fn();

    render(<ImportNovelDialog open onClose={vi.fn()} onImported={onImported} />);

    const ebook = new File(['fake-epub'], '星河旅人.epub', { type: 'application/epub+zip' });
    fireEvent.change(screen.getByLabelText('上传小说文件'), { target: { files: [ebook] } });
    fireEvent.click(screen.getByRole('button', { name: '核对导入信息' }));
    expect(screen.getByLabelText('标题')).toHaveValue('星河旅人');

    const cover = new File(['fake-image'], 'cover.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('上传封面图片'), { target: { files: [cover] } });
    expect(await screen.findByAltText('小说封面预览')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '开始导入' }));

    await waitFor(() => expect(uploadStoryCover).toHaveBeenCalledOnce());
    expect(importNovelFile).toHaveBeenCalledWith(
      ebook,
      expect.objectContaining({ title: '星河旅人' }),
    );
    expect(uploadStoryCover).toHaveBeenCalledWith(
      7,
      expect.stringContaining('data:image/png;base64,'),
    );
    expect(onImported).toHaveBeenCalledWith(expect.objectContaining({
      id: 7,
      title: 'EPUB 内置书名',
      cover_image: 'covers/cover.png',
    }));
  });

  it('auto-fills a pasted book title without overriding a manual edit', async () => {
    render(<ImportNovelDialog open onClose={vi.fn()} onImported={vi.fn()} />);
    const text = '《星海档案》\n作者：测试作者\n\n第一章 开端\n\n这是正文。';
    const novelText = screen.getByLabelText('小说文本');
    fireEvent.change(novelText, { target: { value: text } });
    fireEvent.click(screen.getByRole('button', { name: '核对导入信息' }));
    const titleInput = screen.getByLabelText('标题');
    await waitFor(() => expect(titleInput).toHaveValue('星海档案'));

    fireEvent.change(titleInput, { target: { value: '我的自定义书名' } });
    fireEvent.click(screen.getByRole('button', { name: '上一步' }));
    expect(screen.getByLabelText('小说文本')).toHaveValue(text);
    fireEvent.change(screen.getByLabelText('小说文本'), { target: { value: `${text}\n第二章` } });
    fireEvent.click(screen.getByRole('button', { name: '核对导入信息' }));
    expect(screen.getByLabelText('标题')).toHaveValue('我的自定义书名');
    expect(importNovelText).not.toHaveBeenCalled();
  });
});
