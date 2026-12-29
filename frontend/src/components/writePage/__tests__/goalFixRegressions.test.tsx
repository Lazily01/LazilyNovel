import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import { parseIdeas } from '../../homePage/genWizard/StoryIdeaInput';
import { useAICard } from '../useAICard';
import { draftBodyToHtml } from '../assistant/useChatSend';
import { dedupeRepeatedQuestion } from '../assistant/MessageBubble';

vi.mock('sonner', () => ({ toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));
vi.mock('../editorConfig', () => ({ computeSelectionRect: () => ({ top: 0, left: 0, width: 100 }) }));
vi.mock('../../../lib/auth/authStore', () => ({
  authStore: { getState: () => ({ user: { has_active_text_endpoint: true } }) },
}));

describe('目标修复回归（项 3/5/7）', () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.mocked(toast.info).mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('parseIdeas 剥离「完整构想。」/「完整构想：」及「方向短名」占位', () => {
    const raw = [
      '【方向短名】完整构想。女法医林晚在无名女尸手心发现了自己的DNA，门外报案人正在敲门。',
      '【替身】完整构想：女记者潜入疯人院调查失踪妹妹，却发现自己才是病历上的本尊。',
      '【反转】完整构想：出租车司机每晚接到同一个乘客，目的地都是三年前的案发现场。',
    ].join('\n');
    const ideas = parseIdeas(raw, 3);
    expect(ideas).toHaveLength(3);
    expect(ideas[0].label).not.toBe('方向短名');
    for (const item of ideas) {
      expect(item.idea.startsWith('完整构想')).toBe(false);
      expect(item.idea.length).toBeGreaterThanOrEqual(15);
    }
    // 模型把【短名】当闭合标签在末尾重复写一次时不能报错
    const closing = parseIdeas([
      '【镜中人】完整构想：女法医顾澜剖开无名尸，掌心DNA竟与她完全吻合，报案人却在门外敲门。【镜中人】',
      '【身份窃贼】完整构想：法医苏晚发现尸体DNA与自己相同，而报案人正是失踪多年的冒名者。【身份窃贼】',
      '【时间褶皱】完整构想：法医林霜发现手心的DNA来自二十年前失踪的妹妹，父亲却在门外催火化。【时间褶皱】',
    ].join('\n'), 3);
    expect(closing).toHaveLength(3);
    expect(closing.every(x => !x.idea.includes('完整构想') && !x.idea.includes('【'))).toBe(true);
    const arr = parseIdeas(JSON.stringify([
      { label: '方向短名', idea: '完整构想。凌晨两点的便利店只收旧纸币。' },
      { label: '方向 B', idea: '完整构想：雨夜代驾接到的客人已经死亡三天。' },
    ]), 2);
    expect(arr[0].idea).toBe('凌晨两点的便利店只收旧纸币。');
    expect(arr[1].idea).toBe('雨夜代驾接到的客人已经死亡三天。');
  });

  it('续写中触发卸载/重挂载清理：sessionStorage 中断标记保留，新挂载弹出 toast 提醒', async () => {
    const storyId = 987654;
    const chapterId = 12345;
    const key = `lz:continuation:${storyId}:${chapterId}`;
    const controller = new AbortController();
    const aiWriter = {
      start: vi.fn(() => {
        // 与 streams.ts 一致：主动 abort 时不回调 onDone（catch 中 if ctrl.signal.aborted return）
        controller.signal.addEventListener('abort', () => {}, { once: true });
        return controller;
      }),
      abort: vi.fn(() => { controller.abort(); }),
    };

    const editor = {
      state: { selection: { from: 1, to: 1 }, doc: { content: { size: 10 }, textBetween: () => '雨夜代驾的结尾文字十五个字以上' } },
      getText: () => '雨夜代驾的结尾文字十五个字以上',
      getHTML: () => '<p>雨夜代驾的结尾文字十五个字以上</p>',
    };
    const makeProps = () => ({
      editorRef: { current: editor as never },
      lastPMSelectionRef: { current: null },
      aiWriter,
      storyId,
      chapterId,
      onMissingKey: vi.fn(),
    });

    const first = renderHook(() => useAICard(makeProps()));
    await act(async () => { await first.result.current.handleAI('continue'); });
    expect(sessionStorage.getItem(key)).toBe('1');

    // 组件卸载（等价浏览器刷新前卸载清理）
    unmountWithCleanup(first.unmount);
    expect(sessionStorage.getItem(key)).toBe('1');

    // 新页面挂载（toast.info 可能在 StrictMode 下被消费一次，标记被删但 toast 已弹）
    vi.mocked(toast.info).mockClear();
    const second = renderHook(() => useAICard(makeProps()));
    await waitFor(() => {
      expect(toast.info).toHaveBeenCalledWith(
        expect.stringContaining('上次续写中断了'),
        expect.anything(),
      );
    });
    // 模拟手动停止会清掉新一次标记
    await act(async () => { second.result.current.handleAbortAI(); });
    expect(sessionStorage.getItem(key)).toBeNull();
  });

  it('dedupeRepeatedQuestion 折叠整句自重复，保留正常多句文本', () => {
    expect(dedupeRepeatedQuestion('这句话怎么更有画面感？这句话怎么更有画面感？')).toBe('这句话怎么更有画面感？');
    expect(dedupeRepeatedQuestion('这句话怎么更有画面感？\n\n这句话怎么更有画面感？')).toBe('这句话怎么更有画面感？');
    expect(dedupeRepeatedQuestion('这句话怎么更有画面感？再举个例子。')).toBe('这句话怎么更有画面感？再举个例子。');
  });

  it('draftBodyToHtml 短剧逐行独立成段，小说按空行分段', () => {
    const script = '场 1 · 大厅 · 夜 · 内\n王桂芬（冷笑）：签字！\n△沈清霜拿起笔。';
    expect(draftBodyToHtml(script, '集')).toBe(
      '<p>场 1 · 大厅 · 夜 · 内</p><p>王桂芬（冷笑）：签字！</p><p>△沈清霜拿起笔。</p>',
    );
  });
});

function unmountWithCleanup(unmount: () => void) {
  unmount();
}
