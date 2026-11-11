import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import NewStoryDialog from '../NewStoryDialog';

vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));
// 访谈面板一进第 2 步就会问第一轮：这里给固定回包，别让测试真发请求。
vi.mock('../../lib/api', () => ({
  interviewTurnStream: vi.fn(async function* () {
    yield { event: 'reply', data: '先说说主角是谁？' };
    yield {
      event: 'done',
      data: JSON.stringify({
        reply: '先说说主角是谁？',
        options: [],
        bible_patch: {},
        stage: 'idea',
        missing: ['protagonist', 'motivation', 'core_conflict', 'opening_hook'],
        done: false,
      }),
    };
  }),
  parseSseError: (raw: string) => raw,
}));

describe('NewStoryDialog', () => {
  it('keeps the draft across steps and submits the selected tags as structured outline nodes', async () => {
    const user = userEvent.setup(); const onPlan = vi.fn(); const onClose = vi.fn();
    render(<NewStoryDialog open onPlan={onPlan} onClose={onClose} />);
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
    // 第 2 步不再是"左表右聊"：访谈得等标签选完、作者点过「创建并开始写作」才拉出来。
    expect(screen.getAllByText('懒懒的建书访谈').length).toBeGreaterThan(0);
    expect(document.querySelector('.popup-split')?.getAttribute('data-interview')).toBe('false');
    const panel = document.querySelector('.app-modal-panel');
    expect(panel?.classList.contains('popup-newstory')).toBe(true);
    expect(panel?.classList.contains('popup-newstory-interview')).toBe(false);
    await user.click(screen.getByRole('button', { name: '创建并开始写作' }));
    expect(onPlan).not.toHaveBeenCalled();
    // 点开始才进入展开态：外框与右栏的宽度过渡由这两个 class 驱动。
    expect(panel?.classList.contains('popup-newstory-interview')).toBe(true);
    await user.click(screen.getByRole('button', { name: '开始写作' }));
    await waitFor(() => expect(onPlan).toHaveBeenCalledOnce());
    expect(onPlan).toHaveBeenCalledWith(expect.objectContaining({
      title: '小城来信',
      genre: '悬疑',
      era: '现代',
      lengthType: 'long',
      perspective: 'third',
      audience: 'female',
      plots: ['权谋', '重生', '穿越'],
      interview: {},
    }));
    expect(onClose).toHaveBeenCalledOnce();
  });
});
