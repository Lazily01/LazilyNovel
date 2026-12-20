import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MemoryDashboard from '../MemoryDashboard';
import { getGraphStatus, getWritingContext, type WritingContext } from '../../../lib/api/stories';

vi.mock('../../../lib/api/graph', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../../lib/api/graph')>(),
  getMemoryChain: vi.fn().mockResolvedValue(null),
}));
vi.mock('../../../lib/api/stories', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../../lib/api/stories')>(),
  getGraphStatus: vi.fn().mockResolvedValue({ built: true, total_entities: 2, synced_chapter_numbers: [3] }),
  listForeshadowing: vi.fn().mockResolvedValue({ foreshadowing: [] }),
  getCharacterPresence: vi.fn().mockResolvedValue({ characters: [], current_chapter: 3 }),
  getWritingContext: vi.fn(),
}));
vi.mock('../CharacterSnapshotPopover', () => ({ default: ({ name }: { name: string }) => <div role="dialog">{name}现状</div> }));

function context(chapterId: number, name: string): WritingContext {
  return { chapter_id: chapterId, chapter_title: '', recent_chapters: [], current_characters_known: true, current_characters: [{ name, summary: '已有角色摘要' }], pending_foreshadowing: [] };
}

describe('本章记忆卡片', () => {
  beforeEach(() => vi.clearAllMocks());

  it('显示真实人物摘要，点击后仍打开角色现状弹窗', async () => {
    vi.mocked(getWritingContext).mockResolvedValue(context(10, '林澈'));
    render(<MemoryDashboard storyId={134} chapterId={10} chapterNumber={3} />);
    expect(await screen.findByText('1 条人物记录')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /林澈.*已有角色摘要/ }));
    expect(screen.getByRole('dialog')).toHaveTextContent('林澈现状');
  });

  it('切章后忽略迟到的旧章请求，无章节时也不沿用上一章人物', async () => {
    let oldResolve!: (value: WritingContext) => void;
    vi.mocked(getWritingContext).mockImplementation((id) => id === 10
      ? new Promise((resolve) => { oldResolve = resolve; })
      : Promise.resolve(context(id, '新章角色')));
    const view = render(<MemoryDashboard storyId={134} chapterId={10} chapterNumber={3} />);
    await waitFor(() => expect(getWritingContext).toHaveBeenCalledWith(10));
    view.rerender(<MemoryDashboard storyId={134} chapterId={11} chapterNumber={4} />);
    await screen.findByText('新章角色');
    await act(async () => { oldResolve(context(10, '旧章角色')); });
    expect(screen.queryByText('旧章角色')).not.toBeInTheDocument();
    view.rerender(<MemoryDashboard storyId={134} chapterId={null} chapterNumber={null} />);
    await waitFor(() => expect(screen.queryByText('新章角色')).not.toBeInTheDocument());
  });

  it('人物记录未抽取时显示待同步，不把未知状态写成零人', async () => {
    vi.mocked(getWritingContext).mockResolvedValue({ ...context(10, ''), current_characters: [], current_characters_known: false });
    render(<MemoryDashboard storyId={134} chapterId={10} chapterNumber={3} />);
    expect(await screen.findByText('本章人物出场记录尚未同步。')).toBeInTheDocument();
    expect(screen.queryByText('0 条人物记录')).not.toBeInTheDocument();
  });

  it('章节刷新后升级与勘误入口各保留一组', async () => {
    vi.mocked(getWritingContext).mockResolvedValue({ ...context(10, '宁安'), memory_status: 'current' });
    const view = render(<MemoryDashboard storyId={148} chapterId={10} chapterNumber={1} />);
    await screen.findByText('宁安');
    view.rerender(<MemoryDashboard storyId={148} chapterId={10} chapterNumber={1} refreshKey={1} />);
    await waitFor(() => expect(screen.getAllByRole('button', { name: '记忆版本与升级' })).toHaveLength(1));
    expect(screen.getAllByRole('button', { name: '历史与恢复' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: /记忆勘误/ })).toHaveLength(1);
  });

  it('三张卡使用真实身份标签和环境数据，不显示角色消失预警', async () => {
    vi.mocked(getWritingContext).mockResolvedValue({
      ...context(10, '林澈'),
      current_characters: [{ name: '林澈', summary: '完整档案', display_summary: '正在停车场', role_tag: '主角' }],
      pending_foreshadowing: [{ uuid: 'seed-1', name: '旧信', summary: '信中的线索未解答', appeared_chapter: 2, age_chapters: 1 }],
      chapter_setting: { time: '早', location: '停车场', environment: '晨光铺在出口坡道上。', source: 'text' },
    });
    render(<MemoryDashboard storyId={134} chapterId={10} chapterNumber={3} />);
    expect(await screen.findByText('主角')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '本章出场人物' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '当前有效伏笔' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '时空与环境设定' })).toBeInTheDocument();
    expect(screen.getByText('伏笔 #1')).toBeInTheDocument();
    expect(screen.getByText('晨光铺在出口坡道上。')).toBeInTheDocument();
    expect(screen.queryByText('完整档案')).not.toBeInTheDocument();
    expect(screen.queryByText('角色消失预警')).not.toBeInTheDocument();
  });

  it('旧数据没有身份和环境时显示缺省状态，不填示例', async () => {
    vi.mocked(getWritingContext).mockResolvedValue(context(10, '未设身份的人物'));
    render(<MemoryDashboard storyId={134} chapterId={10} chapterNumber={3} />);
    expect(await screen.findByText('角色', { exact: true })).toBeInTheDocument();
    expect(screen.getByText('本章暂无环境记录。')).toBeInTheDocument();
    expect(screen.queryByText('主角', { exact: true })).not.toBeInTheDocument();
    expect(screen.queryByText('故人', { exact: true })).not.toBeInTheDocument();
  });

  it('同章重提取只改变记忆内容、数量不变时也刷新，且不需要外部刷新信号', async () => {
    vi.mocked(getGraphStatus).mockResolvedValue({ built: true, total_entities: 2,
      synced_chapter_numbers: [3], memory_revision: 'before' } as Awaited<ReturnType<typeof getGraphStatus>>);
    vi.mocked(getWritingContext).mockResolvedValue(context(10, '旧状态角色'));
    vi.useFakeTimers();
    const view = render(<MemoryDashboard storyId={134} chapterId={10} chapterNumber={3} />);
    try {
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(screen.getByText('旧状态角色')).toBeInTheDocument();
      vi.mocked(getGraphStatus).mockResolvedValue({ built: true, total_entities: 2,
        synced_chapter_numbers: [3], memory_revision: 'after' } as Awaited<ReturnType<typeof getGraphStatus>>);
      vi.mocked(getWritingContext).mockResolvedValue(context(10, '修正后的角色'));
      await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
      expect(screen.getByText('修正后的角色')).toBeInTheDocument();
      expect(screen.queryByText('旧状态角色')).not.toBeInTheDocument();
    } finally {
      view.unmount();
      vi.useRealTimers();
    }
  });

  it('未实名个体展示本章原句，不打开同职业的全书人物档案', async () => {
    vi.mocked(getWritingContext).mockResolvedValue({ ...context(10, ''), current_characters: [{
      name: '司机（第3章未实名）', display_name: '司机', summary: '', role_tag: '未实名',
      display_summary: '走到桥头', is_local_unresolved: true, local_evidence: '司机走到桥头。',
      local_aliases: ['姓陈'], observations_known: true,
    }] });
    render(<MemoryDashboard storyId={134} chapterId={10} chapterNumber={3} />);
    expect(await screen.findByText('司机')).toBeInTheDocument();
    expect(screen.getByText('未实名')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /未实名.*司机/ })).toBeDisabled();
    fireEvent.click(screen.getByText('查看本章原句'));
    expect(screen.getByText('司机走到桥头。')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
