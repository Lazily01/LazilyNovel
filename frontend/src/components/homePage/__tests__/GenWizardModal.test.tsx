import { useState, type ComponentProps } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { GenWizardModal } from '../GenWizardModal';
import { genMaterialsStream, genOutlineStream } from '../../../lib/api/chapters';
import { getGenerationJob } from '../../../lib/api/generationJobs';
import { saveStoryDraft } from '../../../lib/api/storyDrafts';
import { listWritingPacks } from '../../../lib/api/writingPacks';
import { LS_KEYS } from '../../../lib/persist';

vi.mock('../../../lib/api/chapters', () => ({
  genMaterialsStream: vi.fn(),
  genOutlineStream: vi.fn(),
}));
vi.mock('../../../lib/api/storyDrafts', () => ({ saveStoryDraft: vi.fn() }));
vi.mock('../../../lib/api/generationJobs', () => ({ getGenerationJob: vi.fn() }));
vi.mock('../../../lib/api/writingPacks', () => ({ listWritingPacks: vi.fn() }));
vi.mock('sonner', () => ({
  toast: { error: vi.fn(), info: vi.fn(), success: vi.fn() },
}));

function WizardHost({ resumeDraftOnMount = false }: { resumeDraftOnMount?: boolean }) {
  const [open, setOpen] = useState(true);
  const [reopened, setReopened] = useState(resumeDraftOnMount);
  return (
    <>
      <button onClick={() => {
        setReopened(true);
        setOpen(true);
      }}>重新打开向导</button>
      {open && (
        <GenWizardModal
          open
          initialPrompt="一部悬疑长篇"
          genre="悬疑"
          audience="男频"
          length="长篇"
          resumeDraft={reopened}
          onClose={() => setOpen(false)}
          onConfirm={vi.fn()}
        />
      )}
    </>
  );
}

/** 带 spy 的宿主：断言 onConfirm 收到的建书参数（文风包 id / 叙事视角） */
type ConfirmHandler = ComponentProps<typeof GenWizardModal>['onConfirm'];

function SpyHost({ onConfirm, resumeDraft = false }: { onConfirm: ConfirmHandler; resumeDraft?: boolean }) {
  return (
    <GenWizardModal
      open
      initialPrompt="一部悬疑长篇"
      genre="悬疑"
      audience="男频"
      length="长篇"
      resumeDraft={resumeDraft}
      onClose={vi.fn()}
      onConfirm={onConfirm}
    />
  );
}

