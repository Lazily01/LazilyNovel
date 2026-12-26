import { ChapterPlanCard, ChapterPlanButton } from '../ChapterPlan';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import ChapterV2Panel from '../ChapterV2Panel';
import { resetAssistantStore, useAssistantStore } from '../assistantStore';

const mockGenerateShortOutline = vi.fn();
const mockGenerateStoryBranches = vi.fn();
const mockGetV2ChapterState = vi.fn();
const mockSaveShortOutline = vi.fn();
const mockReviewChapterEvidence = vi.fn();
const mockRefineParagraph = vi.fn();
const mockStreamV2Draft = vi.fn();
const mockAddExemption = vi.fn();
const mockRemoveExemption = vi.fn();
const mockAdjustLength = vi.fn();
const mockLintProse = vi.fn();
const mockPolishSlop = vi.fn();
const mockListLLMEndpoints = vi.fn();

vi.mock('../../../lib/api/llmEndpoints', async () => {
  const actual = await vi.importActual<typeof import('../../../lib/api/llmEndpoints')>('../../../lib/api/llmEndpoints');
  return {
    ...actual,
    listLLMEndpoints: (...args: unknown[]) => mockListLLMEndpoints(...args),
  };
});

vi.mock('../../../lib/api/chapterV2', async () => {
  const actual = await vi.importActual<typeof import('../../../lib/api/chapterV2')>('../../../lib/api/chapterV2');
  return {
    ...actual,
    getV2ChapterState: (...args: unknown[]) => mockGetV2ChapterState(...args),
    saveShortOutline: (...args: unknown[]) => mockSaveShortOutline(...args),
    generateShortOutline: (...args: unknown[]) => mockGenerateShortOutline(...args),
    generateStoryBranches: (...args: unknown[]) => mockGenerateStoryBranches(...args),
    reviewChapterEvidence: (...args: unknown[]) => mockReviewChapterEvidence(...args),
    refineParagraphForFinding: (...args: unknown[]) => mockRefineParagraph(...args),
    streamV2Draft: (...args: unknown[]) => mockStreamV2Draft(...args),
    addChapterExemption: (...args: unknown[]) => mockAddExemption(...args),
    removeChapterExemption: (...args: unknown[]) => mockRemoveExemption(...args),
    adjustChapterLength: (...args: unknown[]) => mockAdjustLength(...args),
    lintProseHygiene: (...args: unknown[]) => mockLintProse(...args),
    polishParagraphForSlop: (...args: unknown[]) => mockPolishSlop(...args),
  };
});

