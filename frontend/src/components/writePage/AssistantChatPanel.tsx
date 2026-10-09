/**
 * 写作页右侧栏的「AI 对话」Tab 内容。
 *
 * 设计（产品）：
 * - 对话按故事持久化（ai_conversations 表）：断断续续写作时跨天保留
 * - 「+新对话」= 新建会话（旧会话保留在列表，可切换回看）
 * - 会话标题由后端 AI 根据首条消息自动总结
 * - 引用气泡：选中文字 → 浮气泡点「询问」→ 以引用形式承接
 *
 * 结构：本文件只保留对话列表/会话切换/渲染编排；发送流（SSE）、
 * 消息气泡、大纲弹窗、输入栏已拆到 ./assistant/ 子模块。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  Check,
  ChevronDown,
  FilePlus,
  Flame,
  ListTree,
  Loader2,
  Plus,
  Pencil,
  Quote,
  ShieldCheck,
  Target,
  Trash2,
  Undo2,
  X,
  Layers,
} from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../../lib/errors';
import {
  listConversations,
  createConversation,
  getConversation,
  deleteConversation,
  type ConversationSummary,
  type ConversationMessage,
} from '../../lib/api/conversations';
import { listChapters, type Chapter } from '../../lib/api/chapters';
import { getOutline, type OutlineNode } from '../../lib/api/outlines';
import StyleTemplateModal from './StyleTemplateModal';
import ComposerBar from './assistant/ComposerBar';
import MessageBubble from './assistant/MessageBubble';
import OutlineModal from './assistant/OutlineModal';
import { useChatSend } from './assistant/useChatSend';
import { shortTitle, toolLabel, QUOTE_PREVIEW_MAX } from './assistant/utils';
import type { AiWriteInfo, ChatQuote } from './assistant/types';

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
  /**
   * 写引擎（write_chapter）流式事件 → 父级把正文实时流入编辑器：
   * onWriteStart：开始写第 N 章（切到该章准备接收）；
   * onWriteDelta：正文增量；
   * onWriteEnd(reload?)：写完收起；reload=true 表示写入失败，编辑器需回滚重载。
   */
  onWriteStart?: (chapterNumber: number | null) => void;
  onWriteDelta?: (text: string) => void;
  onWriteEnd?: (reload?: boolean) => void;
  /** 跳转到创作工作流（大纲弹窗里的「去工作流编辑」按钮） */
  onOpenWorkflow?: () => void;
  /** 当前作品已应用的风格模板 id（null=默认规则） */
  currentStyleTemplateId?: number | null;
  /** 风格模板应用完成（选中/取消）后通知父级 */
  onStyleTemplateChanged?: (templateId: number | null) => void;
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
  onWriteStart,
  onWriteDelta,
  onWriteEnd,
  onOpenWorkflow,
  currentStyleTemplateId,
  onStyleTemplateChanged,
}: Props) {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<number | null>(null);
  const [resumeNonce, setResumeNonce] = useState(0);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [input, setInput] = useState('');
  const [selectedModelLabel, setSelectedModelLabel] = useState<string | null>(null);
  const [activeQuote, setActiveQuote] = useState<ChatQuote | null>(null);
  const [loading, setLoading] = useState(true);
  const [convListOpen, setConvListOpen] = useState(false);
  // 大纲弹窗
  const [outlineOpen, setOutlineOpen] = useState(false);
  // 工具过程折叠行展开状态 / 删除会话二次确认 / 报告全文展开
  const [traceOpen, setTraceOpen] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [traceReportFull, setTraceReportFull] = useState<Record<number, boolean>>({});
  const [outlineData, setOutlineData] = useState<{
    nodes: OutlineNode[];
    chapters: Chapter[];
  } | null>(null);
  // 风格模板弹窗
  const [styleModalOpen, setStyleModalOpen] = useState(false);
  // 当前风格模板名（选中后按钮展示）；挂载时若已有应用的模板，拉一次名字补上
  const [styleTemplateName, setStyleTemplateName] = useState<string | null>(null);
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
          if (found && !cancelled) { setStyleTemplateName(found.name); return; }
        }
      } catch { /* 取不到名字就保持默认文案 */ }
    })();
    return () => { cancelled = true; };
  }, [currentStyleTemplateId, styleTemplateName]);

  const lastQuoteRef = useRef<number | null>(null);
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const stickToBottomRef = useRef(true);
  const storyIdRef = useRef(storyId);
  storyIdRef.current = storyId;
  // 自动发送（AI 向导落地）：渲染期同步入 ref，保证 storyId effect 里
  // loadConversations 能读到（不打开旧会话），发送一次后 doneRef 防重。
  const autoSendRef = useRef<string | null>(null);
  const autoSendDoneRef = useRef(false);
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

  const activeTitle = conversations.find((c) => c.id === activeConvId)?.title ?? '新对话';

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
    lastQuoteRef.current = null;
    void loadConversations(!autoSendRef.current);

  }, [storyId, loadConversations]);

  // 重新打开会话只重新附着观察者，不会重发模型请求。
  useEffect(() => {
    if (loading || activeConvId == null) return;
    void resumeChatRef.current(activeConvId, messages);
    // 消息内容更新不应重新附着；只在会话/故事切换或主动重开时运行。
  }, [activeConvId, loading, resumeNonce, storyId]);

  const handleNewConversation = useCallback(async () => {
    try {
      const conv = await createConversation(storyId);
      resetChat();
      setConversations((prev) => [conv, ...prev]);
      setActiveConvId(conv.id);
      setMessages([]);
      setConvListOpen(false);
    } catch (err) {
      toast.error(errorMessage(err, '新建对话失败'));
    }
  }, [storyId, resetChat]);

  const handleDeleteConversation = useCallback(
    async (convId: number) => {
      try {
        await deleteConversation(convId);
        setConversations((prev) => prev.filter((c) => c.id !== convId));
        if (activeConvId === convId) {
          setActiveConvId(null);
          setMessages([]);
          // 打开剩余最近一个
          const rest = conversations.filter((c) => c.id !== convId);
          if (rest.length > 0) openConversation(rest[0].id);
        }
      } catch (err) {
        toast.error(errorMessage(err, '删除对话失败'));
      }
    },
    [activeConvId, conversations, openConversation],
  );

  // 接收来自 SelectionAIBubble 的"询问"事件（capturedAt 去重）
  useEffect(() => {
    if (!pendingQuote) return;
    if (lastQuoteRef.current === pendingQuote.capturedAt) return;
    lastQuoteRef.current = pendingQuote.capturedAt;
    setActiveQuote(pendingQuote);
    onQuoteConsumed?.();
    queueMicrotask(() => inputRef.current?.focus());
  }, [pendingQuote, onQuoteConsumed]);

  // 自动滚到底
  useEffect(() => {
    const el = scrollerRef.current;
    if (el && stickToBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [messages, sending]);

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
    // 不再等 loading（2026-09-22）：市场/一句话建书后跳进来时，会话列表请求
    // 可能与面板挂载竞态，loading 迟迟不落地 → 自动发送永不触发（实测书 111
    // 连会话都没建）。这里改为「拿到消息就发」，失败由下面的自检重试兜住。
    if (autoSendDoneRef.current) return;
    const msg = autoSendRef.current;
    if (!msg) return;
    // 认领放这里（同步），但**不在 effect 卸载时清掉定时器**：
    // React 开发模式的双挂载会先 cleanup 再重跑，而标志位已置位 → 定时器被清、
    // 第二次进不来 → 永不发送（实测书 111 连会话都没建）。
    autoSendDoneRef.current = true;
    autoSendRef.current = null;
    // 延后一拍再发（2026-09-22，点测发现）：自动开写此前与「写作页挂载/会话列表
    // 加载完成」抢跑，SSE 被中断 → 那轮被取消（后端日志有 messages 200 但无
    // conv turn done），作者落到写作页看到的是**第 1 章空着、副笔一句话没说**。
    setTimeout(() => {
      void (async () => {
        if (!(await send(msg))) return;
        // 发完自检：目标章仍是空的（生成长文被中断的典型表现）→ 自动重试一次
        if (autoRetryRef.current) return;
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
  }, [send, firstChapterEmpty]);

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send(input);
    }
  };

  const handleScrollerScroll = () => {
    const el = scrollerRef.current;
    if (!el) return;
    stickToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
  };

  // 打开大纲弹窗（大纲树 + 每章已写/未写状态）
  const openOutline = async () => {
    try {
      const [o, chs] = await Promise.all([getOutline(storyId), listChapters(storyId)]);
      setOutlineData({ nodes: o.nodes, chapters: chs });
      setOutlineOpen(true);
    } catch {
      toast.error('大纲加载失败');
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="wp2-chat-context">
        <span>{currentChapterNumber != null ? `当前章节：第 ${currentChapterNumber} 章` : '当前作品对话'}</span>
        <span className="wp2-chat-model-badge" title={selectedModelLabel ?? '尚未配置文本模型'}>
          {selectedModelLabel ? <i aria-hidden="true" /> : null}
          <span>{selectedModelLabel ?? '未配置模型'}</span>
        </span>
      </div>
      <div className="wp2-chat-bar">
        <div className="relative flex-1 min-w-0">
          <button
            onClick={() => setConvListOpen((v) => !v)}
            aria-haspopup="menu"
            aria-expanded={convListOpen}
            className="wp2-chat-bar-btn max-w-full"
            title="切换对话"
          >
            <span className="truncate">{shortTitle(activeTitle, 12)}</span>
            <ChevronDown size={13} className={`shrink-0 opacity-50 transition-transform ${convListOpen ? 'rotate-180' : ''}`} />
          </button>
          {convListOpen && (
            <div className="absolute left-0 top-full z-20 mt-1 max-h-64 w-full min-w-56 overflow-y-auto rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] py-1 shadow-lg" role="menu">
              {conversations.length === 0 && (
                <div className="px-3 py-2 text-[11px] text-[var(--c-text-mute)]">还没有对话</div>
              )}
              {conversations.map((c) => (
                <div
                  key={c.id}
                  className={`group flex cursor-pointer items-center gap-1 px-3 py-2 transition ${
                    c.id === activeConvId ? 'bg-[var(--c-brand-faint)]' : 'hover:bg-[var(--c-surface-soft)]'
                  }`}
                  onClick={() => openConversation(c.id)}
                >
                  <span className="flex-1 min-w-0 truncate text-xs text-[var(--c-text-soft)]">{shortTitle(c.title, 20)}</span>
                  <span className="text-[10px] text-[var(--c-text-mute)] tabular-nums shrink-0">{c.message_count}</span>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      // 危险操作二次确认：第一次点变红问确认，再点才真删
                      if (confirmDeleteId === c.id) {
                        setConfirmDeleteId(null);
                        handleDeleteConversation(c.id);
                      } else {
                        setConfirmDeleteId(c.id);
                      }
                    }}
                    className={`flex h-6 shrink-0 items-center rounded-md px-1.5 text-[9px] font-bold opacity-0 transition group-hover:opacity-100 ${
                      confirmDeleteId === c.id
                        ? 'bg-[var(--c-danger)] text-white'
                        : 'w-6 justify-center text-[var(--c-text-mute)] hover:bg-[color-mix(in_srgb,var(--c-danger)_8%,var(--c-surface))] hover:text-[var(--c-danger)]'
                    }`}
                    title={confirmDeleteId === c.id ? '再点一次确认删除' : '删除对话'}
                  >
                    {confirmDeleteId === c.id ? '确认?' : <Trash2 size={11} />}
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <button
            onClick={() => void openOutline()}
            title="查看大纲"
            aria-label="查看大纲"
            className="wp2-chat-bar-btn"
          >
            <ListTree size={14} />
          </button>
          <button
            onClick={handleNewConversation}
            title="新对话"
            aria-label="新对话"
            className="wp2-chat-bar-btn new"
          >
            <Plus size={14} />
          </button>
        </div>
      </div>

      {/* 消息列表 */}
      <div ref={scrollerRef} onScroll={handleScrollerScroll} className="wp2-chat-messages" aria-label="懒懒对话记录">
        {/* 工件置顶条：最近的章节产物钉在流之上，不随对话冲走 */}
        {(() => {
          const pinned = [...artifacts].reverse().find((a) => a.kind === 'chapter');
          if (!pinned || pinned.kind !== 'chapter' || messages.length === 0) return null;
          return (
            <div className="wp2-pin sticky top-0 z-10 mb-1">
              <span className="wp2-art-seal">稿</span>
              <span className="min-w-0 flex-1 truncate text-[10px] font-bold text-[var(--c-text)]">
                最新产物 · 第{pinned.chapterNumber}章已入库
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
          <div className="flex h-full min-h-[280px] flex-col justify-center px-1">
            <div className="animate-prompt-in mb-5">
              <img src="/icons/lazily-panda-brown-full.png" alt="" className="mb-3 ml-1 w-40 object-contain" />
              <div className="font-display text-[18px] font-bold text-[var(--c-text)]">把稿子交给我，你去躺会儿</div>
              <div className="mt-1.5 text-[11px] leading-5 text-[var(--c-text-mute)]">
                可以讨论剧情，或选中正文提问{currentChapterNumber != null ? `。当前是第 ${currentChapterNumber} 章` : ''}。
              </div>
            </div>
            <div className="space-y-1">
              {[
                ...(currentChapterNumber != null
                  ? [{ icon: FilePlus, text: '写下一章', delay: '0.06s', iconBg: 'bg-[var(--c-brand-faint)]', iconColor: 'text-[var(--c-brand)]', hot: true }]
                  : []),
                ...(currentChapterNumber != null
                  ? [{ icon: Layers, text: '连写 3 章', delay: '0.10s', iconBg: 'bg-[var(--c-brand-faint)]', iconColor: 'text-[var(--c-brand)]', hot: false }]
                  : []),
                { icon: ShieldCheck, text: currentChapterNumber != null ? `自检第 ${currentChapterNumber} 章` : '自检最新一章', delay: '0.16s', iconBg: 'bg-[color-mix(in_srgb,var(--c-warning)_8%,var(--c-surface))]', iconColor: 'text-amber-600', hot: false },
                { icon: Target, text: '这个章节的核心冲突是什么？', delay: '0.26s', iconBg: 'bg-sky-50', iconColor: 'text-sky-600', hot: false },
              ].map(({ icon: Icon, text, delay, iconBg, iconColor, hot }) => (
                <button
                  key={text}
                  type="button"
                  onClick={() => void send(text)}
                  style={{ animationDelay: delay }}
                  className="wp2-sug group animate-prompt-in"
                >
                  <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md ${iconBg}`}>
                    <Icon size={13} className={iconColor} />
                  </span>
                  <span className="min-w-0 flex-1">
                    {text}
                    {hot && <span className="ml-1.5 text-[9px] font-bold text-[var(--wp2-verm)]">Enter 直达</span>}
                  </span>
                  <ArrowUpRight size={13} className="shrink-0 text-[var(--c-text-mute)] transition group-hover:text-[var(--wp2-verm)]" />
                </button>
              ))}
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
                        已{verb}第{a.chapterNumber}章
                        <span className="ml-1.5 text-[9px] font-semibold text-[#168a5f]">✓ 已入库</span>
                      </span>
                      <span className="block text-[10px] leading-4 text-[var(--c-text-mute)]">正文在左侧编辑器，误写入可撤销</span>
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
                      <span className="wp2-report mt-0.5 block whitespace-pre-wrap text-[10px] leading-5 text-[var(--c-text-soft)]">
                        {traceReportFull[a.id] ? a.report : short}
                      </span>
                      <button
                        type="button"
                        onClick={() => setTraceReportFull((p) => ({ ...p, [a.id]: !p[a.id] }))}
                        className="mt-0.5 text-[10px] font-semibold text-[var(--c-brand)] hover:underline"
                      >
                        {traceReportFull[a.id] ? '收起' : '展开全文'}
                      </button>
                    </span>
                  </div>
                );
              }
              return (
                <div key={a.id} className="wp2-art draft animate-message-in">
                  <span className="wp2-art-seal draft">
                    <FilePlus size={12} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-[11px] font-bold text-[var(--c-text)]">
                      生成了 {a.text.length} 字正文，还没有入库
                    </span>
                    <span className="mt-0.5 block line-clamp-2 text-[10px] leading-5 text-[var(--c-text-mute)]">
                      {a.reason ? `${a.reason} ` : ''}
                      {a.text.slice(0, 120)}…
                    </span>
                    <span className="mt-1.5 flex flex-wrap gap-1.5">
                      <button type="button" onClick={() => void chat.handleSaveNew(a.id)} className="wp2-art-btn solid">
                        保存为新章节
                      </button>
                      <button
                        type="button"
                        onClick={() => void chat.handleAppendToCurrent(a.id)}
                        disabled={!currentChapterId}
                        title={currentChapterId ? undefined : '当前没有打开的章节'}
                        className="wp2-art-btn disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        追加到当前章
                      </button>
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
                  className="flex w-full items-center gap-1.5 text-left text-[10px] text-[var(--c-text-mute)] transition hover:text-[var(--c-text-soft)]"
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

      {messages.length > 0 && (
        <div className="wp2-chat-quick" aria-label="快捷提问">
          {[
            { icon: Flame, label: '增强压迫感', question: '帮我分析当前章节的压迫感，并提出具体的改进建议，先不要改写正文。' },
            { icon: Pencil, label: '丰富人物细节', question: '帮我分析当前章节的人物塑造，提出符合角色设定的动作和对话细节，先不要改写正文。' },
            { icon: ShieldCheck, label: '校验时间线', question: '检查当前章节与前文的时间线衔接，指出有证据的冲突，先不要改写正文。' },
          ].map(({ icon: Icon, label, question }) => (
            <button key={label} type="button" disabled={sending} onClick={() => { setInput(question); inputRef.current?.focus(); }}>
              <Icon size={12} aria-hidden="true" />{label}
            </button>
          ))}
        </div>
      )}

      {/* 自动开写兜底：两次都没写出第 1 章正文时，给作者一条能自己走通的路 */}
      {autoWriteStuck && !sending && (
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

      {/* 待处理的引用气泡 */}
      {activeQuote && (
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

      <ComposerBar
        onModelLabelChange={setSelectedModelLabel}
        modelEndpointId={conversationModels[modelKey] ?? null}
        onModelEndpointChange={id => setConversationModels(prev => { const next = {...prev}; if (id !== null) next[modelKey] = id; else delete next[modelKey]; return next; })}
        ref={inputRef}
        input={input}
        onInputChange={setInput}
        onSend={() => void send(input)}
        onStop={chat.stop}
        sending={sending}
        hasQuote={Boolean(activeQuote)}
        styleTemplateName={styleTemplateName}
        onOpenStyle={() => setStyleModalOpen(true)}
        onKeyDown={onKeyDown}
      />

      {/* 大纲弹窗：卷分组 + 章节号 + 已写/未写状态 */}
      {outlineOpen && (
        <OutlineModal
          data={outlineData}
          onClose={() => setOutlineOpen(false)}
          onOpenWorkflow={onOpenWorkflow}
        />
      )}

      {/* 风格模板选择器（三栏目：公开/收藏/自定义） */}
      {styleModalOpen && (
        <StyleTemplateModal
          storyId={storyId}
          currentTemplateId={currentStyleTemplateId ?? null}
          onApplied={(id, name) => {
            setStyleTemplateName(name ?? null);
            onStyleTemplateChanged?.(id);
          }}
          onClose={() => setStyleModalOpen(false)}
        />
      )}
    </div>
  );
}
