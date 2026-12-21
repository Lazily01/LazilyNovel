/**
 * 写作页右侧 AI 助手（RightAssistant）的 zustand store。
 *
 * 收敛 RightAssistant 原来的 ~22 个 props 与多套信号协议：
 * - 下行（WritePage → 面板）：session 会话数据 + pendingAskQuote / autoSendChat
 * - 上行（面板 → WritePage/App）：actions 事件（WritePage 挂载时 bindActions 一次）
 * - 面板自身 UI：activeTab / activePanel
 *
 * RightAssistant 组件只剩 collapsed / mobile / onToggle 三个布局壳 props。
 */
import { create } from 'zustand';

import type { AiWriteInfo, ChatQuote } from './AssistantChatPanel';
import type { RecallResult } from './useWritingRecall';

export type AssistantTab = 'analysis' | 'chat';
export type ChatSubTab = 'chat' | 'outline' | 'review';
export type DraftMode = 'confirm' | 'direct';

export interface PostWriteNudge {
  writtenCount: number;
  writtenChars: number;
  threshold: number;
  hasOutline: boolean;
  mode: 'generate' | 'revise';
}

/** 面板上行事件：WritePage bindActions 注入，面板按需调用（均可选，测试可留空）。 */
export interface AssistantActions {
  onGoToSettings?: () => void;
  onOpenWorld?: (tab?: string) => void;
  onRecallCharacter?: (name: string) => void;
  onChaptersChanged?: (info?: AiWriteInfo) => void;
  onAskQuoteConsumed?: () => void;
  onWriteStart?: (chapterNumber: number | null) => void;
  onWriteDelta?: (text: string) => void;
  onWriteEnd?: (reload?: boolean) => void;
  onV2DraftCommit?: (chapterNumber: number, plainText: string) => void;
  onLocateQuote?: (quote: string) => void;
  onApplyParagraphDiff?: (before: string, after: string) => boolean;
  onOpenCharacters?: () => void;
  onMemoryCorrected?: () => void;
  onStyleTemplateChanged?: (templateId: number | null) => void;
  onOpenPostInterview?: () => void;
  onSnoozePostNudge?: (nextThreshold: number) => void;
  onDismissPostNudge?: () => void;
}

/** 面板下行会话数据：WritePage 按字段粒度 setSession 同步。 */
export interface AssistantSession {
  /**
   * 当前会话所属作品 id。
   * `null` = 尚无会话（写作页挂载完成前）。**不要用 0 当哨兵值** ——
   * 0 会被下游当成合法 id，导致 `/api/stories/0/...` 一连串 404（2026-09-12 修）。
   */
  storyId: number | null;
  getChapterContent: () => string;
  currentChapterId: number | null;
  currentChapterNumber: number | null;
  recall: RecallResult | null;
  recallLoading: boolean;
  /** 写完章后递增：记忆 Tab 收到后轮询图谱状态并自动刷新 */
  graphRefreshKey: number;
  /** 当前作品已应用的风格模板 id（null=默认规则） */
  currentStyleTemplateId: number | null;
  /** 写满 3~5 章后的「基于前文访谈定大纲」提示状态 */
  postWriteNudge: PostWriteNudge | null;
}

const EMPTY_SESSION: AssistantSession = {
  storyId: null,
  getChapterContent: () => '',
  currentChapterId: null,
  currentChapterNumber: null,
  recall: null,
  recallLoading: false,
  graphRefreshKey: 0,
  currentStyleTemplateId: null,
  postWriteNudge: null,
};

interface AssistantStore {
  /** 面板 UI ── */
  activeTab: AssistantTab;
  setActiveTab: (tab: AssistantTab) => void;
  /** 对话面板内子视图：对话 / 写前短细纲 / 举证审稿 */
  chatSubTab: ChatSubTab;
  setChatSubTab: (tab: ChatSubTab) => void;
  /** 写章流程模式：先确认细纲 / 一键直出 */
  draftMode: DraftMode;
  setDraftMode: (mode: DraftMode) => void;
  /** 从蓝图弹窗跳转过来时指定要生成短细纲的章节号 */
  outlineTriggerNonce: number;
  requestShortOutline: (chapterNumber?: number) => void;
  /** 读后访谈/蓝图提交后递增：通知 v2 面板刷新状态与角色列表 */
  blueprintRevision: number;
  bumpBlueprintRevision: () => void;
  /** 记忆 Tab 内打开的「更多分析」子面板 key（详情弹窗用） */
  activePanel: string | null;
  setActivePanel: (panel: string | null) => void;
  /** pendingAskQuote 到来时切到对话 Tab */
  openChatTab: () => void;
  // ── 下行：会话数据 ──
  session: AssistantSession;
  setSession: (patch: Partial<AssistantSession>) => void;
  // ── 上行：事件 ──
  actions: AssistantActions;
  bindActions: (actions: AssistantActions) => void;
  // ── 引用流 / 向导自动发送 ──
  pendingAskQuote: ChatQuote | null;
  setPendingAskQuote: (quote: ChatQuote | null) => void;
  autoSendChat: string | null;
  setAutoSendChat: (message: string | null) => void;
}

export const useAssistantStore = create<AssistantStore>((set) => ({
  activeTab: 'chat',
  setActiveTab: (tab) => set({ activeTab: tab }),
  chatSubTab: 'chat',
  setChatSubTab: (chatSubTab) => set({ chatSubTab }),
  draftMode: (() => {
    try {
      return localStorage.getItem('lazily.v2.draft-mode') === 'direct' ? 'direct' : 'confirm';
    } catch {
      return 'confirm';
    }
  })(),
  setDraftMode: (draftMode) => {
    try { localStorage.setItem('lazily.v2.draft-mode', draftMode); } catch { /* ignore */ }
    set({ draftMode });
  },
  outlineTriggerNonce: 0,
  requestShortOutline: () => set((s) => ({
    activeTab: 'chat',
    activePanel: null,
    chatSubTab: 'outline',
    outlineTriggerNonce: s.outlineTriggerNonce + 1,
  })),
  blueprintRevision: 0,
  bumpBlueprintRevision: () => set((s) => ({ blueprintRevision: s.blueprintRevision + 1 })),
  activePanel: null,
  setActivePanel: (panel) => set({ activePanel: panel }),
  openChatTab: () => set({ activeTab: 'chat', activePanel: null }),
  session: EMPTY_SESSION,
  setSession: (patch) => set((s) => ({ session: { ...s.session, ...patch } })),
  actions: {},
  bindActions: (actions) => set({ actions }),
  pendingAskQuote: null,
  setPendingAskQuote: (quote) => set({ pendingAskQuote: quote }),
  autoSendChat: null,
  setAutoSendChat: (message) => set({ autoSendChat: message }),
}));

/** 测试 / 卸载时重置：清空会话数据与事件绑定，避免跨用例串状态。 */
export function resetAssistantStore(): void {
  useAssistantStore.setState({
    activeTab: 'chat',
    chatSubTab: 'chat',
    activePanel: null,
    outlineTriggerNonce: 0,
    blueprintRevision: 0,
    session: EMPTY_SESSION,
    actions: {},
    pendingAskQuote: null,
    autoSendChat: null,
  });
}
