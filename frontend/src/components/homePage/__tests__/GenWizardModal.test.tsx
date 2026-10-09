import { useState } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { GenWizardModal } from '../GenWizardModal';
import { genMaterialsStream, genOutlineStream } from '../../../lib/api/chapters';
import { getGenerationJob } from '../../../lib/api/generationJobs';
import { saveStoryDraft } from '../../../lib/api/storyDrafts';
import { LS_KEYS } from '../../../lib/persist';

vi.mock('../../../lib/api/chapters', () => ({
  genMaterialsStream: vi.fn(),
  genOutlineStream: vi.fn(),
}));
vi.mock('../../../lib/api/storyDrafts', () => ({ saveStoryDraft: vi.fn() }));
vi.mock('../../../lib/api/generationJobs', () => ({ getGenerationJob: vi.fn() }));
vi.mock('sonner', () => ({
  toast: { error: vi.fn(), info: vi.fn(), success: vi.fn() },
}));

function WizardHost() {
  const [open, setOpen] = useState(true);
  return (
    <>
      <button onClick={() => setOpen(true)}>重新打开向导</button>
      {open && (
        <GenWizardModal
          open
          initialPrompt="一部悬疑长篇"
          genre="悬疑"
          audience="男频"
          length="长篇"
          onClose={() => setOpen(false)}
          onConfirm={vi.fn()}
        />
      )}
    </>
  );
}

