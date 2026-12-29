/**
 * 写作页右侧栏的「AI 对话」Tab 内容。
 *
 * 设计（产品）：
 * - 对话按故事持久化（ai_conversations 表）：断断续续写作时跨天保留
 * - 会话标题由后端 AI 根据首条消息自动总结
 * - 引用气泡：选中文字 → 浮气泡点「询问」→ 以引用形式承接
 *
 * 结构：本文件只保留对话列表/会话切换/渲染编排；发送流（SSE）、
 * 消息气泡、大纲弹窗、输入栏已拆到 ./assistant/ 子模块。
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  Check,
  ChevronDown,
  FileText,
  FilePlus,
  FileSearch,
  History,
  Loader2,
  MessageCircle,
  PenLine,
  Plus,
  Quote,
  ShieldCheck,
  Trash2,
  Undo2,
  Users,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../../lib/errors';
import {
  listConversations,
  createConversation,
  deleteConversation,
  getConversation,
  type ConversationSummary,
  type ConversationMessage,
} from '../../lib/api/conversations';
import { listChapters } from '../../lib/api/chapters';
import StyleTemplateModal from './StyleTemplateModal';
import ComposerBar from './assistant/ComposerBar';
import MessageBubble from './assistant/MessageBubble';
import ChapterV2Panel from './ChapterV2Panel';
import { useAssistantStore } from './assistantStore';
import { useChatSend } from './assistant/useChatSend';
import { shortTitle, toolLabel, QUOTE_PREVIEW_MAX } from './assistant/utils';
import type { AiWriteInfo, ChatQuote } from './assistant/types';

import type { PostWriteNudge } from './assistantStore';
import './post-write-interview.css';

// 对外契约：WritePage / AssistantPanels 的既有导入路径不变
export { textToHtml } from './assistant/utils';
export type { AiWriteInfo, ChatQuote } from './assistant/types';

interface Props {
  /** 当前故事 id（对话按故事持久化） */
  storyId: number;
  /** 从父级（WritePage）传入的待处理"询问"引用：变化时插入新的引用气泡到输入框上方 */
  pendingQuote?: ChatQuote | null;
  /** 引用消费完毕通知父级清空 pending */
  onQuoteConsumed?: () => void;
  /**
   * 取当前正文（章节内容）。AI 调用时把它作为 context 传给后端。
   */
  getChapterContent?: () => string;
  /** 当前正在编辑的章节 id / 章节号（「追加到当前章节」与编辑器重载用） */
  currentChapterId?: number | null;
  currentChapterNumber?: number | null;
  /**
   * AI 通过工具写入章节后（create_chapter / append_to_chapter / rewrite_chapter）通知父级。
   */
  onChaptersChanged?: (info?: AiWriteInfo) => void;
  /**
   * 面板加载完成后自动发送的首条消息（AI 向导落地后驱动对话撰写第一章）。
   * 自动发送会新建会话（不混入旧对话），发送一次后即消费。
   */
  autoSend?: string | null;
  onAutoSendConsumed?: () => void;
  /**
   * 写引擎（write_chapter）流式事件 → 父级把正文实时流入编辑器：
   * onWriteStart：开始写第 N 章（切到该章准备接收）；
   * onWriteDelta：正文增量；
   * onWriteEnd(reload?)：写完收起；reload=true 表示写入失败，编辑器需回滚重载。
   */
  onWriteStart?: (chapterNumber: number | null) => void;
  onWriteDelta?: (text: string) => void;
  onWriteEnd?: (reload?: boolean) => void;
  onLocateQuote?: (quote: string) => void;
  onApplyParagraphDiff?: (before: string, after: string) => boolean;
  /** 当前作品已应用的风格模板 id（null=默认规则） */
  currentStyleTemplateId?: number | null;
  /** 风格模板应用完成（选中/取消）后通知父级 */
  onStyleTemplateChanged?: (templateId: number | null) => void;
  /** 写满前 3~5 章后在 AI 输入框上方浮出的梳理大纲提示 */
  postWriteNudge?: PostWriteNudge | null;
  onOpenPostInterview?: () => void;
  onSnoozePostNudge?: (nextThreshold: number) => void;
  onDismissPostNudge?: () => void;
}

function conversationGroupLabel(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '更早';
  const today = new Date();
  const localToday = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const localDate = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  const days = Math.floor((localToday.getTime() - localDate.getTime()) / 86_400_000);
  if (days <= 0) return '今天';
  if (days === 1) return '昨天';
  if (days < 7) return '近 7 天';
  return '更早';
}