describe('GenWizardModal background generation', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    // 默认让写作包接口失败：老用例只关心内置胶囊，不该被额外网络请求打扰
    vi.mocked(listWritingPacks).mockRejectedValue(new Error('offline'));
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

  it('shows inherited meta in the header and keeps writing settings visible', () => {
    render(<SpyHost onConfirm={vi.fn()} />);
    expect(screen.getByRole('dialog')).toHaveClass('popup-wizard-form');
    const meta = screen.getByLabelText('首页已选创作方向');
    expect(meta).toHaveTextContent('读者 男频');
    expect(meta).toHaveTextContent('篇幅 长篇');
    expect(meta).toHaveTextContent('题材 悬疑');
    expect(screen.getByText('写作设定')).toBeInTheDocument();
    expect(screen.getByText('文风在开写前选')).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: '题材' })).not.toBeInTheDocument();
  });

  it('does not let an old draft replace a newly submitted one-sentence idea', () => {
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '上一本书的一句话',
      length: '长篇',
      outline: {
        title: '上一本书的旧规划',
        premise: '旧前提',
        bible: {},
        outline: [],
      },
    }));

    render(<SpyHost onConfirm={vi.fn()} />);

    expect(screen.getByRole('textbox', { name: '故事想法' })).toHaveValue('一部悬疑长篇');
    expect(screen.queryByText('上一本书的旧规划')).not.toBeInTheDocument();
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
    const formPane = screen.getByRole('dialog').querySelector('.hwz-form-pane');
    fireEvent.click(screen.getByRole('button', { name: /生成全书规划/ }));
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveClass('popup-wizard-progress'));
    expect(screen.getByRole('dialog')).toHaveTextContent('写作设定');
    // 表单不是被当成新步骤重挂，而是留在左栏等右栏推开。
    expect(screen.getByRole('dialog').querySelector('.hwz-form-pane')).toBe(formPane);
    expect(screen.getByRole('dialog').querySelector('.hwz-result-pane')).toBeInTheDocument();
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

  it('confirms immediately without blocking on in-flight pre-generated materials', async () => {
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '一部悬疑长篇', length: '长篇',
      outline: {
        title: '等待材料的规划',
        style_note: '克制',
        premise: '前提',
        bible: { core_conflict: '核心冲突' },
        outline: [{ volume: '第一卷', chapters: [{ name: '第一章', summary: '开场' }] }],
      },
    }));
    let capturedSignal: AbortSignal | undefined;
    const materialsGate = new Promise<void>(() => {});
    vi.mocked(genMaterialsStream).mockImplementation((payload) => {
      capturedSignal = payload.signal;
      return (async function* () {
        await materialsGate;
        yield {
          event: 'done',
          data: JSON.stringify({ dna: '角'.repeat(120), beats: '节'.repeat(120) }),
        };
      })() as ReturnType<typeof genMaterialsStream>;
    });
    const onConfirm = vi.fn<ConfirmHandler>();

    render(<SpyHost resumeDraft onConfirm={onConfirm} />);
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('等待材料的规划'));
    await waitFor(() => expect(genMaterialsStream).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: '没问题，开始写正文' }));
    await waitFor(() => expect(onConfirm).toHaveBeenCalledTimes(1));
    expect(onConfirm.mock.calls[0][1]).toBeNull();
    expect(capturedSignal?.aborted).toBe(true);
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
      fireEvent.click(screen.getByRole('button', { name: /生成全书规划/ }));
      await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('12字已输出'));
      fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
      fireEvent.click(screen.getByRole('button', { name: '重新打开向导' }));
      await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('正在生成全书规划'));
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
  }, 12_000);

  it('offers retry only after its exact background job has failed', async () => {
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '一部悬疑长篇', length: '长篇', generating: true, chars: 55, jobId: 123,
    }));
    vi.mocked(getGenerationJob).mockResolvedValue({
      id: 123, kind: 'plan_novel', title: '一部悬疑长篇', status: 'failed',
      chars: 55, error: '上游连接断开', created_at: '2026-09-26T00:00:00Z',
    });

    render(<WizardHost resumeDraftOnMount />);

    await waitFor(() => expect(screen.getByRole('button', { name: '立即重新生成' })).toBeInTheDocument(), { timeout: 3000 });
    expect(getGenerationJob).toHaveBeenCalledWith(123);
    expect(genOutlineStream).not.toHaveBeenCalled();
  });

  it('restores the same progress panel and live character count immediately after reopening', async () => {
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '一部悬疑长篇', length: '长篇', generating: true, chars: 135, jobId: 321,
    }));
    vi.mocked(getGenerationJob).mockResolvedValue({
      id: 321, kind: 'plan_novel', title: '一部悬疑长篇', status: 'running',
      chars: 120, created_at: '2026-11-02T00:00:00Z',
    });

    render(<WizardHost resumeDraftOnMount />);

    expect(screen.getByRole('dialog')).toHaveTextContent('135字已输出');
    expect(screen.getByRole('dialog')).toHaveTextContent('撰写规划正文（已 135 字）');
    expect(screen.getByText('后台仍在生成')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '返回工作台' })).toBeInTheDocument();
    expect(screen.queryByText('关闭弹窗后继续生成 · 请保持网页打开')).not.toBeInTheDocument();
  });

  it('surfaces regenerate failures on the result view, not just the form', async () => {
    // 结果页（已有规划）点「重新整理规划」失败：错误卡必须留在结果页，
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

    render(<WizardHost resumeDraftOnMount />);
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('已有规划'));

    const adjust = screen.getByPlaceholderText(/女主戏份|前三章/);
    const submit = screen.getByRole('button', { name: '重新整理规划' });
    expect(submit).toBeDisabled();
    fireEvent.change(adjust, { target: { value: '节奏更快' } });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);

    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('全书规划生成失败'));
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('上游连接断开'));
    expect(screen.getByRole('button', { name: '重试生成' })).toBeInTheDocument();
    // 旧结果不被清掉：失败不是丢失，作者还能看到上一版
    expect(screen.getByRole('dialog')).toHaveTextContent('已有规划');
  });

  it('submits a micro adjustment with Enter and keeps the action grouped with its note', async () => {
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '一部悬疑长篇', length: '长篇',
      outline: { title: '已有规划', style_note: '克制', premise: '前提', bible: {}, outline: [] },
    }));
    vi.mocked(genMaterialsStream).mockImplementation(() => (async function* () {
      yield { event: 'done', data: '{}' };
    })() as ReturnType<typeof genMaterialsStream>);
    vi.mocked(genOutlineStream).mockImplementation(() => {
      throw new Error('stop after submit');
    });

    render(<WizardHost resumeDraftOnMount />);
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('已有规划'));

    expect(screen.getByText('沿用已填设定，只按新的要求重写规划。')).toBeInTheDocument();
    expect(screen.getByText(/先创建第 1 章/)).toBeInTheDocument();

    const adjust = screen.getByRole('textbox', { name: '规划微调要求' });
    fireEvent.change(adjust, { target: { value: '前三章直接进主线' } });
    fireEvent.keyDown(adjust, { key: 'Enter' });

    await waitFor(() => expect(genOutlineStream).toHaveBeenCalledTimes(1));
  });

  it('sends the chosen style pack id and viewpoint when creating the story', async () => {
    // 2026-10 实测缺口：向导里的文风/视角只进规划 prompt，建书时不带 id 和视角，
    // 后端 Style.constraint 收不到 → 写章链路读的是空 tone，选了等于没选。
    vi.mocked(listWritingPacks).mockResolvedValue({
      styles: [
        {
          id: 'tomato-fast',
          kind: 'styles',
          name: '番茄快节奏',
          desc: '开篇冲突、章末钩子',
          instructions: ['开篇 50 字内冲突'],
          params: { dialogue_ratio: [0.35, 0.55] },
          tags: ['番茄', '男频'],
        },
      ],
      platforms: [
        {
          id: 'tomato',
          kind: 'platforms',
          name: '番茄',
          aliases: ['番茄小说'],
          params: { chapter_words: [2000, 2400] },
        },
      ],
    });
    const outline = JSON.stringify({
      title: '选了文风的书',
      premise: '前提',
      bible: {},
      outline: [{ volume: '第一卷', chapters: [{ name: '第一章', summary: '开场' }] }],
    });
    vi.mocked(genOutlineStream).mockImplementation(() => (async function* () {
      yield { event: 'delta', data: outline };
    })() as ReturnType<typeof genOutlineStream>);
    vi.mocked(genMaterialsStream).mockImplementation(() => (async function* () {
      yield { event: 'done', data: '{}' };
    })() as ReturnType<typeof genMaterialsStream>);
    vi.mocked(saveStoryDraft).mockResolvedValue({
      id: 3, kind: 'gen_wizard', title: '选了文风的书', story_id: null,
      status: 'pending', created_at: '2026-10-31T00:00:00Z', updated_at: '2026-10-31T00:00:00Z',
    });
    const onConfirm = vi.fn<ConfirmHandler>();

    render(<SpyHost onConfirm={onConfirm} />);

    // 包清单到手后按平台/读者自动推荐，表单只展示「规划参考文风」
    expect((await screen.findAllByText('番茄快节奏')).length).toBeGreaterThan(0);
    expect(screen.getByText(/开篇 50 字内冲突/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '第一人称' }));
    fireEvent.click(screen.getByRole('button', { name: /生成全书规划/ }));

    await waitFor(() => expect(genOutlineStream).toHaveBeenCalled());
    expect(vi.mocked(genOutlineStream).mock.calls[0][0]).toMatchObject({
      style_pack_id: 'tomato-fast',
      platform_pack_id: 'tomato',
    });
    await waitFor(() => expect(genMaterialsStream).toHaveBeenCalled());
    expect(vi.mocked(genMaterialsStream).mock.calls[0][0]).toMatchObject({
      style_pack_id: 'tomato-fast',
      platform_pack_id: 'tomato',
    });

    // 文风的最终选择在规划确认页底部，不再阻塞规划生成。
    expect(screen.getByText('写章文风')).toBeInTheDocument();
    expect(screen.getByText('只影响写章，不重排规划')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '写前1章' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: '写前5章' }));
    expect(screen.getByRole('button', { name: '写前5章' })).toHaveAttribute('aria-pressed', 'true');

    const confirm = await screen.findByRole('button', { name: '没问题，开始写正文' }, { timeout: 3000 });
    fireEvent.click(confirm);

    await waitFor(() => expect(onConfirm).toHaveBeenCalled());
    const meta = onConfirm.mock.calls[0][4];
    expect(meta).toMatchObject({
      style_pack_id: 'tomato-fast',
      platform_pack_id: 'tomato',
      platform: '番茄',
      word_count: 2000,
      total_chapters: 1000,
      perspective: '第一人称',
      auto_write_chapters: 5,
    });
  });

  it('warns when the per-chapter word count leaves the platform range', async () => {
    vi.mocked(listWritingPacks).mockResolvedValue({
      styles: [],
      platforms: [
        { id: 'tomato', kind: 'platforms', name: '番茄', aliases: ['番茄小说'],
          params: { chapter_words: [2000, 2400] } },
      ],
    });
    render(<SpyHost onConfirm={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: '番茄' }));
    fireEvent.change(screen.getByPlaceholderText('自定义'), { target: { value: '1000' } });
    expect(await screen.findByText(/平台建议每章 2000-2400 字/)).toBeInTheDocument();
    expect(screen.getByText(/当前设置偏离该区间/)).toBeInTheDocument();
  });

  it('does not require a style before generating the plan', async () => {
    render(<SpyHost onConfirm={vi.fn()} />);
    await waitFor(() => expect(listWritingPacks).toHaveBeenCalled());
    expect(screen.getByText('规划参考文风')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /生成全书规划/ })).not.toBeDisabled();
  });

  it('auto-starts plan generation when mounted with autoStart', async () => {
    vi.mocked(genOutlineStream).mockImplementation(() => (async function* () {
      yield {
        event: 'delta',
        data: JSON.stringify({
          title: '访谈直入规划',
          style_note: '冷峻',
          premise: '电台谜案',
          bible: { core_conflict: '信号里的未来记忆' },
          outline: [{ volume: '第一卷', chapters: [{ name: '第一章', summary: '开局接到匿名来电' }] }],
        }),
      };
    })() as ReturnType<typeof genOutlineStream>);
    vi.mocked(genMaterialsStream).mockImplementation(() => (async function* () {
      yield { event: 'done', data: '{}' };
    })() as ReturnType<typeof genMaterialsStream>);

    render(
      <GenWizardModal
        open
        autoStart
        initialPrompt="深夜电台案"
        genre="悬疑"
        audience="男频"
        length="长篇"
        onClose={vi.fn()}
        onConfirm={vi.fn()}
      />,
    );

    await waitFor(() => expect(genOutlineStream).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('访谈直入规划'));
  });

  it('supports 0-chapter create-only selection and inline editing before confirm', async () => {
    localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({
      prompt: '一部悬疑长篇',
      length: '长篇',
      outline: {
        title: '原规划书名',
        style_note: '克制',
        premise: '原本的前提',
        bible: { core_conflict: '原本冲突' },
        outline: [{ volume: '第一卷', chapters: [{ name: '旧章名', summary: '旧章纲' }] }],
      },
    }));
    vi.mocked(genMaterialsStream).mockImplementation(() => (async function* () {
      yield { event: 'done', data: '{}' };
    })() as ReturnType<typeof genMaterialsStream>);
    const onConfirm = vi.fn<ConfirmHandler>();

    render(<SpyHost resumeDraft onConfirm={onConfirm} />);
    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('原规划书名'));

    fireEvent.click(screen.getByRole('button', { name: /轻改书名与核心冲突/ }));
    fireEvent.change(screen.getByLabelText('书名'), { target: { value: '手改后书名' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('手改后书名');

    fireEvent.click(screen.getByRole('button', { name: '仅建书' }));
    expect(screen.getByRole('button', { name: '仅建书' })).toHaveAttribute('aria-pressed', 'true');
    const confirmBtn = await screen.findByRole('button', { name: '确认建书，进入写作页' }, { timeout: 3000 });
    fireEvent.click(confirmBtn);

    await waitFor(() => expect(onConfirm).toHaveBeenCalledTimes(1));
    expect(onConfirm.mock.calls[0][0].title).toBe('手改后书名');
    expect(onConfirm.mock.calls[0][4]?.auto_write_chapters).toBe(0);
  });
});
