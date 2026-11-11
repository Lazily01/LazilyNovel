import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import StoryInterviewPanel from '../StoryInterviewPanel';
import { interviewTurnStream } from '../../../lib/api';

vi.mock('../../../lib/api', () => ({
  interviewTurnStream: vi.fn(),
  parseSseError: (raw: string) => raw,
}));

const TAGS = {
  title: '夜班',
  genre: '悬疑',
  era: '现代',
  plots: ['家庭'],
  moods: ['甜宠'],
  length_type: 'long',
  perspective: 'third',
  audience: 'female',
};

describe('StoryInterviewPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('流式显示懒懒回复，四件事齐后收口并提示开始写书', async () => {
    let call = 0;
    vi.mocked(interviewTurnStream).mockImplementation(async function* () {
      call += 1;
      if (call === 1) {
        yield { event: 'reply', data: '主角是谁？' };
        yield {
          event: 'done',
          data: JSON.stringify({
            reply: '主角是谁？',
            options: [{ text: '陈默', hint: '夜班急诊科医生' }],
            stage: 'protagonist',
            bible_patch: { protagonist: '陈默' },
            missing: ['motivation', 'core_conflict', 'opening_hook'],
            done: false,
          }),
        };
        return;
      }
      yield { event: 'reply', data: '好，四件事都定了' };
      yield {
        event: 'done',
        data: JSON.stringify({
          reply: '好，四件事都定了：\n- 主角：陈默\n信息齐了，点右下角「开始写书」',
          options: [],
          stage: 'land',
          bible_patch: {
            motivation: '想证明自己还能救人',
            core_conflict: '救活的人本不该活',
            opening_hook: '值班表上名字被划掉',
          },
          missing: [],
          done: true,
        }),
      };
    });

    const onSettledChange = vi.fn();
    const onDoneChange = vi.fn();
    const user = userEvent.setup();
    render(
      <StoryInterviewPanel
        active
        tags={TAGS}
        onSettledChange={onSettledChange}
        onDoneChange={onDoneChange}
      />,
    );

    expect(await screen.findByText('主角是谁？')).toBeTruthy();
    expect(screen.getByAltText('懒懒')).toBeTruthy();
    expect(screen.getByText(/还差 3 项：动机、核心冲突、开场/)).toBeTruthy();

    await user.click(screen.getByRole('button', { name: /陈默/ }));
    await waitFor(() => expect(onDoneChange).toHaveBeenLastCalledWith(true));

    expect(screen.getByText('四件事齐了，可以开始写书。')).toBeTruthy();
    expect(document.querySelector('.iv-done')?.textContent).toContain('点右下角「开始写书」');
    expect(onSettledChange).toHaveBeenLastCalledWith(
      expect.objectContaining({
        protagonist: '陈默',
        motivation: '想证明自己还能救人',
        core_conflict: '救活的人本不该活',
        opening_hook: '值班表上名字被划掉',
      }),
    );

    const userMessage = document.querySelector('.iv-msg[data-role="user"]');
    expect(userMessage?.querySelector('.iv-avatar')).toBeNull();
    expect(userMessage?.textContent).toContain('陈默');
  });
});
