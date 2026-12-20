import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MemoryCorrectionEditor from '../MemoryCorrectionEditor';
import { saveMemoryCorrection } from '../../../lib/api/graph';

vi.mock('../../../lib/api/graph', async (original) => ({
  ...await original<typeof import('../../../lib/api/graph')>(), saveMemoryCorrection: vi.fn(),
}));

describe('作者勘误范围', () => {
  beforeEach(() => vi.clearAllMocks());
  const props = { storyId: 1, name: '宁安', chapterId: 30, chapterNumber: 3,
    sourceDigest: 'a'.repeat(64), onClose: vi.fn(), onSaved: vi.fn() };

  it('本章态度保存明确对象、章节与原文版本，失败时保留输入', async () => {
    vi.mocked(saveMemoryCorrection).mockRejectedValueOnce(new Error('正文已改变'));
    render(<MemoryCorrectionEditor {...props} />);
    fireEvent.change(screen.getByLabelText('纠正内容'), { target: { value: 'attitude' } });
    fireEvent.change(screen.getByLabelText('态度对象'), { target: { value: '周远' } });
    fireEvent.change(screen.getByLabelText('正确标签'), { target: { value: '善意' } });
    fireEvent.click(screen.getByRole('button', { name: '保存纠正' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('正文已改变');
    expect(screen.getByLabelText('正确标签')).toHaveValue('善意');
    expect(props.onClose).not.toHaveBeenCalled();
    expect(saveMemoryCorrection).toHaveBeenCalledWith(1, 'character', '宁安', '善意', expect.objectContaining({
      scope: 'chapter', field: 'attitude', target: '周远', chapter_id: 30, expected_source_digest: 'a'.repeat(64),
    }));
  });

  it('永久设定存为profile，不把本章情绪固定成全书当前状态', async () => {
    vi.mocked(saveMemoryCorrection).mockResolvedValue({ ok: true });
    render(<MemoryCorrectionEditor {...props} initialText="左利手" />);
    fireEvent.click(screen.getByLabelText('全书 · 永久设定'));
    fireEvent.click(screen.getByRole('button', { name: '保存纠正' }));
    await waitFor(() => expect(props.onSaved).toHaveBeenCalled());
    const options = vi.mocked(saveMemoryCorrection).mock.calls[0][4];
    expect(options).toMatchObject({ scope: 'story', field: 'profile' });
    expect(options).not.toHaveProperty('chapter_id');
    expect(options).not.toHaveProperty('expected_source_digest');
  });

  it('清除错误标签仍带本章范围，操作不删除原提取记录', async () => {
    vi.mocked(saveMemoryCorrection).mockResolvedValue({ ok: true });
    render(<MemoryCorrectionEditor {...props} />);
    fireEvent.change(screen.getByLabelText('纠正内容'), { target: { value: 'emotion' } });
    fireEvent.click(screen.getByLabelText('不采用这条自动标签'));
    fireEvent.click(screen.getByRole('button', { name: '保存纠正' }));
    await waitFor(() => expect(saveMemoryCorrection).toHaveBeenCalled());
    expect(saveMemoryCorrection).toHaveBeenCalledWith(1, 'character', '宁安', '', expect.objectContaining({
      scope: 'chapter', field: 'emotion', operation: 'clear', chapter_id: 30,
    }));
  });
});
