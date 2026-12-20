import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import NewStoryDialog from '../NewStoryDialog';

vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));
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
  it('supports instant blank creation and honest interview planning handoff', async () => {
    const user = userEvent.setup();
    const onPlan = vi.fn();
    const onDirectCreate = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();
    render(<NewStoryDialog open onPlan={onPlan} onDirectCreate={onDirectCreate} onClose={onClose} />);

    await user.click(screen.getByRole('button', { name: '下一步' }));
    expect(screen.getByRole('alert')).toHaveTextContent('先给故事起个名字');
    await user.type(screen.getByRole('textbox', { name: '故事名称：' }), '小城来信');
    await user.click(screen.getByRole('button', { name: '下一步' }));
    await user.click(screen.getByRole('button', { name: '悬疑' }));
    for (const tag of ['权谋', '重生', '穿越', '犯罪']) {
      await user.click(screen.getByRole('button', { name: tag }));
    }
    expect(screen.getByRole('button', { name: '犯罪' })).toHaveAttribute('aria-pressed', 'false');
    await user.click(screen.getByRole('button', { name: '现代' }));
    await user.click(screen.getByRole('button', { name: '上一步' }));
    expect(screen.getByRole('textbox', { name: '故事名称：' })).toHaveValue('小城来信');
    await user.click(screen.getByRole('button', { name: '下一步' }));
    expect(screen.getByRole('button', { name: '重生' })).toHaveAttribute('aria-pressed', 'true');

    // 未点「懒懒访谈打磨」前不滑出右栏；点后才展开访谈
    expect(document.querySelector('.popup-split')?.getAttribute('data-interview')).toBe('false');
    const panel = document.querySelector('.app-modal-panel');
    expect(panel?.classList.contains('popup-newstory')).toBe(true);
    expect(panel?.classList.contains('popup-newstory-interview')).toBe(false);
    await user.click(screen.getByRole('button', { name: '懒懒访谈打磨' }));
    expect(onPlan).not.toHaveBeenCalled();
    expect(panel?.classList.contains('popup-newstory-interview')).toBe(true);

    // 访谈中可直接跳去自动生成大纲（带 autoStart: true），不再重填表单
    await user.click(screen.getByRole('button', { name: '用当前设定生成规划' }));
    await waitFor(() => expect(onPlan).toHaveBeenCalledOnce());
    expect(onPlan).toHaveBeenCalledWith(expect.objectContaining({
      title: '小城来信',
      genre: '悬疑',
      era: '现代',
      lengthType: 'long',
      perspective: 'third',
      audience: 'all',
      plots: ['权谋', '重生', '穿越'],
      interview: {},
      autoStart: true,
    }));
    expect(onDirectCreate).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('creates directly without invoking the outline wizard when skipping tags or interview', async () => {
    const user = userEvent.setup();
    const onPlan = vi.fn();
    const onDirectCreate = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();
    render(<NewStoryDialog open onPlan={onPlan} onDirectCreate={onDirectCreate} onClose={onClose} />);

    await user.type(screen.getByRole('textbox', { name: '故事名称：' }), '纯手写长篇');
    await user.click(screen.getByRole('button', { name: '跳过标签，直接开写' }));

    await waitFor(() => expect(onDirectCreate).toHaveBeenCalledOnce());
    expect(onDirectCreate).toHaveBeenCalledWith(expect.objectContaining({
      title: '纯手写长篇',
      length_type: 'long',
      audience: 'all',
      perspective: 'third',
      genre: '',
      plots: [],
      defer_planning: true,
    }));
    expect(onPlan).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledOnce();
  });
});
