import { beforeEach, describe, expect, it, vi } from 'vitest';

import { resetAssistantStore, useAssistantStore } from '../assistantStore';

// ChatQuote 形状（AssistantChatPanel 导出的类型）：text/from/to/capturedAt
const QUOTE = { text: '引用文本', from: 1, to: 5, capturedAt: Date.now() };

describe('assistantStore', () => {
  beforeEach(() => {
    resetAssistantStore();
  });

  it('初始状态：chat Tab、空会话、空 actions', () => {
    const s = useAssistantStore.getState();
    expect(s.activeTab).toBe('chat');
    expect(s.activePanel).toBeNull();
    expect(s.session.storyId).toBeNull();
    expect(s.session.getChapterContent()).toBe('');
    expect(s.actions).toEqual({});
    expect(s.pendingAskQuote).toBeNull();
    expect(s.autoSendChat).toBeNull();
  });

  it('setSession 浅合并：只覆盖传入键，其余键保留', () => {
    const s0 = useAssistantStore.getState();
    s0.setSession({ storyId: 7, graphRefreshKey: 2 });
    const s1 = useAssistantStore.getState().session;
    expect(s1.storyId).toBe(7);
    expect(s1.graphRefreshKey).toBe(2);
    // 未传入的键不被覆盖（getChapterContent 仍是默认实现）
    expect(s1.getChapterContent).toBe(s0.session.getChapterContent);
    expect(s1.currentChapterId).toBeNull();
  });

  it('bindActions 绑定后可用，再次 bind 整体替换', () => {
    const onWriteStart = vi.fn();
    const onGoToSettings = vi.fn();
    useAssistantStore.getState().bindActions({ onWriteStart });
    expect(useAssistantStore.getState().actions.onWriteStart).toBe(onWriteStart);

    useAssistantStore.getState().bindActions({ onGoToSettings });
    expect(useAssistantStore.getState().actions.onGoToSettings).toBe(onGoToSettings);
    // 替换语义：旧 actions 不再存在
    expect(useAssistantStore.getState().actions.onWriteStart).toBeUndefined();
  });

  it('pendingAskQuote / autoSendChat 设置与清空', () => {
    useAssistantStore.getState().setPendingAskQuote(QUOTE);
    expect(useAssistantStore.getState().pendingAskQuote).toEqual(QUOTE);
    useAssistantStore.getState().setPendingAskQuote(null);
    expect(useAssistantStore.getState().pendingAskQuote).toBeNull();

    useAssistantStore.getState().setAutoSendChat('生成第一章');
    expect(useAssistantStore.getState().autoSendChat).toBe('生成第一章');
    useAssistantStore.getState().setAutoSendChat(null);
    expect(useAssistantStore.getState().autoSendChat).toBeNull();
  });

  it('openChatTab 从分析 Tab 切回对话并清空子面板', () => {
    useAssistantStore.getState().setActiveTab('analysis');
    useAssistantStore.getState().setActivePanel('outline');
    useAssistantStore.getState().openChatTab();
    expect(useAssistantStore.getState().activeTab).toBe('chat');
    expect(useAssistantStore.getState().activePanel).toBeNull();
  });

  it('resetAssistantStore 清除跨用例脏状态', () => {
    useAssistantStore.getState().setSession({ storyId: 99 });
    useAssistantStore.getState().setPendingAskQuote(QUOTE);
    useAssistantStore.getState().bindActions({ onWriteStart: vi.fn() });
    resetAssistantStore();
    const s = useAssistantStore.getState();
    expect(s.session.storyId).toBeNull();
    expect(s.pendingAskQuote).toBeNull();
    expect(s.actions).toEqual({});
  });
});