export default function AssistantChatPanel({
  storyId,
  pendingQuote,
  onQuoteConsumed,
  getChapterContent,
  currentChapterId,
  currentChapterNumber,
  onChaptersChanged,
  autoSend,
  onAutoSendConsumed,
  onWriteStart,
  onWriteDelta,
  onWriteEnd,
  onLocateQuote,
  onApplyParagraphDiff,
  currentStyleTemplateId,
  onStyleTemplateChanged,
  postWriteNudge,
  onOpenPostInterview,
  onSnoozePostNudge,
  onDismissPostNudge,
}: Props) {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<number | null>(null);
  const [convListOpen, setConvListOpen] = useState(false);
  const [creatingConversation, setCreatingConversation] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [deletingConversationId, setDeletingConversationId] = useState<number | null>(null);
  const [resumeNonce, setResumeNonce] = useState(0);
  const unit = useAssistantStore(s => s.session.isScript ? '集' : '章');
  const chatSubTab = useAssistantStore((s) => s.chatSubTab);
  const setChatSubTab = useAssistantStore((s) => s.setChatSubTab);
  const onInsertReply = useAssistantStore((s) => s.actions.onInsertReply);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [input, setInput] = useState('');
  const [activeQuote, setActiveQuote] = useState<ChatQuote | null>(null);
  const [loading, setLoading] = useState(true);
  const activeTitle = conversations.find((conversation) => conversation.id === activeConvId)?.title ?? '新对话';
  const groupedConversations = useMemo(() => {
    const groups = new Map<string, ConversationSummary[]>();
    for (const conversation of conversations) {
      const label = conversationGroupLabel(conversation.updated_at);
      const rows = groups.get(label) ?? [];
      rows.push(conversation);
      groups.set(label, rows);
    }
    return [...groups.entries()];
  }, [conversations]);
  // 工具过程折叠行展开状态 / 报告全文展开
  const [traceOpen, setTraceOpen] = useState(false);
  const [traceReportFull, setTraceReportFull] = useState<Record<number, boolean>>({});
  const [showScrollDown, setShowScrollDown] = useState(false);
  // 风格模板弹窗
  const [styleModalOpen, setStyleModalOpen] = useState(false);
  // 当前风格模板名（选中后按钮展示）；挂载时若已有应用的模板，拉一次名字补上
  const bookStyleName = useAssistantStore((s) => s.session.storyId === storyId ? s.session.bookStyleName : undefined);
  const [template, setTemplate] = useState<{ storyId: number; id: number; name: string } | null>(null);
  const styleTemplateName = template?.storyId === storyId && template.id === currentStyleTemplateId ? template.name : null;
  useEffect(() => {
    if (currentStyleTemplateId == null || styleTemplateName != null) return;
    let cancelled = false;
    void (async () => {
      try {
        const { listPromptTemplates } = await import('../../lib/api/promptTemplates');
        const scopes = ['public', 'favorites', 'mine'] as const;
        for (const s of scopes) {
          const rows = await listPromptTemplates(s);
          const found = rows.find((r) => r.id === currentStyleTemplateId);
          if (found && !cancelled) { setTemplate({ storyId, id: found.id, name: found.name }); return; }
        }
      } catch { /* 取不到名字就保持默认文案 */ }
    })();
    return () => { cancelled = true; };
  }, [storyId, currentStyleTemplateId, styleTemplateName]);
  // 切换作品时关闭弹窗并清掉上一作品的模板名，避免旧状态带进新书
  useEffect(() => {
    setStyleModalOpen(false);
    setTemplate(null);
  }, [storyId]);

  const lastQuoteRef = useRef<number | null>(null);
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const convMenuRef = useRef<HTMLDivElement | null>(null);
  const stickToBottomRef = useRef(true);
  const storyIdRef = useRef(storyId);
  storyIdRef.current = storyId;
  // 自动发送（AI 向导落地）：渲染期同步入 ref，保证 storyId effect 里
  // loadConversations 能读到（不打开旧会话），发送一次后 doneRef 防重。
  const autoSendRef = useRef<string | null>(null);
  const autoSendDoneRef = useRef(false);
  const lastHandledAutoSendRef = useRef<string | null>(null);
  const initialAutoWriteDoneRef = useRef(false);
  // 自动开写两次都没写出正文 → 常驻横幅（含原消息，供一键重试）
  const [autoWriteStuck, setAutoWriteStuck] = useState<string | null>(null);
  if (autoSend && !autoSendDoneRef.current) {
    autoSendRef.current = autoSend;
  }

  const [conversationModels, setConversationModels] = useState<Record<string, number>>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem('lazily.conversation-models') ?? '{}');
      if (!saved || typeof saved !== 'object' || Array.isArray(saved)) return {};
      return Object.fromEntries(Object.entries(saved).filter(([, value]) => typeof value === 'number' && Number.isInteger(value) && value > 0)) as Record<string, number>;
    } catch { return {}; }
  });
  useEffect(() => {
    try { localStorage.setItem('lazily.conversation-models', JSON.stringify(conversationModels)); }
    catch { toast.error('模型选择未能保存到本机，刷新后需重新选择'); }
  }, [conversationModels]);
  const modelKey = `${storyId}:${activeConvId ?? 'new'}`;
  const modelSelectionRef = useRef<number | undefined>(undefined);
  modelSelectionRef.current = conversationModels[modelKey];

  // 发送/流式核心：SSE 接收、工具过程、撤销、兜底保存
  const chat = useChatSend({
    getEndpointId: () => modelSelectionRef.current,
    storyId,
    getChapterContent,
    currentChapterId,
    currentChapterNumber,
    onWriteStart,
    onWriteDelta,
    onWriteEnd,
    onChaptersChanged,
    setMessages,
    setConversations,
    setActiveConvId: (next) => {
      if (typeof next === 'number' && activeConvId === null && modelSelectionRef.current !== undefined) {
        const selected = modelSelectionRef.current;
        setConversationModels(prev => ({...prev, [`${storyId}:${next}`]: selected}));
      }
      setActiveConvId(next);
    },
    getActiveConvId: () => activeConvId,
    getQuote: () => activeQuote,
    onQuoteSent: () => setActiveQuote(null),
    onMessageAccepted: (content) => {
      setInput((draft) => draft.trim() === content ? '' : draft);
    },
  });
  const { sending, toolStatus, toolSteps, artifacts, reset: resetChat } = chat;
  const resumeChatRef = useRef(chat.resume);
  resumeChatRef.current = chat.resume;

  const openConversation = useCallback(async (convId: number) => {
    const requestedStoryId = storyIdRef.current;
    try {
      const detail = await getConversation(convId);
      if (storyIdRef.current !== requestedStoryId) return;
      resetChat(); // 清空上一会话的流式状态与工件，避免残留污染
      setActiveConvId(detail.id);
      setMessages(detail.messages);
      setResumeNonce((value) => value + 1);
      setConvListOpen(false);
    } catch (err) {
      toast.error(errorMessage(err, '加载对话失败'));
    }
  }, []);

  const handleNewConversation = useCallback(async () => {
    if (creatingConversation || sending) return;
    setCreatingConversation(true);
    try {
      const conv = await createConversation(storyId);
      resetChat();
      setConversations((prev) => [conv, ...prev.filter((item) => item.id !== conv.id)]);
      setActiveConvId(conv.id);
      setMessages([]);
      setConvListOpen(false);
      setInput('');
      queueMicrotask(() => inputRef.current?.focus());
    } catch (err) {
      toast.error(errorMessage(err, '新建对话失败'));
    } finally {
      setCreatingConversation(false);
    }
  }, [creatingConversation, resetChat, sending, storyId]);

  const handleDeleteConversation = useCallback(async (conversationId: number) => {
    if (deletingConversationId !== null) return;
    setDeletingConversationId(conversationId);
    try {
      await deleteConversation(conversationId);
      const remaining = conversations.filter((conversation) => conversation.id !== conversationId);
      setConversations(remaining);
      setConfirmDeleteId(null);
      if (activeConvId === conversationId) {
        resetChat();
        setActiveConvId(null);
        setMessages([]);
        if (remaining.length > 0) {
          await openConversation(remaining[0].id);
        }
      }
      toast.success('对话已删除');
    } catch (err) {
      toast.error(errorMessage(err, '删除对话失败'));
    } finally {
      setDeletingConversationId(null);
    }
  }, [activeConvId, conversations, deletingConversationId, openConversation, resetChat]);

  // 加载会话列表 + 自动打开最近一个
  const loadConversations = useCallback(async (openLatest: boolean) => {
    const requestedStoryId = storyId;
    try {
      const list = await listConversations(storyId);
      if (storyIdRef.current !== requestedStoryId) return;
      setConversations(list);
      if (openLatest && list.length > 0) {
        await openConversation(list[0].id);
      }
    } catch {
      // 后端不可用时保持空状态
    } finally {
      setLoading(false);
    }
  }, [storyId, openConversation]);

  useEffect(() => {
    chat.reset();
    stickToBottomRef.current = true;
    setLoading(true);
    setMessages([]);
    setActiveConvId(null);
    setActiveQuote(null);
    setConvListOpen(false);
    lastQuoteRef.current = null;
    autoSendDoneRef.current = false;
    lastHandledAutoSendRef.current = null;
    void loadConversations(!autoSendRef.current);

  }, [storyId, loadConversations]);

  // 重新打开会话只重新附着观察者，不会重发模型请求。
  useEffect(() => {
    if (loading || activeConvId == null) return;
    void resumeChatRef.current(activeConvId, messages);
    // 消息内容更新不应重新附着；只在会话/故事切换或主动重开时运行。
  }, [activeConvId, loading, resumeNonce, storyId]);

  useEffect(() => {
    if (!convListOpen) return;
    const closeForPointer = (event: PointerEvent) => {
      if (!convMenuRef.current?.contains(event.target as Node)) setConvListOpen(false);
    };
    const closeForEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setConvListOpen(false);
    };
    document.addEventListener('pointerdown', closeForPointer);
    document.addEventListener('keydown', closeForEscape);
    return () => {
      document.removeEventListener('pointerdown', closeForPointer);
      document.removeEventListener('keydown', closeForEscape);
    };
  }, [convListOpen]);

  useEffect(() => {
    if (!convListOpen) setConfirmDeleteId(null);
  }, [convListOpen]);

  useEffect(() => {
    if (sending) setConvListOpen(false);
  }, [sending]);

  useEffect(() => { setActiveQuote(null); }, [currentChapterId]);

  // 接收来自 SelectionAIBubble 的"询问"事件（capturedAt 去重）
  useEffect(() => {
    if (!pendingQuote) return;
    if (lastQuoteRef.current === pendingQuote.capturedAt) return;
    lastQuoteRef.current = pendingQuote.capturedAt;
    setChatSubTab('chat');
    setActiveQuote(pendingQuote);
    onQuoteConsumed?.();
    queueMicrotask(() => inputRef.current?.focus());
  }, [pendingQuote, onQuoteConsumed]);

  // 自动滚到底
  useLayoutEffect(() => {
    const el = scrollerRef.current;
    if (el && stickToBottomRef.current) {
      el.scrollTop = el.scrollHeight;
      setShowScrollDown(false);
    }
  }, [messages, sending]);

  // 流式 Markdown 和工具状态会在字符更新后再次改变布局；观察内容树，
  // 在下一帧跟随底部，避免只在 messages 变化时滚动造成的中途跳动。
  useEffect(() => {
    const el = scrollerRef.current;
    if (!el) return;
    let frame: number | null = null;
    const followBottom = () => {
      if (!stickToBottomRef.current || frame !== null) return;
      frame = requestAnimationFrame(() => {
        frame = null;
        if (!stickToBottomRef.current) return;
        el.scrollTop = el.scrollHeight;
      });
    };

    const mutation = new MutationObserver(followBottom);
    mutation.observe(el, { childList: true, subtree: true, characterData: true });
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(followBottom);
    resize?.observe(el);
    for (const child of el.children) resize?.observe(child);

    return () => {
      mutation.disconnect();
      resize?.disconnect();
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, []);

  // AI 向导落地：会话列表加载完成后自动发送首条消息（新建会话 + 驱动对话写第1章）
  // 之后的章节由作者在对话里手动指挥（“生成第二章”“继续写”等），不自动接力。
  const send = chat.send;
  const autoRetryRef = useRef(false);

  /** 第 1 章还是空的吗（自动开写自检用）。自检本身失败按「有内容」处理，不误报。
   *
   * 判据用章节列表的 novel_content（服务端已落库的正文）——**列表不带 word_count**，
   * 之前这里读的是不存在的字段，恒为 0，等于只看编辑器内存里的文本。 */
  const firstChapterEmpty = useCallback(async () => {
    try {
      const chs = await listChapters(storyId);
      const hasText = chs.some(
        (c) => String(c.novel_content ?? '').replace(/<[^>]+>/g, '').trim().length > 0,
      );
      if (hasText) return false;
    } catch {
      return false;
    }
    const text = String(getChapterContent?.() ?? '').replace(/<[^>]+>/g, '').trim();
    return !text;
  }, [storyId, getChapterContent]);

  useEffect(() => {
    if (!autoSend) {
      lastHandledAutoSendRef.current = null;
      return;
    }
    if (lastHandledAutoSendRef.current === autoSend) return;
    lastHandledAutoSendRef.current = autoSend;
    setChatSubTab('chat');
    autoSendDoneRef.current = true;
    autoSendRef.current = null;
    const msg = autoSend;
    const shouldRetryEmptyCh1 = !initialAutoWriteDoneRef.current && /写第\s*1\s*章/.test(msg);
    initialAutoWriteDoneRef.current = true;
    setTimeout(() => {
      onAutoSendConsumed?.();
      void (async () => {
        if (!(await send(msg))) return;
        // 发完自检：目标章仍是空的（生成长文被中断的典型表现）→ 自动重试一次
        if (!shouldRetryEmptyCh1 || autoRetryRef.current) return;
        autoRetryRef.current = true;
        if (!(await firstChapterEmpty())) return;
        toast('第 1 章看来没写出来，正在重试一次…');
        if (!(await send(msg))) return;
        if (await firstChapterEmpty()) {
          // 二次仍空：不再静默收场。横幅常驻输入框上方，作者一键重试或直接说句话
          setAutoWriteStuck(msg);
          toast.error('自动开写没能写出第 1 章正文，可在下方点「重试开写」');
        }
      })();
    }, 600);
  }, [autoSend, send, firstChapterEmpty, onAutoSendConsumed]);

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send(input);
    }
  };

  const handleScrollerScroll = () => {
    const el = scrollerRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    stickToBottomRef.current = distance < 48;
    setShowScrollDown(distance > 120);
  };

  const scrollToBottom = () => {
    const el = scrollerRef.current;
    if (!el) return;
    stickToBottomRef.current = true;
    setShowScrollDown(false);
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
  };

  return (
    <div className="relative flex h-full min-h-0 flex-col">
      <div className="wp2-chat-context">
        <span>{currentChapterNumber != null ? `当前${unit === '章' ? '章节' : unit}：第 ${currentChapterNumber} ${unit}` : '当前作品对话'}</span>
        <div className="wp2-chat-conversations" ref={convMenuRef}>
          <button
            type="button"
            className="wp2-conv-trigger"
            aria-haspopup="menu"
            aria-expanded={convListOpen}
            disabled={sending || creatingConversation}
            title="历史对话：切换当前作品的对话"
            onClick={() => setConvListOpen((open) => !open)}
          >
            <History size={12} />
            <span className="wp2-conv-label">{shortTitle(activeTitle, 10)}</span>
            <ChevronDown size={11} className={convListOpen ? 'rotate-180 transition-transform' : 'transition-transform'} />
          </button>
          <button
            type="button"
            className="wp2-conv-new"
            disabled={sending || creatingConversation}
            title="新对话"
            aria-label="新对话"
            onClick={() => void handleNewConversation()}
          >
            {creatingConversation ? <Loader2 size={12} className="animate-spin" /> : <Plus size={13} />}
          </button>
          {convListOpen && (
            <div className="wp2-conv-menu" role="menu" aria-label="历史对话">
              <div className="wp2-conv-menu-head">
                <span>历史对话</span>
                <span>{conversations.length}</span>
              </div>
              {conversations.length === 0 ? (
                <div className="wp2-conv-empty">还没有历史对话</div>
              ) : groupedConversations.map(([label, items]) => (
                <div key={label} className="wp2-conv-group">
                  <div className="wp2-conv-group-label">{label}</div>
                  {items.map((conversation) => (
                    <div
                      key={conversation.id}
                      className={`wp2-conv-row${conversation.id === activeConvId ? ' on' : ''}`}
                    >
                      <button
                        type="button"
                        role="menuitem"
                        className="wp2-conv-select"
                        onClick={() => void openConversation(conversation.id)}
                      >
                        <span className="wp2-conv-title" title={conversation.title || '新对话'}>
                          {shortTitle(conversation.title, 18)}
                        </span>
                        <span className="wp2-conv-count">{conversation.message_count}</span>
                      </button>
                      <button
                        type="button"
                        className={`wp2-conv-delete${confirmDeleteId === conversation.id ? ' confirm' : ''}`}
                        title={confirmDeleteId === conversation.id ? '再点一次确认删除' : '删除对话'}
                        aria-label={confirmDeleteId === conversation.id ? '确认删除对话' : `删除对话：${conversation.title || '新对话'}`}
                        disabled={deletingConversationId === conversation.id}
                        onClick={() => {
                          if (confirmDeleteId === conversation.id) {
                            void handleDeleteConversation(conversation.id);
                          } else {
                            setConfirmDeleteId(conversation.id);
                          }
                        }}
                      >
                        {deletingConversationId === conversation.id
                          ? <Loader2 size={11} className="animate-spin" />
                          : confirmDeleteId === conversation.id
                            ? <span>确认</span>
                            : <Trash2 size={11} />}
                      </button>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* 子视图切换：对话 / 写前短细纲 / 举证审稿 */}
      <div className="wp2-subtabs" role="tablist" aria-label="写作辅助流程">
        <button
          type="button"
          role="tab"
          aria-selected={chatSubTab === 'chat'}
          className={`wp2-subtab${chatSubTab === 'chat' ? ' on' : ''}`}
          onClick={() => setChatSubTab('chat')}
        >
          <MessageCircle size={12} /> 对话
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={chatSubTab === 'review'}
          className={`wp2-subtab${chatSubTab === 'review' ? ' on' : ''}`}
          onClick={() => setChatSubTab('review')}
        >
          <FileSearch size={12} /> 审稿
        </button>
      </div>

      {chatSubTab !== 'chat' && (
        <ChapterV2Panel
          mode={chatSubTab}
          storyId={storyId}
          chapterNumber={currentChapterNumber ?? null}
          getChapterContent={getChapterContent}
          onLocateQuote={onLocateQuote}
          onApplyParagraphDiff={onApplyParagraphDiff}
        />
      )}

      {/* 消息列表 */}
      <div ref={scrollerRef} onScroll={handleScrollerScroll} className={`wp2-chat-messages${chatSubTab !== 'chat' ? ' hidden' : ''}`} aria-label="懒懒对话记录">
        {/* 工件置顶条：最近的章节产物钉在流之上，不随对话冲走 */}
        {(() => {
          const pinned = [...artifacts].reverse().find((a) => a.kind === 'chapter');
          if (!pinned || pinned.kind !== 'chapter' || messages.length === 0) return null;
          return (
            <div className="wp2-pin sticky top-0 z-10 mb-1">
              <span className="wp2-art-seal">稿</span>
              <span className="min-w-0 flex-1 truncate text-[11px] font-bold text-[var(--c-text)]">
                最新产物 · 第{pinned.chapterNumber}{unit}已入库
              </span>
              <button type="button" onClick={() => onWriteStart?.(pinned.chapterNumber)} className="wp2-art-btn">
                打开
              </button>
              <button type="button" onClick={chat.handleUndoWrite} className="wp2-art-btn warn">
                <Undo2 size={10} />
                撤销
              </button>
            </div>
          );
        })()}
        {loading ? (
          <div className="h-full min-h-[200px] flex items-center justify-center text-[var(--c-text-mute)]">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : messages.length === 0 ? (
          <div className="wp2-chat-empty">
            <div className="animate-prompt-in wp2-chat-empty-inner">
              <img src="/icons/lazily-panda-brown-full.png" alt="" className="wp2-chat-empty-panda" />
              <div className="wp2-chat-empty-title">把稿子交给我，你去躺会儿</div>
              <div className="wp2-chat-empty-description">
                可以讨论剧情，或选中正文提问{currentChapterNumber != null ? `。当前是第 ${currentChapterNumber} ${unit}` : ''}。
              </div>
              <div className="wp2-chat-quick-actions" aria-label="快捷动作">
                <button
                  type="button"
                  className="wp2-chat-quick-action primary"
                  onClick={() => void send('总结这一章的内容、主要冲突和结尾钩子。')}
                >
                  <FileText size={14} />
                  总结本章
                </button>
                <button
                  type="button"
                  className="wp2-chat-quick-action"
                  onClick={() => void send('梳理本章出场人物及其关系变化，指出需要注意的连续性。')}
                >
                  <Users size={14} />
                  梳理人物
                </button>
                <button
                  type="button"
                  className="wp2-chat-quick-action"
                  onClick={() => void send('从当前章节结尾继续写下一段，保持现有文风和人物状态。')}
                >
                  <PenLine size={14} />
                  续写下一段
                </button>
              </div>
            </div>
          </div>
        ) : (
          <>
            {messages.map((m) => (
              <MessageBubble
                key={m.id}
                msg={m}
                sending={sending}
                toolStatus={sending && m.role === 'assistant' && m.id < 0 ? toolStatus : undefined}
                onInsertReply={onInsertReply}
              />
            ))}
            {/* 本轮工件：章节产物 → 检测报告 → 未入库草稿（对话是手段，工件是产物） */}
            {artifacts.map((a) => {
              if (a.kind === 'chapter') {
                const verb =
                  a.action === 'create' ? '新建'
                  : a.action === 'append' ? '追加'
                  : a.action === 'rewrite' ? '重写'
                  : a.action === 'revise' ? '修订'
                  : '写完';
                const isOpen = a.chapterId === currentChapterId;
                return (
                  <div key={a.id} className="wp2-art animate-message-in">
                    <span className="wp2-art-seal">稿</span>
                    <span className="min-w-0 flex-1">
                      <span className="block text-[11px] font-bold text-[var(--c-text)]">
                        已{verb}第{a.chapterNumber}{unit}
                        <span className="ml-1.5 text-[11px] font-semibold text-success-600">✓ 已入库</span>
                      </span>
                      <span className="block text-[11px] leading-4 text-[var(--c-text-mute)]">正文在左侧编辑器，误写入可撤销</span>
                    </span>
                    {!isOpen && (
                      <button
                        type="button"
                        onClick={() => onWriteStart?.(a.chapterNumber)}
                        className="wp2-art-btn"
                      >
                        打开
                      </button>
                    )}
                    <button type="button" onClick={chat.handleUndoWrite} className="wp2-art-btn warn">
                      <Undo2 size={10} />
                      撤销
                    </button>
                  </div>
                );
              }
              if (a.kind === 'report') {
                const title = a.name === 'check_appeal' ? '爽感验收' : '一致性自检';
                const short = a.report.split('\n').slice(0, 3).join('\n');
                return (
                  <div key={a.id} className="wp2-art animate-message-in">
                    {a.score != null ? (
                      <span
                        className="wp2-score-ring"
                        style={{ background: `conic-gradient(var(--wp2-verm) 0 ${Math.round(a.score * 10)}%, var(--c-border) ${Math.round(a.score * 10)}% 100%)` }}
                        title={`${title}评分`}
                      >
                        <i>{a.score}</i>
                      </span>
                    ) : (
                      <span className="wp2-art-seal rep">
                        <ShieldCheck size={12} />
                      </span>
                    )}
                    <span className="min-w-0 flex-1">
                      <span className="block text-[11px] font-bold text-[var(--c-text)]">朱批 · {title}{a.score != null ? ` · ${a.score}/10` : ''}</span>
                      <span className="wp2-report mt-0.5 block whitespace-pre-wrap text-[11px] leading-5 text-[var(--c-text-soft)]">
                        {traceReportFull[a.id] ? a.report : short}
                      </span>
                      <button
                        type="button"
                        onClick={() => setTraceReportFull((p) => ({ ...p, [a.id]: !p[a.id] }))}
                        className="mt-0.5 text-[11px] font-semibold text-[var(--c-brand)] hover:underline"
                      >
                        {traceReportFull[a.id] ? '收起' : '展开全文'}
                      </button>
                    </span>
                  </div>
                );
              }
            const targetNum = a.targetChapterNumber ?? currentChapterNumber;
            return (
              <div key={a.id} className="wp2-art draft animate-message-in">
                <span className="wp2-art-seal draft">
                  <FilePlus size={12} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[11px] font-bold text-[var(--c-text)]">
                    生成了 {a.text.length} 字正文，还没有入库
                  </span>
                  <span className="mt-0.5 block line-clamp-2 text-[11px] leading-5 text-[var(--c-text-mute)]">
                    {a.reason ? `${a.reason} ` : ''}
                    {a.text.slice(0, 120)}…
                  </span>
                  <span className="mt-1.5 flex flex-wrap gap-1.5">
                    {targetNum != null ? (
                      <button
                        type="button"
                        onClick={() => void chat.handleWriteToChapter(a.id)}
                        className="wp2-art-btn solid"
                      >
                        写入第 {targetNum} {unit}
                      </button>
                    ) : (
                      <button type="button" onClick={() => void chat.handleSaveNew(a.id)} className="wp2-art-btn solid">
                        保存为新{unit}
                      </button>
                    )}
                    {currentChapterNumber != null && (a.targetChapterNumber == null || a.targetChapterNumber === currentChapterNumber) && (
                      <button
                        type="button"
                        onClick={() => void chat.handleAppendToCurrent(a.id)}
                        disabled={!currentChapterId}
                        title={currentChapterId ? `追加到第 ${currentChapterNumber} ${unit}末尾` : `当前没有打开的${unit}`}
                        className="wp2-art-btn disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        追加到本{unit}
                      </button>
                    )}
                    <button type="button" onClick={() => chat.dismissDraft(a.id)} className="wp2-art-btn ghost">
                      丢弃
                    </button>
                  </span>
                </span>
              </div>
            );
            })}
            {/* 工具过程：默认折叠成一行，点开看全部（过程是细节，结论在上面） */}
            {toolSteps.length > 0 && (
              <div className="animate-message-in">
                <button
                  type="button"
                  onClick={() => setTraceOpen((v) => !v)}
                  className="flex w-full items-center gap-1.5 text-left text-[11px] text-[var(--c-text-mute)] transition hover:text-[var(--c-text-soft)]"
                >
                  {toolSteps.some((s) => s.status === 'running') ? (
                    <Loader2 size={10} className="shrink-0 animate-spin text-[var(--c-brand)]" />
                  ) : (
                    <Check size={10} className="shrink-0 text-[#168a5f]" />
                  )}
                  工具过程 · {[...new Set(toolSteps.filter((s) => s.status !== 'failed').map((s) => toolLabel(s.name)))].join(' / ')}
                  （{toolSteps.length} 次）
                  <ChevronDown size={10} className={`ml-auto transition-transform ${traceOpen ? 'rotate-180' : ''}`} />
                </button>
                {traceOpen && (
                  <div className="mt-1 space-y-0.5">
                    {toolSteps.map((s) => (
                      <div key={s.id} className="flex items-start gap-2 py-0.5 text-[11px] leading-5">
                        {s.status === 'running' ? (
                          <Loader2 size={11} className="mt-1 shrink-0 animate-spin text-[var(--c-brand)]" />
                        ) : s.status === 'done' ? (
                          <Check size={11} className="mt-1 shrink-0 text-[var(--c-brand)]" />
                        ) : (
                          <X size={11} className="mt-1 shrink-0 text-[var(--c-danger)]" />
                        )}
                        <span className="shrink-0 text-[var(--c-text-soft)]">{toolLabel(s.name)}</span>
                        {s.message && (
                          <span className="min-w-0 flex-1 truncate text-[var(--c-text-mute)]">{s.message}</span>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>

      {chatSubTab === 'chat' && messages.length > 0 && (
        <button
          type="button"
          className={`wp2-scroll-bottom${showScrollDown ? ' show' : ''}`}
          aria-label="滚动到最新消息"
          title="滚动到最新消息"
          onClick={scrollToBottom}
        >
          <ArrowDown size={13} />
        </button>
      )}

      {/* 自动开写兜底：两次都没写出第 1 章正文时，给作者一条能自己走通的路 */}
      {chatSubTab === 'chat' && autoWriteStuck && !sending && (
        <div className="mx-3 mb-2 flex shrink-0 items-start gap-2 rounded-lg border border-[var(--c-warn-line,#e6c07b)] bg-[var(--c-warn-faint,#fdf6e8)] px-3 py-2">
          <AlertTriangle size={12} className="mt-0.5 shrink-0 text-[var(--c-warn,#b8860b)]" />
          <div className="min-w-0 flex-1 text-[11px] leading-relaxed text-[var(--c-text-soft)]">
            <div className="font-semibold mb-0.5">第 1 章还没写出来</div>
            <div>上游要么超时要么中断了。点「重试开写」再跑一次，或直接在下面说「请写第1章正文」。</div>
          </div>
          <button
            type="button"
            onClick={() => { const m = autoWriteStuck; setAutoWriteStuck(null); void send(m); }}
            className="shrink-0 rounded-md border border-[var(--c-brand-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--c-brand)] transition hover:bg-[var(--c-brand-faint)]"
          >
            重试开写
          </button>
          <button
            type="button"
            onClick={() => setAutoWriteStuck(null)}
            className="shrink-0 text-[var(--c-text-mute)] transition hover:text-[var(--c-text)]"
            title="知道了"
          >
            <X size={12} />
          </button>
        </div>
      )}

      {/* 写满前 3~5 章后的读后访谈定纲提示（仅锚在 AI 输入框上方，不侵入左侧稿纸） */}
      {chatSubTab === 'chat' && postWriteNudge && !sending && (
        <div className="wp2-post-nudge" role="status">
          <div className="flex items-start justify-between gap-2">
            <div className="text-[12px] font-semibold text-[var(--c-text)]">
              已写完前 {postWriteNudge.writtenCount} 章（{postWriteNudge.writtenChars} 字），要基于前文梳理大纲吗？
            </div>
            <button
              type="button"
              onClick={() => onDismissPostNudge?.()}
              className="shrink-0 text-[var(--c-text-mute)] transition hover:text-[var(--c-text)]"
              title="暂时收起"
              aria-label="收起大纲提示"
            >
              <X size={12} />
            </button>
          </div>
          <div className="mt-1 text-[11px] leading-relaxed text-[var(--c-text-soft)]">
            {postWriteNudge.mode === 'revise'
              ? '懒懒可以先比对正文和原纲偏差，2~3 个问题帮你把后续大纲对齐。'
              : '懒懒先读懂你写的人设和线索（绝不改写正文），2~3 问帮你定出后续章纲。'}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => onOpenPostInterview?.()}
              className="rounded-md bg-[var(--c-brand)] px-2.5 py-1 text-[11px] font-semibold text-[var(--c-brand-on,#fff)] transition hover:opacity-90"
            >
              {postWriteNudge.mode === 'revise'
                ? `对比前 ${postWriteNudge.writtenCount} 章调纲 →`
                : `基于前 ${postWriteNudge.writtenCount} 章访谈定纲 →`}
            </button>
            {postWriteNudge.writtenCount < 5 && (
              <button
                type="button"
                onClick={() => onSnoozePostNudge?.(5)}
                className="rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-2 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:text-[var(--c-text)]"
              >
                写到 5 章再说
              </button>
            )}
          </div>
        </div>
      )}

      {/* 待处理的引用气泡 */}
      {chatSubTab === 'chat' && activeQuote && (
        <div className="animate-message-in mx-3 mb-2 flex shrink-0 items-start gap-2 rounded-lg border border-[var(--c-brand-soft)] bg-[var(--c-brand-faint)] px-3 py-2">
          <Quote size={12} className="mt-0.5 shrink-0 text-[var(--c-brand)]" />
          <div className="min-w-0 flex-1 text-[11px] leading-relaxed text-[var(--c-text-soft)]">
            <div className="font-semibold mb-0.5">将引用 {activeQuote.text.length} 字：</div>
            <div className="line-clamp-2 text-[var(--c-text-soft)]">
              {activeQuote.text.length > QUOTE_PREVIEW_MAX
                ? activeQuote.text.slice(0, QUOTE_PREVIEW_MAX) + '…'
                : activeQuote.text}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setActiveQuote(null)}
            className="shrink-0 text-[var(--c-text-mute)] transition hover:text-[var(--c-text)]"
            title="移除引用"
          >
            <X size={12} />
          </button>
        </div>
      )}

      <div className={chatSubTab !== 'chat' ? 'hidden' : ''}>
        <ComposerBar
        modelEndpointId={conversationModels[modelKey] ?? null}
        onModelEndpointChange={id => setConversationModels(prev => { const next = {...prev}; if (id !== null) next[modelKey] = id; else delete next[modelKey]; return next; })}
        ref={inputRef}
        input={input}
        onInputChange={setInput}
        onSend={() => void send(input)}
        onStop={chat.stop}
        sending={sending}
        hasQuote={Boolean(activeQuote)}
        bookStyleName={bookStyleName}
        styleTemplateName={styleTemplateName}
        onOpenStyle={() => setStyleModalOpen(true)}
        onKeyDown={onKeyDown}
      />
      </div>

      {/* 风格模板选择器（三栏目：公开/收藏/自定义） */}
      {styleModalOpen && (
        <StyleTemplateModal
          storyId={storyId}
          currentTemplateId={currentStyleTemplateId ?? null}
          onApplied={(id, name) => {
            setTemplate(id != null && name ? { storyId, id, name } : null);
            onStyleTemplateChanged?.(id);
          }}
          onClose={() => setStyleModalOpen(false)}
        />
      )}

    </div>
  );
}