describe('ChapterV2Panel', () => {
  beforeEach(() => {
    resetAssistantStore();
    localStorage.clear();
    vi.clearAllMocks();
    mockGetV2ChapterState.mockResolvedValue({
      chapter: 2,
      short_outline: [],
      guidance: '',
      upcoming_preview: '',
      review: null,
      exemptions: [],
    });
    mockSaveShortOutline.mockResolvedValue({ ok: true, chapter: 2, items: [], guidance: '', upcoming_preview: '' });
    mockListLLMEndpoints.mockResolvedValue([]);
  });

  it('生成短细纲，编辑确认后同步到助手入口', async () => {
    mockGenerateShortOutline.mockResolvedValue({
      chapter: 2,
      title: '碎表',
      has_card: true,
      upcoming_preview: '- 第3章《地下诊室》',
      items: [
        { id: 'so-1', tag: '原目标', text: '拆开怀表发现刻字' },
        { id: 'so-2', tag: '前文完成', text: '客人已离开诊所' },
      ],
    });

    render(<><ChapterPlanCard storyId={7} chapterNumber={2} /><ChapterPlanButton storyId={7} chapterNumber={2} /></>);
    fireEvent.click(await screen.findByRole('button', { name: '生成细纲' }));
    fireEvent.click(await screen.findByRole('button',{name:'编辑'}));

    await waitFor(() => {
      expect(screen.getByDisplayValue('拆开怀表发现刻字')).toBeInTheDocument();
    });
    expect(screen.getByText(/防剧透参考/)).toBeInTheDocument();

    mockSaveShortOutline.mockImplementationOnce(async (_id, _n, data) => ({ok:true, ...data}));
    fireEvent.click(screen.getByRole('button', {name:'添加一条 (2/6)'}));
    fireEvent.change(screen.getByLabelText('第 3 条细纲'),{target:{value:'收好怀表'}});
    fireEvent.click(screen.getByRole('button', {name:'完成编辑'}));
    fireEvent.click(await screen.findByRole('button',{name:'本章细纲，3 条'}));
    expect(screen.getAllByText('收好怀表')).toHaveLength(2);
    expect(mockSaveShortOutline).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document,{key:'Escape'});
    expect(screen.getAllByText('收好怀表')).toHaveLength(1);
  });

  it('举证审稿支持定位原文以及生成/采纳/撤回单段 Diff', async () => {
    const onLocateQuote = vi.fn();
    const onApplyParagraphDiff = vi.fn().mockReturnValue(true);

    mockReviewChapterEvidence.mockResolvedValue({
      chapter: 2,
      summary: '发现 1 处连续性冲突',
      dropped_unverified: 1,
      hygiene: [],
      findings: [
        {
          id: 'ev-1',
          category: 'continuity',
          severity: 'error',
          title: '左手伤情矛盾',
          quote: '用完好如初的左手拧开表盖',
          description: '上一章左手缠着纱布',
          suggestion: '改为右手拧开',
          verified: true,
          start: 10,
          end: 22,
        },
      ],
    });
    mockRefineParagraph.mockResolvedValue({
      paragraph_index: 1,
      start_offset: 10,
      end_offset: 30,
      quote: '用完好如初的左手拧开表盖',
      before: '林晚用完好如初的左手拧开表盖。',
      after: '林晚用右手慢慢拧开表盖。',
    });

    render(
      <ChapterV2Panel
        mode="review"
        storyId={7}
        chapterNumber={2}
        getChapterContent={() => '夜色沉重。\n\n林晚用完好如初的左手拧开表盖。\n\n手机突然震动起来。' + '补'.repeat(20)}
        onLocateQuote={onLocateQuote}
        onApplyParagraphDiff={onApplyParagraphDiff}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /开始审稿/ }));
    await waitFor(() => {
      expect(screen.getByText('左手伤情矛盾')).toBeInTheDocument();
    });
    expect(screen.getByText(/已过滤 1 条无原文依据的提示/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /定位原文/ }));
    expect(onLocateQuote).toHaveBeenCalledWith('用完好如初的左手拧开表盖');

    fireEvent.click(screen.getByRole('button', { name: /生成修改对比/ }));
    await waitFor(() => {
      expect(screen.getByText('林晚用右手慢慢拧开表盖。')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /采纳此段/ }));
    expect(onApplyParagraphDiff).toHaveBeenCalledWith('林晚用完好如初的左手拧开表盖。', '林晚用右手慢慢拧开表盖。');

    fireEvent.click(screen.getByRole('button', { name: /撤回修改/ }));
    expect(onApplyParagraphDiff).toHaveBeenLastCalledWith('林晚用右手慢慢拧开表盖。', '林晚用完好如初的左手拧开表盖。');
  });

  it('支持推演 3 条走向并一键采用为短细纲', async () => {
    mockGenerateStoryBranches.mockResolvedValue({
      chapter: 2,
      prev_chapter_sha256: 'abc123',
      branches: [
        {
          id: 'br-1',
          label: '直接追问',
          summary: '直接回拨陌生号码试探对方底牌。',
          twist: '对方说出只有父亲知道的暗号。',
          ending_hook: '门外传来轻叩声。',
          risk: '可能偏快。',
          bullets: [{ id: 'b1', tag: '行动转折', text: '回拨陌生号码试探对方' }],
        },
      ],
    });

    render(<ChapterPlanCard storyId={7} chapterNumber={2} />);
    fireEvent.click(await screen.findByRole('button', { name: /推演走向/ }));
    await waitFor(() => {
      expect(screen.getByText('直接追问')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '采用此走向' }));
    await waitFor(() => {
      expect(screen.getByDisplayValue('回拨陌生号码试探对方')).toBeInTheDocument();
    });
  });

  it('支持审稿问题豁免持久化与偏短卫生提示的一键扩写 Diff', async () => {
    const onApplyParagraphDiff = vi.fn().mockReturnValue(true);
    mockAddExemption.mockResolvedValue({ ok: true, key: 'ex-123', items: [] });
    mockAdjustLength.mockResolvedValue({
      direction: 'expand',
      current_words: 1200,
      target_words: 2000,
      before: '林晚关上门。',
      after: '林晚反手抵住门板，确认门锁落到位才缓缓松开。',
      note: '扩写了关门时的戒备细节',
    });
    mockReviewChapterEvidence.mockResolvedValue({
      chapter: 2,
      summary: '发现 1 处提醒',
      dropped_unverified: 0,
      hygiene: [{ code: 'short_draft', message: '当前约 1200 字，明显低于参考目标 2000 字' }],
      findings: [
        {
          id: 'ev-2',
          category: 'logic',
          severity: 'warning',
          title: '入职年限差',
          quote: '档案写三年前入职。',
          description: '与前文七年矛盾',
          suggestion: '核对是否为刻意异常',
          verified: true,
          start: 0,
          end: 9,
          exemption_key: 'ex-123',
          exempted: false,
        },
      ],
    });

    render(
      <ChapterV2Panel
        mode="review"
        storyId={7}
        chapterNumber={2}
        getChapterContent={() => '林晚关上门。档案写三年前入职。' + '补'.repeat(80)}
        onApplyParagraphDiff={onApplyParagraphDiff}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /开始审稿/ }));
    await waitFor(() => {
      expect(screen.getByText('入职年限差')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /豁免/ }));
    await waitFor(() => {
      expect(mockAddExemption).toHaveBeenCalled();
      expect(screen.getByText(/已豁免 1 条/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /生成局部扩写对比/ }));
    await waitFor(() => {
      expect(screen.getByText('扩写了关门时的戒备细节')).toBeInTheDocument();
    });
  });

  it('支持零 LLM 扫套话与外科手术式单句微修 Diff', async () => {
    const onApplyParagraphDiff = vi.fn().mockReturnValue(true);
    mockLintProse.mockResolvedValue({
      chapter: 2,
      summary: '检出 1 处可打磨表达',
      simile_count: 2,
      neg_parallel_count: 0,
      findings: [
        {
          id: 'pl-1',
          category: 'repeat_simile',
          severity: 'warning',
          title: '跨章复用比喻',
          quote: '那声响像落进深井里的硬币。',
          reason: '与上一章重复',
          count: 1,
        },
      ],
    });
    mockPolishSlop.mockResolvedValue({
      paragraph_index: 0,
      span_paragraphs: 1,
      quote: '那声响像落进深井里的硬币。',
      before: '那声响像落进深井里的硬币。',
      after: '那声响又轻又远，很快被走廊吃掉了。',
      note: '替换重复比喻',
    });

    render(
      <ChapterV2Panel
        mode="review"
        storyId={7}
        chapterNumber={2}
        getChapterContent={() => '那声响像落进深井里的硬币。' + '补'.repeat(20)}
        onApplyParagraphDiff={onApplyParagraphDiff}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /扫一遍套话/ }));
    await waitFor(() => {
      expect(screen.getByText('跨章复用比喻')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /局部改这句/ }));
    await waitFor(() => {
      expect(screen.getByText('那声响又轻又远，很快被走廊吃掉了。')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /采纳此段/ }));
    expect(onApplyParagraphDiff).toHaveBeenCalledWith('那声响像落进深井里的硬币。', '那声响又轻又远，很快被走廊吃掉了。');
  });

  it('有多模型时支持选择异源审稿模型并展示异源复核徽标', async () => {
    mockListLLMEndpoints.mockResolvedValue([
      { id: 18, name: '主写', model: 'deepseek-v4-flash', kind: 'text', is_active: true },
      { id: 20, name: '复核', model: 'glm-5.3-flash', kind: 'text', is_active: false },
    ]);
    mockReviewChapterEvidence.mockResolvedValue({
      chapter: 2,
      summary: '未发现客观矛盾',
      dropped_unverified: 0,
      hygiene: [],
      reviewer_model: 'glm-5.3-flash',
      reviewer_name: '复核',
      same_as_writer: false,
      findings: [
        {
          id: 'ev-pass',
          category: 'pass',
          severity: 'pass',
          title: '未发现客观矛盾',
          quote: '',
          description: '通过',
          suggestion: '',
          verified: true,
          start: -1,
          end: -1,
        },
      ],
    });

    render(
      <ChapterV2Panel
        mode="review"
        storyId={7}
        chapterNumber={2}
        getChapterContent={() => '夜深了，诊所门口很安静。'.repeat(6)}
      />,
    );

    const select = await screen.findByLabelText('审稿模型');
    fireEvent.change(select, { target: { value: '20' } });
    fireEvent.click(screen.getByRole('button', { name: /开始审稿/ }));

    await waitFor(() => {
      expect(mockReviewChapterEvidence).toHaveBeenCalledWith(7, 2, expect.any(String), 20);
      expect(screen.getByText(/异源复核 · 复核/)).toBeInTheDocument();
    });
  });

  it('审稿卡片支持「改记忆」打开纠正弹窗，且「角色声线」直跳统一角色面板', async () => {
    const onOpenCharacters = vi.fn();
    useAssistantStore.getState().bindActions({ onOpenCharacters });

    mockGetV2ChapterState.mockResolvedValue({
      chapter: 2,
      chapter_id: 22,
      source_digest: 'a'.repeat(64),
      canon_names: ['林晚', '顾沉舟'],
      short_outline: [],
      guidance: '',
      upcoming_preview: '',
      review: {
        chapter: 2,
        summary: '发现 2 条问题',
        dropped_unverified: 0,
        hygiene: [],
        findings: [
          {
            id: 'ev-cont',
            category: 'continuity',
            severity: 'error',
            title: '伤情矛盾',
            quote: '林晚用完好左手拧开门锁',
            description: '图谱记成了左利手未受伤',
            suggestion: '核对前文伤情',
            verified: true,
            start: 0,
            end: 10,
          },
          {
            id: 'ev-bp',
            category: 'blueprint',
            severity: 'warning',
            title: '遗漏章纲目标',
            quote: '',
            description: '尚未提到怀表',
            suggestion: '补写拆表过程',
            verified: false,
            start: -1,
            end: -1,
          },
        ],
      },
      exemptions: [],
    });

    const { unmount } = render(<ChapterPlanCard storyId={7} chapterNumber={2} />);
    fireEvent.click(await screen.findByText('本章要求与写作设置'));
    fireEvent.click(screen.getByRole('button', { name: /角色声线/ }));
    expect(onOpenCharacters).toHaveBeenCalledTimes(1);
    unmount();

    render(<ChapterV2Panel mode="review" storyId={7} chapterNumber={2} />);
    const fixMemButtons = await screen.findAllByRole('button', { name: /改记忆/ });
    // blueprint 类不展示「改记忆」
    expect(fixMemButtons).toHaveLength(1);
    fireEvent.click(fixMemButtons[0]);
    expect(await screen.findByText('纠正记忆 · 林晚')).toBeInTheDocument();
  });
});
