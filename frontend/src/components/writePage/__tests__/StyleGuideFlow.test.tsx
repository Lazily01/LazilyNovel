import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import StyleMatchPicker from '../../homePage/genWizard/StyleMatchPicker';
import FirstChapterVibeBar from '../FirstChapterVibeBar';
import AssistantChatPanel from '../AssistantChatPanel';
import { extractStyle } from '../../../lib/api/writingContext';
import { tuneStoryStyle } from '../../../lib/api/styleSample';
import { listChapters } from '../../../lib/api/chapters';
import { getConversation, listConversations } from '../../../lib/api/conversations';
import { listLLMEndpoints } from '../../../lib/api';

vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), info: vi.fn() }) }));

vi.mock('../../../lib/api/writingContext', () => ({
  extractStyle: vi.fn(),
}));

vi.mock('../../../lib/api/styleSample', () => ({
  tuneStoryStyle: vi.fn(),
  getStoryStyle: vi.fn().mockResolvedValue({ constraint: {} }),
}));

vi.mock('../../../lib/api/chapters', () => ({
  listChapters: vi.fn(),
  createNextChapter: vi.fn(),
  deleteChapter: vi.fn(),
  listChapterRevisions: vi.fn(),
  restoreChapterRevision: vi.fn(),
  saveChapterContent: vi.fn(),
}));

vi.mock('../../../lib/api/conversations', () => ({
  listConversations: vi.fn(),
  createConversation: vi.fn(),
  deleteConversation: vi.fn(),
  getConversation: vi.fn(),
  getLatestConversationTurn: vi.fn().mockResolvedValue(null),
  startConversationTurn: vi.fn(),
  stopConversationTurn: vi.fn(),
  streamConversationTurn: vi.fn(),
  streamConversationTurnLive: vi.fn(),
  isActiveConversationTurn: vi.fn().mockReturnValue(false),
}));

vi.mock('../../../lib/api', () => ({
  listLLMEndpoints: vi.fn().mockResolvedValue([]),
  resolveChatEndpoint: vi.fn(),
}));

vi.mock('../StyleTemplateModal', () => ({
  default: () => null,
}));

const PACKS = [
  {
    id: 'tomato-fast',
    kind: 'styles' as const,
    name: '番茄快节奏',
    featured: true,
    featured_order: 1,
    voice_family_name: '热爽短打',
    sample_excerpt: '「谁啊？大晚上砸门催命呢？」陈默一把拉开门。',
  },
  {
    id: 'guyan-elegant',
    kind: 'styles' as const,
    name: '古言雅致',
    featured: true,
    featured_order: 2,
    voice_family_name: '古典雅致',
    sample_excerpt: '廊外夜雨敲瓦，铜漏刚走过三更。',
  },
  {
    id: 'xianxia-classical',
    kind: 'styles' as const,
    name: '古典仙侠',
    featured: false,
    voice_family_name: '古典雅致',
  },
];

