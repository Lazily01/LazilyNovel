import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import NewStoryDialog from '../NewStoryDialog';
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));
describe('NewStoryDialog', () => {
  it('keeps the draft across steps and submits the selected tags as structured outline nodes', async () => {
    const user = userEvent.setup(); const onCreate = vi.fn().mockResolvedValue(undefined); const onClose = vi.fn();
    render(<NewStoryDialog open onCreate={onCreate} onClose={onClose} />);
    await user.click(screen.getByRole('button', { name: '下一步' }));
    expect(screen.getByRole('alert')).toHaveTextContent('先给故事起个名字');
    await user.type(screen.getByRole('textbox', { name: '故事名称：' }), '小城来信');
    await user.click(screen.getByRole('button', { name: '下一步' }));
    await user.click(screen.getByRole('button', { name: '悬疑' }));
    for (const tag of ['权谋','重生','穿越','犯罪']) await user.click(screen.getByRole('button', { name: tag }));
    expect(screen.getByRole('button', { name: '犯罪' })).toHaveAttribute('aria-pressed','false');
    await user.click(screen.getByRole('button', { name: '现代' }));
    await user.click(screen.getByRole('button', { name: '上一步' }));
    expect(screen.getByRole('textbox', { name: '故事名称：' })).toHaveValue('小城来信');
    await user.click(screen.getByRole('button', { name: '下一步' }));
    expect(screen.getByRole('button', { name: '重生' })).toHaveAttribute('aria-pressed','true');
    await user.click(screen.getByRole('button', { name: '创建并开始写作' }));
    await waitFor(() => expect(onCreate).toHaveBeenCalledOnce());
    expect(onCreate).toHaveBeenCalledWith(expect.objectContaining({ title: '小城来信', genre: '悬疑', era: '现代', plots: [ { id: 'n_tag0', text: '权谋', order: 0, parentId: null }, { id: 'n_tag1', text: '重生', order: 1, parentId: null }, { id: 'n_tag2', text: '穿越', order: 2, parentId: null } ] }));
    expect(onClose).toHaveBeenCalledOnce();
  });
});
