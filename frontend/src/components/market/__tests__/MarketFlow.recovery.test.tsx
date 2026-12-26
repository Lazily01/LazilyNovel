import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import MarketFlow, { buildMarketOutlinePrompt, marketPlanIssue } from '../MarketFlow';
import { initPlanParams } from '../../../lib/api/planParams';
import { resetPlanRun } from '../marketPlanRun';
import type { BookDetail, Candidate, Dissection } from '../../../lib/api/market';

const fetchMarketRank = vi.fn();
const fetchMarketBook = vi.fn();
const getMarketTask = vi.fn();
const submitMarketCandidates = vi.fn();
const submitMarketDissect = vi.fn();
const saveStoryDraft = vi.fn();
const applyOutline = vi.fn();

vi.mock('../../../lib/api/market', () => ({
  fetchMarketRank: (...args: unknown[]) => fetchMarketRank(...args),
  fetchMarketBook: (...args: unknown[]) => fetchMarketBook(...args),
  getMarketTask: (...args: unknown[]) => getMarketTask(...args),
  submitMarketCandidates: (...args: unknown[]) => submitMarketCandidates(...args),
  submitMarketDissect: (...args: unknown[]) => submitMarketDissect(...args),
}));
vi.mock('../../../lib/api', () => ({
  listStoryDrafts: vi.fn(), getStoryDraft: vi.fn(),
  saveStoryDraft: (...args: unknown[]) => saveStoryDraft(...args),
  applyOutline: (...args: unknown[]) => applyOutline(...args),
}));
vi.mock('../../../lib/api/chapters', () => ({ genOutlineStream: vi.fn(), genMaterialsStream: vi.fn() }));
vi.mock('../../../lib/auth/authStore', () => ({
  authStore: { getState: () => ({ user: { has_active_text_endpoint: true } }) },
}));

const book: BookDetail = {
  book_id: '12345678', title: '标杆书', author: '作者', intro: '简介', date: '2026-09-27',
  chapters: [{ n: 1, title: '第一章', text: '正文' }],
};
const dissection: Dissection = {
  items: [{ key: 'opening', label: '开局', passed: true, conclusion: '明确', detail: '依据' }],
  skeleton: '先制造冲突', avoid: '避开原设定',
};
const candidates: Candidate[] = ['甲书', '乙书'].map((title) => ({
  title, genre: '都市', hook: '一句话', hero: '主角', golden_finger: '能力',
  supporting: '配角', chapters: ['钩子一', '钩子二', '钩子三'],
}));
const validPlanOutline = {
  title: '甲书', style_note: '快节奏', premise: '概要', bible: {},
  outline: [{ volume: '第一卷', goal: '主角在第一卷挣脱旧身份并付出代价', chapters: Array.from({ length: 10 }, (_, i) => ({
    name: `第${i + 1}章`, summary: `第${i + 1}章推进开局冲突`,
  })) }],
};

function mount(onBuilt = vi.fn()) {
  return render(<MarketFlow onOpenApiKey={vi.fn()} onNavigate={vi.fn()} onBuilt={onBuilt} />);
}

