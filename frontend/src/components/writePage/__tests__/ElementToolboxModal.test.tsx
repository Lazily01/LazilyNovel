import { describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import ElementToolboxModal from '../ElementToolboxModal';
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));
function response(text: string) {
  const body = new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode('data:' + JSON.stringify(text) + '\n')); controller.close(); } });
  return new Response(body);
}
describe('ElementToolboxModal', () => {
  it('ignores an aborted result without ending the newer request, and reports clipboard failure', async () => {
    let firstResolve!: (r: Response) => void; let secondResolve!: (r: Response) => void;
    const fetcher = vi.fn().mockReturnValueOnce(new Promise((r) => { firstResolve = r; })).mockReturnValueOnce(new Promise((r) => { secondResolve = r; }));
    vi.stubGlobal('fetch', fetcher);
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'));
    const onInsert = vi.fn();
    const view = render(<ElementToolboxModal storyHint="都市故事" onInsert={onInsert} onClose={vi.fn()} />);
    expect(fetcher).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: '开始生成' }));
    await user.click(screen.getByRole('button', { name: '人名' }));
    expect(fetcher).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: '开始生成' }));
    expect(fetcher.mock.calls[0][1].signal.aborted).toBe(true);
    await act(async () => firstResolve(response('过期的书名')));
    expect(screen.queryByText('过期的书名')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '插入输入框' })).toBeDisabled();
    expect(screen.getByText('副笔正在整理灵感…')).toBeInTheDocument();
    await act(async () => secondResolve(response('新的名字')));
    await waitFor(() => expect(screen.getByRole('button', { name: '插入输入框' })).toBeEnabled());
    expect(screen.getByText('新的名字')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '复制' }));
    expect(toast.error).toHaveBeenCalledWith('复制失败，请手动选择内容复制');
    expect(toast.success).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: '插入输入框' }));
    expect(onInsert).toHaveBeenCalledWith('新的名字');
    view.unmount(); vi.unstubAllGlobals(); vi.restoreAllMocks();
  });
});