describe('GenWizardModal background generation', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('renders choice tags without React key warnings', () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      render(<WizardHost />);
      expect(errors.mock.calls.flat().join('\n')).not.toContain('unique "key" prop');
    } finally {
      errors.mockRestore();
    }
  });

  it('does not request paid materials twice when a finished plan is reopened', async () => {
    let finishOutline!: () => void;
    const outlineGate = new Promise<void>((resolve) => {
      finishOutline = resolve;
    });
    const outline = JSON.stringify({
      title: '测试全书规划',
      style_note: '克制',
      premise: '故事前提',
      bible: { core_conflict: '核心冲突' },
      outline: [{ volume: '第一卷', chapters: [{ name: '第一章', summary: '开场' }] }],
    });
    vi.mocked(genOutlineStream).mockImplementation(() => (async function* () {
      yield { event: 'delta', data: outline.slice(0, 10) };
      await outlineGate;
      yield { event: 'delta', data: outline.slice(10) };
    })() as ReturnType<typeof genOutlineStream>);
    vi.mocked(genMaterialsStream).mockImplementation(() => (async function* () {
      yield { event: 'done', data: JSON.stringify({ dna: '角'.repeat(120), beats: '节'.repeat(120) }) };
    })() as ReturnType<typeof genMaterialsStream>);
    vi.mocked(saveStoryDraft).mockResolvedValue({
      id: 1,
      kind: 'gen_wizard',
      title: '测试全书规划',
      story_id: null,
      status: 'pending',
      created_at: '2026-09-26T00:00:00Z',
      updated_at: '2026-09-26T00:00:00Z',
    });

    render(<WizardHost />);
    fireEvent.click(screen.getByRole('button', { name: '起点' }));
    fireEvent.click(screen.getByRole('button', { name: '生成全书规划（概要+圣经+大纲）' }));
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('10字已输出'));
    fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    finishOutline();
    await waitFor(() => expect(saveStoryDraft).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: '重新打开向导' }));
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('测试全书规划'));
    await waitFor(() => expect(genMaterialsStream).toHaveBeenCalled());
    expect(genMaterialsStream).toHaveBeenCalledTimes(1);
  });

  it('restores the same market plan after reopening despite market prefill', async () => {
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '一部悬疑长篇',
      length: '长篇',
      outline: {
        title: '扫榜规划已完成',
        style_note: '克制',
        premise: '故事前提',
        bible: {},
        outline: [],
      },
    }));
    vi.mocked(genMaterialsStream).mockImplementation(() => (async function* () {
      yield { event: 'done', data: '{}' };
    })() as ReturnType<typeof genMaterialsStream>);

    render(
      <GenWizardModal
        open
        initialPrompt="一部悬疑长篇"
        genre="悬疑"
        audience="男频"
        length="长篇"
        initialExtras={{ bookTitle: '扫榜作品' }}
        marketContext="扫榜参考"
        resumeDraft
        onClose={vi.fn()}
        onConfirm={vi.fn()}
      />,
    );

    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('扫榜规划已完成'));
  });

  it('does not offer a second paid request merely because the first stream pauses', async () => {
    let release!: () => void;
    const paused = new Promise<void>((resolve) => { release = resolve; });
    const outline = JSON.stringify({
      title: '长思考后的规划', premise: '故事前提', bible: {}, outline: [],
    });
    vi.mocked(genOutlineStream).mockImplementation(() => (async function* () {
      yield { event: 'delta', data: outline.slice(0, 12) };
      await paused;
      yield { event: 'delta', data: outline.slice(12) };
    })() as ReturnType<typeof genOutlineStream>);
    vi.mocked(genMaterialsStream).mockImplementation(() => (async function* () {
      yield { event: 'done', data: '{}' };
    })() as ReturnType<typeof genMaterialsStream>);
    vi.mocked(saveStoryDraft).mockResolvedValue({
      id: 2, kind: 'gen_wizard', title: '长思考后的规划', story_id: null,
      status: 'pending', created_at: '2026-09-26T00:00:00Z', updated_at: '2026-09-26T00:00:00Z',
    });
    let now = Date.now();
    const clock = vi.spyOn(Date, 'now').mockImplementation(() => now);
    try {
      render(<WizardHost />);
      fireEvent.click(screen.getByRole('button', { name: '起点' }));
      fireEvent.click(screen.getByRole('button', { name: '生成全书规划（概要+圣经+大纲）' }));
      await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('12字已输出'));
      fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
      fireEvent.click(screen.getByRole('button', { name: '重新打开向导' }));
      await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('后台仍在生成'));
      await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('12字'), { timeout: 3000 });

      now += 21_000;
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 1700)); });
      expect(screen.queryByRole('button', { name: '立即重新生成' })).not.toBeInTheDocument();
      expect(genOutlineStream).toHaveBeenCalledTimes(1);
    } finally {
      await act(async () => { release(); });
      clock.mockRestore();
    }
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('长思考后的规划'), { timeout: 3000 });
  });

  it('offers retry only after its exact background job has failed', async () => {
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '一部悬疑长篇', length: '长篇', generating: true, chars: 55, jobId: 123,
    }));
    vi.mocked(getGenerationJob).mockResolvedValue({
      id: 123, kind: 'plan_novel', title: '一部悬疑长篇', status: 'failed',
      chars: 55, error: '上游连接断开', created_at: '2026-09-26T00:00:00Z',
    });

    render(<WizardHost />);

    await waitFor(() => expect(screen.getByRole('button', { name: '立即重新生成' })).toBeInTheDocument(), { timeout: 3000 });
    expect(getGenerationJob).toHaveBeenCalledWith(123);
    expect(genOutlineStream).not.toHaveBeenCalled();
  });

  it('surfaces regenerate failures on the result view, not just the form', async () => {
    // 结果页（已有规划）点「带着调整重新生成」失败：错误卡必须留在结果页，
    // 不能只在表单视图渲染（否则作者对着旧结果一无所知，2026-09-27 浏览器实测抓到）
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '一部悬疑长篇', length: '长篇',
      outline: { title: '已有规划', premise: '前提', bible: {}, outline: [] },
    }));
    vi.mocked(genMaterialsStream).mockImplementation(() => (async function* () {
      yield { event: 'done', data: '{}' };
    })() as ReturnType<typeof genMaterialsStream>);
    vi.mocked(genOutlineStream).mockImplementation(() => {
      throw new Error('上游连接断开');
    });

    render(<WizardHost />);
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('已有规划'));

    fireEvent.change(screen.getByPlaceholderText(/调整|女主戏份|前三章/), { target: { value: '节奏更快' } });
    fireEvent.click(screen.getByRole('button', { name: '带着调整重新生成' }));

    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('全书规划生成失败'));
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('上游连接断开'));
    expect(screen.getByRole('button', { name: '重试生成' })).toBeInTheDocument();
    // 旧结果不被清掉：失败不是丢失，作者还能看到上一版
    expect(screen.getByRole('dialog')).toHaveTextContent('已有规划');
  });
});