describe('StyleMatchPicker', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('展示精选声线、同题试读，且支持展开更多细分题材', () => {
    const onSelectPack = vi.fn();
    render(
      <StyleMatchPicker
        style="番茄快节奏"
        stylePackId="tomato-fast"
        stylePacks={PACKS}
        activeStylePack={PACKS[0]}
        customStyleConstraint={null}
        onSelectPack={onSelectPack}
        onClearPack={vi.fn()}
        onCustomStyleChange={vi.fn()}
      />,
    );

    expect(screen.getByText('同题试读 · 雨夜敲门')).toBeInTheDocument();
    expect(screen.getByText(/大晚上砸门催命/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '古典仙侠' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /更多细分题材/ }));
    fireEvent.click(screen.getByRole('button', { name: '古典仙侠' }));
    expect(onSelectPack).toHaveBeenCalledWith(expect.objectContaining({ id: 'xianxia-classical' }));
  });

  it('切到「贴样章学文风」可调用 extractStyle 并回传配方', async () => {
    const onCustomStyleChange = vi.fn();
    vi.mocked(extractStyle).mockResolvedValue({
      ok: true,
      constraint: {
        tone: '冷峻短句',
        pacing: '快切动作推剧情',
        taboos: ['少用比喻'],
      },
    });

    render(
      <StyleMatchPicker
        style="番茄快节奏"
        stylePackId="tomato-fast"
        stylePacks={PACKS}
        activeStylePack={PACKS[0]}
        customStyleConstraint={null}
        onSelectPack={vi.fn()}
        onClearPack={vi.fn()}
        onCustomStyleChange={onCustomStyleChange}
      />,
    );

    fireEvent.click(screen.getByRole('tab', { name: /贴样章学文风/ }));
    const textarea = screen.getByLabelText('样章文本');
    fireEvent.change(textarea, {
      target: { value: '铁门外又响了三声，不急不缓，间隔一样长。周起拧紧保温杯盖，把桌上的旧账本翻盖过去，起身去摸门后的铁棍。外头雨不大，风却一直往走廊里灌。' },
    });
    fireEvent.click(screen.getByRole('button', { name: '提取文风配方' }));

    await waitFor(() => expect(extractStyle).toHaveBeenCalled());
    expect(onCustomStyleChange).toHaveBeenCalledWith(expect.objectContaining({ tone: '冷峻短句' }));
  });
});

describe('FirstChapterVibeBar', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('点选微调项调用 style-tune 并提供顺手微调第 1 章入口', async () => {
    vi.mocked(tuneStoryStyle).mockResolvedValue({
      ok: true,
      constraint: { vibe_confirmed: true, tuning_rules: ['口语与人味加重'] },
      added_rule: '口语与人味加重：允许生活化吐槽',
    });
    const onConfirmed = vi.fn();
    const onApply = vi.fn();

    render(
      <FirstChapterVibeBar
        storyId={99}
        visible
        onConfirmed={onConfirmed}
        onApplyToFirstChapter={onApply}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '口语人味再重些' }));
    await waitFor(() => expect(tuneStoryStyle).toHaveBeenCalledWith(99, { preset_key: 'more_colloquial' }));
    expect(await screen.findByText(/已记录微调：/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /顺手微调第 1 章/ }));
    expect(onApply).toHaveBeenCalledWith('口语与人味加重：允许生活化吐槽');
    expect(onConfirmed).toHaveBeenCalledTimes(1);
  });

  it('点击「味道很对，按这写」锁定文风并收起条幅', async () => {
    vi.mocked(tuneStoryStyle).mockResolvedValue({
      ok: true,
      constraint: { vibe_confirmed: true },
      added_rule: '',
    });
    const onConfirmed = vi.fn();

    render(<FirstChapterVibeBar storyId={99} visible onConfirmed={onConfirmed} />);
    fireEvent.click(screen.getByRole('button', { name: '味道很对，按这写' }));

    await waitFor(() => expect(tuneStoryStyle).toHaveBeenCalledWith(99, { preset_key: 'confirm_good' }));
    expect(onConfirmed).toHaveBeenCalledTimes(1);
  });
});

describe('AssistantChatPanel 精简底栏', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listLLMEndpoints).mockResolvedValue([]);
    vi.mocked(listConversations).mockResolvedValue([
      { id: 5, story_id: 42, title: '主线会话', message_count: 0, created_at: '2026-12-06T00:00:00Z', updated_at: '2026-12-06T00:00:00Z' },
    ]);
    vi.mocked(getConversation).mockResolvedValue({
      id: 5,
      story_id: 42,
      title: '主线会话',
      messages: [],
    });
    vi.mocked(listChapters).mockResolvedValue([]);
  });

  it('底栏不残留「写前3行 / 看戏眼」按钮，只留核心控件', async () => {
    render(
      <AssistantChatPanel
        storyId={42}
        currentChapterNumber={1}
        getChapterContent={() => ''}
      />,
    );

    expect(await screen.findByRole('button', { name: '选择文风模板' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '发送给懒懒' })).toBeInTheDocument();
    expect(screen.queryByText(/写前3行|看戏眼/)).not.toBeInTheDocument();
  });
});
