import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import PostWriteInterviewModal from '../PostWriteInterviewModal';
import {
  commitPostInterview,
  draftPostInterview,
  preparePostInterview,
  savePostInterviewPreference,
  turnPostInterview,
} from '../../../lib/api/outlines';

vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));

vi.mock('../../../lib/api/outlines', () => ({
  preparePostInterview: vi.fn(),
  turnPostInterview: vi.fn(),
  draftPostInterview: vi.fn(),
  commitPostInterview: vi.fn(),
  savePostInterviewPreference: vi.fn(),
}));

const ANALYSIS = {
  written_count: 3,
  written_chars: 6200,
  latest_chapter_number: 3,
  mode: 'generate' as const,
  world_tone: '写实古装探案，无超自然能力',
  protagonist_fact: '沈砚，值夜司小吏',
  cast_facts: ['老瞎子（线人）', '白露（女大夫）'],
  hooks_and_clues: ['双鱼铜匙', '三声竹梆'],
  solid_pillars: ['人物与旧案线索很稳'],
  weakest_pillar: '第4章尚缺以弱胜强进义庄的切入手段',
  pillars_ready: false,
  chapter_summaries: [
    { chapter_number: 1, title: '第1章 铜漏停了', summary: '发现旧部腰牌' },
    { chapter_number: 2, title: '第2章 死档活名', summary: '茶寮得到女大夫消息' },
    { chapter_number: 3, title: '第3章 双鱼铜匙', summary: '药铺得铜匙遇敲竹梆' },
  ],
  drift_notes: [],
};

describe('PostWriteInterviewModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(preparePostInterview).mockResolvedValue({
      analysis: ANALYSIS,
      opening_note: '已读完前 3 章，节奏不错。',
      step_index: 0,
      total_planned_steps: 2,
      question: {
        field: 'missing_support',
        focus_label: '第4章破局切口',
        why_ask: '前三章铺垫够稳，唯独沈砚眼下身份只是小吏，第4章进义庄需要合理杠杆。',
        ask: '竹梆响起后第4章如何去义庄？',
        options: [
          { text: '翻药铺后窗甩开暗哨奔赴义庄', hint: '推力：第4章立刻交锋 · 隐患：药铺暴露' },
          { text: '故意熄灯装中计放人进来套话', hint: '推力：先抓活口 · 隐患：白露险些失联' },
        ],
      },
    });
    vi.mocked(turnPostInterview).mockResolvedValue({
      ack: '路线已锁定。',
      ready_for_draft: true,
      question: null,
      step_index: 1,
    });
    vi.mocked(draftPostInterview).mockResolvedValue({
      volume_title: '第一卷 铜漏夜行',
      full_story_note: '持双鱼铜匙夜探义庄追查旧案。',
      chapters: [
        { chapter_number: 1, title: '第1章 铜漏停了', summary: '发现旧部腰牌', status: 'written', reason: '已手写' },
        { chapter_number: 4, title: '第4章 义庄对峙', summary: '甩开暗哨进义庄遇白露', status: 'new', reason: '承接选择' },
      ],
      cast_updates: [{ name: '白露', role: '盟友', state: '同查旧案' }],
      new_foreshadowing: [],
    });
    vi.mocked(commitPostInterview).mockResolvedValue({
      story_id: 42,
      nodes: [{ id: 'n_v1', text: '第一卷 铜漏夜行', order: 0, parentId: null }],
    });
    vi.mocked(savePostInterviewPreference).mockResolvedValue({
      threshold: 5,
      dismissed_threshold: 0,
      completed: false,
    });
  });

  it('walks through prepare -> option -> draft -> commit without touching existing prose', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onCommitted = vi.fn();

    render(
      <PostWriteInterviewModal
        open
        storyId={42}
        storyTitle="长安夜"
        onClose={onClose}
        onCommitted={onCommitted}
      />,
    );

    await screen.findByText('竹梆响起后第4章如何去义庄？');
    expect(screen.getByText(/为什么先问这题/)).toBeInTheDocument();
    expect(screen.getByText(/第4章尚缺以弱胜强进义庄的切入手段/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /翻药铺后窗甩开暗哨奔赴义庄/ }));

    await screen.findByDisplayValue('第一卷 铜漏夜行');
    await user.click(screen.getByRole('button', { name: '写入大纲并继续第 4 章' }));

    await waitFor(() => expect(commitPostInterview).toHaveBeenCalledOnce());
    expect(onCommitted).toHaveBeenCalledOnce();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('supports snoozing prompt threshold from 3 chapters to 5 chapters', async () => {
    const user = userEvent.setup();
    const onSnoozeThreshold = vi.fn();
    const onClose = vi.fn();

    render(
      <PostWriteInterviewModal
        open
        storyId={42}
        storyTitle="长安夜"
        onClose={onClose}
        onSnoozeThreshold={onSnoozeThreshold}
        onCommitted={vi.fn()}
      />,
    );

    await screen.findByText('竹梆响起后第4章如何去义庄？');
    await user.click(screen.getByRole('button', { name: '写到 5 章后再定' }));

    await waitFor(() => expect(savePostInterviewPreference).toHaveBeenCalledWith(42, { threshold: 5 }));
    expect(onSnoozeThreshold).toHaveBeenCalledWith(5);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('lets author tell own plan directly or preview draft first and then revise', async () => {
    const user = userEvent.setup();

    render(
      <PostWriteInterviewModal
        open
        storyId={42}
        storyTitle="长安夜"
        onClose={vi.fn()}
        onCommitted={vi.fn()}
      />,
    );

    await screen.findByText('竹梆响起后第4章如何去义庄？');
    await user.click(screen.getByRole('tab', { name: '我直接告诉懒懒后续大纲/思路' }));
    const tellBox = screen.getByPlaceholderText(/第4章 沈砚趁夜/);
    await user.type(tellBox, '第4章沈砚先和白露在义庄对暗号联手');
    await user.click(screen.getByRole('button', { name: /按我说的直接整理大纲/ }));

    await waitFor(() =>
      expect(draftPostInterview).toHaveBeenCalledWith(
        42,
        expect.objectContaining({
          direct_plan: '第4章沈砚先和白露在义庄对暗号联手',
        }),
      ),
    );

    const revInput = await screen.findByPlaceholderText(/看完哪章不对/);
    await user.type(revInput, '把第4章白露提前亮身份');
    await user.click(screen.getByRole('button', { name: /告诉懒懒改稿/ }));

    await waitFor(() =>
      expect(draftPostInterview).toHaveBeenLastCalledWith(
        42,
        expect.objectContaining({
          revision_note: '把第4章白露提前亮身份',
          current_draft: expect.objectContaining({ volume_title: '第一卷 铜漏夜行' }),
        }),
      ),
    );
  });
});
