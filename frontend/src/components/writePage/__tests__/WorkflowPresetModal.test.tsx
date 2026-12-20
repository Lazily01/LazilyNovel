import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { listPromptTemplates } from '../../../lib/api/promptTemplates';
import WorkflowPresetModal from '../WorkflowPresetModal';
vi.mock('../../../lib/api/promptTemplates', () => ({ listPromptTemplates: vi.fn() }));
const list = vi.mocked(listPromptTemplates);
beforeEach(() => vi.resetAllMocks());
describe('WorkflowPresetModal', () => {
  it('previews a selection and sends only on the explicit send button', async () => {
    list.mockResolvedValue([{ id: 1, name: '整理大纲', content: '请整理我的大纲', description: '整理现有内容', tags: '流程模板' }, { id: 2, name: '检查设定', content: '请检查我的设定', description: '', tags: '流程模板' }] as Awaited<ReturnType<typeof listPromptTemplates>>);
    const onPick = vi.fn(); const onClose = vi.fn();
    render(<WorkflowPresetModal onPick={onPick} onClose={onClose} />);
    await screen.findByText('请整理我的大纲');
    await userEvent.click(screen.getByRole('button', { name: '检查设定' }));
    expect(screen.getByText('请检查我的设定')).toBeInTheDocument();
    expect(onPick).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: '使用此模板并发送' }));
    expect(onPick).toHaveBeenCalledWith('请检查我的设定', '检查设定');
    expect(onClose).toHaveBeenCalledOnce();
  });
  it('distinguishes failure from an empty template list and allows retry', async () => {
    list.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce([]);
    render(<WorkflowPresetModal onPick={vi.fn()} onClose={vi.fn()} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('模板加载失败');
    expect(screen.getByRole('button', { name: '使用此模板并发送' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: '重新读取' }));
    await waitFor(() => expect(screen.getByText('还没有可用的流程模板。')).toBeInTheDocument());
  });
});
