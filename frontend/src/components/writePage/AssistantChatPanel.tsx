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
  ArrowUpRight,
  AudioLines,
  BrainCircuit,
  Check,
  ChevronDown,
  FilePlus,
  History,
  ListTree,
  Loader2,
  Plus,
  Quote,
  ShieldCheck,
  Target,
  Trash2,
  Undo2,
  Wrench,
  X,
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
import { getChapterUsage, listChapters, type Chapter } from '../../lib/api/chapters';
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
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [input, setInput] = useState('');
  const [activeQuote, setActiveQuote] = useState<ChatQuote | null>(null);
  const [loading, setLoading] = useState(true);
  const [convListOpen, setConvListOpen] = useState(false);
  // 大纲弹窗
  const [outlineOpen, setOutlineOpen] = useState(false);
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
  if (autoSend && !autoSendDoneRef.current) {
    autoSendRef.current = autoSend;
  }

  // 发送/流式核心：SSE 接收、工具过程、撤销、兜底保存
  const chat = useChatSend({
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
    setActiveConvId,
    getActiveConvId: () => activeConvId,
    getQuote: () => activeQuote,
    onQuoteSent: () => setActiveQuote(null),
  });
  const { sending, toolStatus, toolSteps, lastWrite, pendingSave, checkReports } = chat;
  // 本轮写入的成本估算（usage_logs 聚合，写完拉一次）
  const [lastWriteCost, setLastWriteCost] = useState<number | null>(null);
  useEffect(() => {
    if (!lastWrite) return;
    let cancelled = false;
    getChapterUsage(lastWrite.chapterId)
      .then((u) => { if (!cancelled) setLastWriteCost(u.cost_estimate_cents); })
      .catch(() => { if (!cancelled) setLastWriteCost(null); });
    return () => { cancelled = true; };
  }, [lastWrite]);

  const activeTitle = conversations.find((c) => c.id === activeConvId)?.title ?? '新对话';

  const openConversation = useCallback(async (convId: number) => {
    const requestedStoryId = storyIdRef.current;
    try {
      const detail = await getConversation(convId);
      if (storyIdRef.current !== requestedStoryId) return;
      setActiveConvId(detail.id);
      setMessages(detail.messages);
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

  const handleNewConversation = useCallback(async () => {
    try {
      const conv = await createConversation(storyId);
      setConversations((prev) => [conv, ...prev]);
      setActiveConvId(conv.id);
      setMessages([]);
      setConvListOpen(false);
    } catch (err) {
      toast.error(errorMessage(err, '新建对话失败'));
    }
  }, [storyId]);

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
  useEffect(() => {
    if (loading || autoSendDoneRef.current) return;
    const msg = autoSendRef.current;
    if (!msg) return;
    autoSendDoneRef.current = true;
    autoSendRef.current = null;
    void send(msg);
  }, [loading, send]);

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send(input);
    }
  };

  const fillPrompt = (prompt: string) => {
    setInput(prompt);
    queueMicrotask(() => inputRef.current?.focus());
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
      <div className="wp2-chat-bar">
        <div className="relative flex-1 min-w-0">
          <button
            onClick={() => setConvListOpen((v) => !v)}
            aria-haspopup="menu"
            aria-expanded={convListOpen}
            className="wp2-chat-bar-btn max-w-full"
            title="切换对话"
          >
            <History size={14} className="shrink-0 text-[var(--c-brand)]" />
            <span className="truncate text-[11px] font-semibold">{shortTitle(activeTitle, 12)}</span>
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
                      handleDeleteConversation(c.id);
                    }}
                    className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[var(--c-text-mute)] opacity-0 transition hover:bg-[color-mix(in_srgb,var(--c-danger)_8%,var(--c-surface))] hover:text-[var(--c-danger)] group-hover:opacity-100"
                    title="删除对话"
                  >
                    <Trash2 size={11} />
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
            className="wp2-chat-bar-btn"
          >
            <ListTree size={14} />
            大纲
          </button>
          <button
            onClick={handleNewConversation}
            title="新对话"
            className="wp2-chat-bar-btn new"
          >
            <Plus size={14} />
            新对话
          </button>
        </div>
      </div>

      {/* 消息列表 */}
      <div ref={scrollerRef} onScroll={handleScrollerScroll} className="flex-1 space-y-6 overflow-y-auto px-4 py-5">
        {loading ? (
          <div className="h-full min-h-[200px] flex items-center justify-center text-[var(--c-text-mute)]">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : messages.length === 0 ? (
          <div className="flex h-full min-h-[280px] flex-col justify-center px-1">
            <div className="animate-prompt-in mb-5">
              <span className="mb-4 flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--c-brand-faint)]">
                <img src="/icons/lazily-logo-icon-brown.png" alt="" className="w-7 h-7 object-contain" />
              </span>
              <div className="font-display text-[18px] font-bold text-[var(--c-text)]">聊聊你的故事</div>
              <div className="mt-1.5 text-[11px] leading-5 text-[var(--c-text-mute)]">基于当前章节和作品记忆，继续梳理创作思路。</div>
            </div>
            <div className="space-y-1">
              {[
                { icon: Target, text: '这个章节的核心冲突是什么？', delay: '0.06s', iconBg: 'bg-sky-50', iconColor: 'text-sky-600' },
                { icon: BrainCircuit, text: '主要角色现在的动机是什么？', delay: '0.16s', iconBg: 'bg-[var(--c-brand-faint)]', iconColor: 'text-[var(--c-brand)]' },
                { icon: AudioLines, text: '这段对话的节奏怎么样？', delay: '0.26s', iconBg: 'bg-[color-mix(in_srgb,var(--c-warning)_8%,var(--c-surface))]', iconColor: 'text-amber-600' },
              ].map(({ icon: Icon, text, delay, iconBg, iconColor }) => (
                <button
                  key={text}
                  type="button"
                  onClick={() => fillPrompt(text)}
                  style={{ animationDelay: delay }}
                  className="wp2-sug group animate-prompt-in"
                >
                  <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md ${iconBg}`}>
                    <Icon size={13} className={iconColor} />
                  </span>
                  <span className="min-w-0 flex-1">{text}</span>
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
            {/* 检测报告：自检/爽感验收的完整结果，直接可见（不依赖 AI 转述） */}
            {checkReports.map((r) => (
              <div key={r.id} className="animate-message-in rounded-lg border border-sky-200 bg-sky-50/60 px-3 py-2.5">
                <div className="mb-1 flex items-center gap-1.5 text-[10px] font-bold text-sky-700">
                  <ShieldCheck size={11} />
                  {r.name === 'check_appeal' ? '朱批 · 爽感验收' : '朱批 · 一致性自检'}
                </div>
                <div className="whitespace-pre-wrap text-[11px] leading-5 text-[var(--c-text-soft)]">{r.report}</div>
              </div>
            ))}
            {/* 工作过程卡片：AI 调用了哪些工具、结果如何（常驻可见） */}
            {toolSteps.length > 0 && (
              <div className="animate-message-in rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-3 py-2">
                <div className="mb-1 flex items-center gap-1 text-[10px] font-semibold text-[var(--c-text-mute)]">
                  <Wrench size={10} />
                  工作过程
                </div>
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
            {/* 本轮 AI 写入确认 + 撤销入口 */}
            {!sending && lastWrite && (
              <div className="animate-message-in flex items-center gap-2 rounded-lg border border-[var(--c-brand-soft)] bg-[var(--c-brand-faint)] px-3 py-2 text-[11px] text-[var(--c-brand-hover)]">
                <FilePlus size={12} className="shrink-0" />
                <span className="min-w-0 flex-1 truncate">
                  {lastWrite.action === 'create' && `已写入第${lastWrite.chapterNumber}章`}
                  {lastWrite.action === 'append' && `已追加到第${lastWrite.chapterNumber}章`}
                  {lastWrite.action === 'rewrite' && `已重写第${lastWrite.chapterNumber}章`}
                  {lastWrite.action === 'revise' && `已修订第${lastWrite.chapterNumber}章`}
                  {lastWrite.action === 'fill' && `已写完第${lastWrite.chapterNumber}章`}
                  {(lastWriteCost ?? 0) > 0 && ` · ≈¥${(lastWriteCost! / 100).toFixed(2)}`}
                </span>
                <button
                  type="button"
                  onClick={chat.handleUndoWrite}
                  className="inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold text-[var(--c-brand-hover)] transition hover:bg-[var(--c-brand-faint)]"
                >
                  <Undo2 size={11} />
                  撤销
                </button>
              </div>
            )}
            {/* 兜底保存：疑似写了正文但未落库 */}
            {!sending && pendingSave && (
              <div className="animate-message-in rounded-lg border border-amber-200 bg-[color-mix(in_srgb,var(--c-warning)_8%,var(--c-surface))] p-3">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[color-mix(in_srgb,var(--c-warning)_70%,var(--c-text))]">
                  <FilePlus size={12} />
                  检测到本次生成了章节正文，还没有保存到作品库
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={chat.handleSaveNew}
                    className="rounded-md bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-amber-700"
                  >
                    保存为新章节
                  </button>
                  <button
                    type="button"
                    onClick={chat.handleAppendToCurrent}
                    disabled={!currentChapterId}
                    title={currentChapterId ? undefined : '当前没有打开的章节'}
                    className="rounded-md border border-amber-300 bg-[var(--c-surface)] px-2.5 py-1 text-[11px] font-semibold text-[color-mix(in_srgb,var(--c-warning)_70%,var(--c-text))] transition hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    追加到当前章节
                  </button>
                  <button
                    type="button"
                    onClick={chat.dismissPendingSave}
                    className="rounded-md px-2.5 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:bg-amber-100/60"
                  >
                    仅当作草稿，暂不保存
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>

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