describe('扫榜草稿恢复', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    // 规划流是模块级单例：不重置会串到下一个用例（上一个用例的 done 态被当成当前草稿）
    resetPlanRun();
    fetchMarketRank.mockResolvedValue({ label: '榜单', date: '2026-09-27', books: [] });
    saveStoryDraft.mockResolvedValue({ id: 42 });
    applyOutline.mockResolvedValue({ story_id: 131, planning_status: 'completed', planning_task_id: null });
  });

  it('接回原候选任务，不重新提交收费任务', async () => {
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
      status: 'running', kind: 'candidates', task_id: 'task-1',
      title: book.title, book, dissection,
    }));
    getMarketTask.mockResolvedValue({ status: 'completed', result: { candidates: { candidates } } });
    mount();
    fireEvent.click(screen.getByRole('button', { name: '恢复继续' }));
    await screen.findByText('甲书');
    expect(getMarketTask).toHaveBeenCalledWith('task-1', expect.any(AbortSignal));
    expect(submitMarketCandidates).not.toHaveBeenCalled();
    expect(saveStoryDraft).toHaveBeenCalledOnce();
    expect(JSON.parse(localStorage.getItem('lazilynovel.marketDraft') || '{}').status).toBe('candidates');
    expect(JSON.parse(localStorage.getItem('lazilynovel.marketDraft') || '{}').draftId).toBe(42);
  });

  it('候选任务明确失败后保留拆解并重新提交，不反复接回失败的 task_id', async () => {
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
      status: 'running', kind: 'candidates', task_id: 'failed-task',
      title: book.title, book, dissection,
    }));
    getMarketTask
      .mockResolvedValueOnce({ status: 'failed', error: '服务重启，任务已中断' })
      .mockResolvedValueOnce({ status: 'completed', result: { candidates: { candidates } } });
    submitMarketCandidates.mockResolvedValue({ task_id: 'new-task' });
    mount();
    fireEvent.click(screen.getByRole('button', { name: '恢复继续' }));
    await screen.findByRole('button', { name: '生成新书设定候选' });
    expect(JSON.parse(localStorage.getItem('lazilynovel.marketDraft') || '{}')).toEqual({
      status: 'done', title: book.title, book, dissection,
    });
    fireEvent.click(screen.getByRole('button', { name: '生成新书设定候选' }));
    fireEvent.click(screen.getByRole('button', { name: '出 3 份清样' }));
    await screen.findByText('甲书');
    expect(submitMarketCandidates).toHaveBeenCalledOnce();
    expect(getMarketTask).toHaveBeenCalledWith('failed-task', expect.any(AbortSignal));
    expect(getMarketTask).toHaveBeenCalledWith('new-task', expect.any(AbortSignal));
  });

  it('恢复已生成规划，建书沿用候选云存档 id', async () => {
    const planParams = initPlanParams(candidates[0], undefined);
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
      status: 'candidates', title: book.title, book, dissection, candidates,
      draftId: 71, selected: 0, planParams,
      planOutline: validPlanOutline,
    }));
    mount();
    fireEvent.click(screen.getByRole('button', { name: '恢复继续' }));
    await screen.findByRole('heading', { name:'全书规划' });
    fireEvent.click(screen.getByRole('button', { name: /进入写作页/ }));
    await waitFor(() => expect(applyOutline).toHaveBeenCalledWith(expect.objectContaining({ draft_id: 71 })));
  });

  it('换清样时旧规划失效，不能以旧规划建书', async () => {
    const planParams = initPlanParams(candidates[0], undefined);
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
      status: 'candidates', title: book.title, book, dissection, candidates,
      selected: 0, planParams,
      planOutline: validPlanOutline,
    }));
    mount();
    fireEvent.click(screen.getByRole('button', { name: '恢复继续' }));
    await screen.findByRole('heading', { name:'全书规划' });
    // 规划生成后候选区被规划面板替换；要先「返回修改参数」才能换清样
    expect(screen.queryByRole('button', { name: /清样 B/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '返回修改参数' }));
    await waitFor(() => expect(screen.queryByRole('heading', { name:'全书规划' })).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: /清样 B/ }));
    await waitFor(() => expect(screen.queryByRole('heading', { name:'全书规划' })).toBeNull());
    expect(screen.getByRole('button', { name: /确认清样 B · 生成全书规划/ })).toBeTruthy();
    expect(JSON.parse(localStorage.getItem('lazilynovel.marketDraft') || '{}').planOutline).toBeUndefined();
  });

  it('切换榜单后迟到的旧结果不会覆盖新榜单', async () => {
    let resolveOld!: (value: unknown) => void;
    let resolveNew!: (value: unknown) => void;
    fetchMarketRank
      .mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveNew = resolve; }));
    mount();
    fireEvent.click(screen.getByRole('button', { name: '女频' }));
    resolveNew({ label: '女生新书榜', date: '2026-09-27', books: [] });
    await waitFor(() => expect(screen.getAllByText(/女生新书榜/).length).toBeGreaterThan(0));
    resolveOld({ label: '男生旧榜单', date: '2026-09-26', books: [] });
    await waitFor(() => expect(screen.queryByText('男生旧榜单')).toBeNull());
    expect(screen.getAllByText(/女生新书榜/).length).toBeGreaterThan(0);
  });

  it('作品已建但后台规划失败时不自动触发首章 AI 写作', async () => {
    const onBuilt = vi.fn();
    applyOutline.mockResolvedValue({ story_id: 131, planning_status: 'failed', planning_task_id: null });
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
      status: 'candidates', title: book.title, book, dissection, candidates,
      selected: 0, planParams: initPlanParams(candidates[0], undefined),
      planOutline: validPlanOutline,
    }));
    mount(onBuilt);
    fireEvent.click(screen.getByRole('button', { name: '恢复继续' }));
    fireEvent.click(screen.getByRole('button', { name: /进入写作页/ }));
    await waitFor(() => expect(onBuilt).toHaveBeenCalledWith(131));
    expect(localStorage.getItem('lazilynovel.pendingChatGen')).toBeNull();
  });

  it('前端已出规划时不等后台补章纲，直接带首章写作意图进写作页', async () => {
    const onBuilt = vi.fn();
    applyOutline.mockResolvedValue({ story_id: 131, planning_status: 'pending', planning_task_id: 'plan-131' });
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
      status: 'candidates', title: book.title, book, dissection, candidates,
      selected: 0, planParams: initPlanParams(candidates[0], undefined),
      planOutline: validPlanOutline,
    }));
    mount(onBuilt);
    fireEvent.click(screen.getByRole('button', { name: '恢复继续' }));
    fireEvent.click(screen.getByRole('button', { name: /进入写作页/ }));
    await waitFor(() => expect(onBuilt).toHaveBeenCalledWith(131));
    // 拍板页的规划里已有第 1 章章纲；后台 pending 的是「补全后续卷章纲」，
    // 与本章无关，不该让写作页挂着一个 planningTaskId 干等。
    // 「开写」默认 1 章（首章精写），这条用例真正要守的是「没有 planningTaskId」。
    expect(JSON.parse(localStorage.getItem('lazilynovel.pendingChatGen') || '{}')).toEqual({
      storyId: 131, message: '请写第1章正文',
    });
  });

  it('后端返回 batch_write_task_id 时转交服务端后台连写任务，选仅建书时不启动连写', async () => {
    const onBuilt = vi.fn();
    applyOutline.mockResolvedValue({
      story_id: 141,
      planning_status: 'pending',
      planning_task_id: 'plan-141',
      batch_write_task_id: 'bw-141',
    });
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
      status: 'candidates', title: book.title, book, dissection, candidates,
      selected: 0, planParams: initPlanParams(candidates[0], undefined),
      planOutline: validPlanOutline,
    }));
    mount(onBuilt);
    fireEvent.click(screen.getByRole('button', { name: '恢复继续' }));
    fireEvent.click(screen.getByRole('button', { name: /进入写作页/ }));
    await waitFor(() => expect(onBuilt).toHaveBeenCalledWith(141));
    expect(JSON.parse(localStorage.getItem('lazilynovel.pendingBatchWrite') || '{}')).toEqual({
      storyId: 141, taskId: 'bw-141', count: 1,
    });
    expect(localStorage.getItem('lazilynovel.pendingChatGen')).toBeNull();
  });

  it('支持在清样确认单就地微调字段与从榜外粘贴竞品原文直接拆解', async () => {
    submitMarketDissect.mockResolvedValue({ task_id: 'dissect-custom-1', status: 'pending' });
    getMarketTask.mockResolvedValue({ status: 'completed', progress: 100, result: { dissection } });
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
      status: 'candidates', title: book.title, book, dissection, candidates,
      selected: 0, planParams: initPlanParams(candidates[0], undefined),
      planOutline: null,
    }));
    mount();
    fireEvent.click(screen.getByRole('button', { name: '恢复继续' }));

    fireEvent.click(screen.getByRole('button', { name: /微调清样/ }));
    fireEvent.change(screen.getByDisplayValue('甲书'), { target: { value: '手改清样书名' } });
    fireEvent.click(screen.getByRole('button', { name: /保存清样修改/ }));
    expect(screen.getAllByText('手改清样书名').length).toBeGreaterThan(0);
  });

  it('支持从扫榜页粘贴站外竞品正文并直接送入 AI 拆解', async () => {
    submitMarketDissect.mockResolvedValue({ task_id: 'dissect-custom-1', status: 'pending' });
    getMarketTask.mockResolvedValue({ status: 'completed', progress: 100, result: { dissection } });
    fetchMarketRank.mockResolvedValue({ label: '新书榜', date: '2026-12-06', books: [], categories: [] });
    mount();

    fireEvent.click(screen.getByRole('button', { name: /指定书号 \/ 贴正文拆/ }));
    fireEvent.click(screen.getByRole('tab', { name: /贴竞品简介/ }));
    fireEvent.change(screen.getByPlaceholderText(/大明倒爷/), { target: { value: '外部标杆范本' } });
    fireEvent.change(screen.getByPlaceholderText(/第1章 标题/), {
      target: { value: '第1章 雨夜来信\n深夜十一点，主角拆开一封沾血的旧信，发觉落款竟是自己十年后的签名。' },
    });
    fireEvent.click(screen.getByRole('button', { name: '直接进入解剖台拆解' }));

    expect(await screen.findByText(/《外部标杆范本》/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '开始拆解' }));

    await waitFor(() => expect(submitMarketDissect).toHaveBeenCalledTimes(1));
    expect(submitMarketDissect.mock.calls[0][0].title).toBe('外部标杆范本');
    expect(submitMarketDissect.mock.calls[0][0].chapters[0].title).toContain('第1章 雨夜来信');
  });

  it('首批少于10章或缺阶段摘要时拒绝作为写到第10章的市场规划', () => {
    const tooShort = { ...validPlanOutline, outline: [{
      volume: '第一卷', goal: '建立主角新身份', chapters: validPlanOutline.outline[0].chapters.slice(0, 8),
    }] };
    expect(marketPlanIssue(tooShort, 300)).toMatch(/至少需要前 10 章/);
    const missing = { ...validPlanOutline, outline: [{
      volume: '第一卷', goal: '建立主角新身份', chapters: validPlanOutline.outline[0].chapters.map((chapter, i) =>
        i === 9 ? { ...chapter, summary: '' } : chapter),
    }] };
    expect(marketPlanIssue(missing, 300)).toMatch(/阶段摘要缺失/);
    expect(marketPlanIssue({ ...validPlanOutline, outline: [{
      ...validPlanOutline.outline[0], goal: '',
    }] }, 300)).toMatch(/卷目标/);
    expect(marketPlanIssue(validPlanOutline, 300)).toBeNull();
  });

  it('市场拍板的关键人物与前三章钩子完整进入规划输入', () => {
    const prompt = buildMarketOutlinePrompt(candidates[0], dissection);
    expect(prompt).toContain(candidates[0].supporting);
    expect(prompt).toContain('不要替换、调换或延后核心事件');
    candidates[0].chapters.forEach((chapter, i) => {
      expect(prompt).toContain(`第 ${i + 1} 章：${chapter}`);
    });
    expect(prompt).toContain(dissection.skeleton);
  });
});
