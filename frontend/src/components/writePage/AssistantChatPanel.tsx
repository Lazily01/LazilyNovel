/**
 * 写作页右侧栏的「AI 对话」Tab 内容。
 *
 * 设计（产品）：
 * - 对话按故事持久化（ai_conversations 表）：断断续续写作时跨天保留
 * - 「+新对话」= 新建会话（旧会话保留在列表，可切换回看）
 * - 会话标题由后端 AI 根据首条消息自动总结
 * - 引用气泡：选中文字 → 浮气泡点「询问」→ 以引用形式承接
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Quote, X, Send, Plus, Loader2, Trash2, ChevronDown, Square, Search, PenLine, BrainCircuit, ArrowUpRight, History } from 'lucide-react';
import { toast } from 'sonner';
import {
  listConversations,
  createConversation,
  getConversation,
  deleteConversation,
  streamConversationMessage,
  type ConversationSummary,
  type ConversationMessage,
} from '../../lib/api/conversations';

export interface ChatQuote {
  /** 选中的原文（用作引用气泡显示）。 */
  text: string;
  /** ProseMirror 位置，用作未来回跳定位（V2）。 */
  from: number;
  to: number;
  /** 用户输入这条消息时（询问按钮按下时）的时间戳，去重用。 */
  capturedAt: number;
}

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
}

const QUOTE_PREVIEW_MAX = 80;

/** 会话标题展示：最多 6 个字，超出省略号（「新对话」无辨识度，列表里靠内容标题区分）。 */
function shortTitle(title: string, max = 6): string {
  const t = (title || '').trim();
  if (!t) return '新对话';
  return t.length > max ? `${t.slice(0, max)}…` : t;
}

export default function AssistantChatPanel({ storyId, pendingQuote, onQuoteConsumed, getChapterContent }: Props) {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [input, setInput] = useState('');
  const [activeQuote, setActiveQuote] = useState<ChatQuote | null>(null);
  const [sending, setSending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [convListOpen, setConvListOpen] = useState(false);
  const lastQuoteRef = useRef<number | null>(null);
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const streamCtrlRef = useRef<AbortController | null>(null);
  const requestTokenRef = useRef(0);
  const loadTokenRef = useRef(0);
  const stickToBottomRef = useRef(true);
  const storyIdRef = useRef(storyId);
  storyIdRef.current = storyId;

  const activeTitle = conversations.find((c) => c.id === activeConvId)?.title ?? '新对话';

  const openConversation = useCallback(async (convId: number) => {
    const requestedStoryId = storyIdRef.current;
    try {
      const detail = await getConversation(convId);
      if (storyIdRef.current !== requestedStoryId) return;
      setActiveConvId(detail.id);
      setMessages(detail.messages);
      setConvListOpen(false);
    } catch (err: any) {
      toast.error(err?.message || '加载对话失败');
    }
  }, []);

  // 加载会话列表 + 自动打开最近一个
  const loadConversations = useCallback(async (openLatest: boolean) => {
    const requestedStoryId = storyId;
    const loadToken = ++loadTokenRef.current;
    try {
      const list = await listConversations(storyId);
      if (loadToken !== loadTokenRef.current || storyIdRef.current !== requestedStoryId) return;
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
    requestTokenRef.current += 1;
    streamCtrlRef.current?.abort();
    streamCtrlRef.current = null;
    loadTokenRef.current += 1;
    stickToBottomRef.current = true;
    setLoading(true);
    setMessages([]);
    setActiveConvId(null);
    setActiveQuote(null);
    setSending(false);
    lastQuoteRef.current = null;
    void loadConversations(true);
  }, [storyId, loadConversations]);

  const handleNewConversation = useCallback(async () => {
    try {
      const conv = await createConversation(storyId);
      setConversations((prev) => [conv, ...prev]);
      setActiveConvId(conv.id);
      setMessages([]);
      setConvListOpen(false);
    } catch (err: any) {
      toast.error(err?.message || '新建对话失败');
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
      } catch (err: any) {
        toast.error(err?.message || '删除对话失败');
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

  // 组件卸载时中断未完成的流
  useEffect(() => {
    return () => streamCtrlRef.current?.abort();
  }, []);

  const send = async () => {
    const trimmed = input.trim();
    if (!trimmed || sending) return;
    const requestToken = ++requestTokenRef.current;
    const requestStoryId = storyId;
    const isCurrentRequest = () =>
      requestTokenRef.current === requestToken && storyIdRef.current === requestStoryId;

    // 没有会话时自动新建（豆包式体验：打开即可直接聊，无需手动点新对话）
    let convId = activeConvId;
    if (convId === null) {
      try {
        const conv = await createConversation(storyId);
        setConversations((prev) => [conv, ...prev]);
        setActiveConvId(conv.id);
        convId = conv.id;
      } catch (err: any) {
        toast.error(err?.message || '新建对话失败');
        return;
      }
    }
    if (!isCurrentRequest()) return;
    const userMsg: ConversationMessage = {
      id: -Date.now(),
      role: 'user',
      content: trimmed,
      quote: activeQuote?.text ?? null,
      created_at: new Date().toISOString(),
    };
    // AI 回复占位气泡（流式填充）
    const placeholder: ConversationMessage = {
      id: -Date.now() - 1,
      role: 'assistant',
      content: '',
      quote: null,
      created_at: new Date().toISOString(),
    };
    setMessages((m) => [...m, userMsg, placeholder]);
    setInput('');
    setActiveQuote(null);
    setSending(true);

    const ctrl = new AbortController();
    streamCtrlRef.current = ctrl;

    // 更新占位气泡内容（思考提示/工具过程/流式文本共用）
    const updatePlaceholder = (content: string) => {
      if (!isCurrentRequest()) return;
      setMessages((m) =>
        m.map((x) => (x.id === placeholder.id ? { ...x, content } : x)),
      );
    };

    let collected = '';
    let failed = false;
    let cancelled = false;
    try {
      for await (const ev of streamConversationMessage(
        convId,
        trimmed,
        {
          quote: activeQuote?.text ?? undefined,
          chapterContext: (getChapterContent?.() ?? '').slice(0, 6000),
        },
        ctrl.signal,
      )) {
        if (!isCurrentRequest()) break;
        if (ev.event === 'thinking') {
          // 首包：清空占位，MessageBubble 显示三点动画（豆包风格）
          updatePlaceholder('');
        } else if (ev.event === 'tool') {
          // 工具调用过程：轻量小字提示（agent 特有信息）
          let payload: { status?: string; message?: string } = {};
          try {
            payload = JSON.parse(ev.data);
          } catch {
            /* 忽略解析失败 */
          }
          if (payload.status === 'start' && payload.message) {
            updatePlaceholder('');
          } else if (payload.status === 'done') {
            updatePlaceholder('');
          } else if (payload.status === 'failed') {
            // 工具检索失败：提示用户，AI 会基于现有信息回答
            updatePlaceholder('');
          }
        } else if (ev.event === 'delta') {
          collected += ev.data;
          updatePlaceholder(collected);
        } else if (ev.event === 'done') {
          collected = ev.data || collected;
        } else if (ev.event === 'error') {
          failed = true;
          toast.error(ev.data || 'AI 回复失败');
        }
      }
    } catch (err: any) {
      if (ctrl.signal.aborted) {
        // 用户主动停止：保留已生成部分，并在没有正文时给出准确状态。
        cancelled = true;
      } else {
        failed = true;
        toast.error(err?.message || '发送失败，请重试');
      }
    } finally {
      if (isCurrentRequest()) streamCtrlRef.current = null;
    }

    if (!isCurrentRequest()) return;

    // 用最终内容替换占位（停止/失败时保留已生成部分）
    const wasCancelled = cancelled || ctrl.signal.aborted;
    const finalContent = collected.trim()
      ? wasCancelled
        ? `${collected}\n\n（已停止生成）`
        : collected
      : wasCancelled
        ? '（已停止生成）'
        : failed
          ? '（AI 回复失败）'
          : '（AI 没有返回内容）';
    setMessages((m) =>
      m.map((x) =>
        x.id === placeholder.id
          ? {
              ...x,
              content: finalContent,
            }
          : x,
      ),
    );
    setSending(false);

    // 刷新会话列表（首条消息后后端异步生成标题，重拉以显示）
    try {
      const list = await listConversations(storyId);
      setConversations(list);
    } catch {
      /* 列表刷新失败不影响主流程 */
    }
  };

  const stop = () => {
    streamCtrlRef.current?.abort();
    streamCtrlRef.current = null;
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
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

  return (
    <div className="-mx-4 -mt-4 flex flex-col h-full min-h-0">
      {/* Header：会话切换（左，胶囊按钮）+ 新对话（右，实底小按钮） */}
      <div className="px-4 py-2 border-b border-stone-100 flex items-center gap-2 shrink-0">
        <div className="relative flex-1 min-w-0">
          <button
            onClick={() => setConvListOpen((v) => !v)}
            className="flex items-center gap-1.5 h-7 max-w-full rounded-full border border-stone-200/80 bg-stone-50 pl-2.5 pr-2 text-stone-700 hover:border-emerald-300 hover:text-emerald-700 hover:bg-emerald-50/50 transition truncate"
            title="切换对话"
          >
            <History size={11} className="shrink-0 text-emerald-600" />
            <span className="truncate text-xs font-medium">{shortTitle(activeTitle, 10)}</span>
            <ChevronDown size={11} className={`shrink-0 opacity-50 transition-transform ${convListOpen ? 'rotate-180' : ''}`} />
          </button>
          {convListOpen && (
            <div className="absolute left-0 top-full mt-1 z-20 w-full max-h-64 overflow-y-auto rounded-xl bg-white border border-stone-200/80 shadow-lg py-1">
              {conversations.length === 0 && (
                <div className="px-3 py-2 text-[11px] text-stone-400">还没有对话</div>
              )}
              {conversations.map((c) => (
                <div
                  key={c.id}
                  className={`group flex items-center gap-1 px-3 py-1.5 cursor-pointer transition ${
                    c.id === activeConvId ? 'bg-emerald-50/70' : 'hover:bg-stone-50'
                  }`}
                  onClick={() => openConversation(c.id)}
                >
                  <span className="flex-1 min-w-0 truncate text-xs text-stone-700">{shortTitle(c.title, 20)}</span>
                  <span className="text-[10px] text-stone-400 tabular-nums shrink-0">{c.message_count}</span>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      handleDeleteConversation(c.id);
                    }}
                    className="opacity-0 group-hover:opacity-100 text-stone-300 hover:text-rose-500 transition shrink-0"
                    title="删除对话"
                  >
                    <Trash2 size={11} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
        <button
          onClick={handleNewConversation}
          title="新对话"
          className="h-7 shrink-0 inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100 transition"
        >
          <Plus size={12} />
          新对话
        </button>
      </div>

      {/* 消息列表 */}
      <div ref={scrollerRef} onScroll={handleScrollerScroll} className="flex-1 overflow-y-auto px-4 py-3 space-y-3">
        {loading ? (
          <div className="h-full min-h-[200px] flex items-center justify-center text-stone-400">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : messages.length === 0 ? (
          /* Kimi 式空状态：一句问候 + 拟真示例问题（点击填入输入框） */
          <div className="h-full min-h-[240px] flex flex-col justify-center px-2">
            <div className="animate-prompt-in text-center mb-6">
              <div className="font-display text-[16px] font-bold text-stone-900">聊聊你的故事</div>
              <div className="mt-1.5 text-[11px] text-stone-400">剧情、角色、设定，想到什么问什么</div>
            </div>
            <div className="space-y-2">
              {[
                { icon: Search, text: '这个章节的核心冲突是什么？', delay: '0.06s', iconBg: 'bg-sky-50', iconColor: 'text-sky-600' },
                { icon: BrainCircuit, text: '主要角色现在的动机是什么？', delay: '0.16s', iconBg: 'bg-violet-50', iconColor: 'text-violet-600' },
                { icon: PenLine, text: '这段对话的节奏怎么样？', delay: '0.26s', iconBg: 'bg-emerald-50', iconColor: 'text-emerald-600' },
              ].map(({ icon: Icon, text, delay, iconBg, iconColor }) => (
                <button
                  key={text}
                  type="button"
                  onClick={() => fillPrompt(text)}
                  style={{ animationDelay: delay }}
                  className="animate-prompt-in group flex w-full items-center gap-2.5 rounded-xl border border-stone-200/80 bg-white px-3 py-2.5 text-left text-xs text-stone-600 transition-all duration-200 hover:-translate-y-0.5 hover:border-emerald-300/80 hover:shadow-[0_10px_24px_-12px_rgba(24,39,32,0.16)]"
                >
                  <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${iconBg}`}>
                    <Icon size={13} className={iconColor} />
                  </span>
                  <span className="flex-1">「{text}」</span>
                  <ArrowUpRight size={12} className="shrink-0 text-stone-300 opacity-0 transition-all group-hover:opacity-100 group-hover:text-emerald-500" />
                </button>
              ))}
            </div>
            <div className="animate-prompt-in mt-5 text-center text-[10px] text-stone-300" style={{ animationDelay: '0.36s' }}>
              选中正文 → 浮气泡「询问」可带引用提问
            </div>
          </div>
        ) : (
          messages.map((m) => (
            <MessageBubble key={m.id} msg={m} sending={sending} />
          ))
        )}
      </div>

      {/* 待处理的引用气泡 */}
      {activeQuote && (
        <div className="animate-message-in mx-4 mb-2 rounded-xl border border-emerald-200/70 bg-emerald-50/80 px-3 py-2 flex items-start gap-2 shrink-0">
          <Quote size={12} className="mt-0.5 text-emerald-600 shrink-0" />
          <div className="flex-1 min-w-0 text-[11px] text-emerald-900 leading-relaxed">
            <div className="font-semibold mb-0.5">将引用 {activeQuote.text.length} 字：</div>
            <div className="line-clamp-2 text-emerald-800/80">
              {activeQuote.text.length > QUOTE_PREVIEW_MAX
                ? activeQuote.text.slice(0, QUOTE_PREVIEW_MAX) + '…'
                : activeQuote.text}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setActiveQuote(null)}
            className="text-emerald-700/60 hover:text-emerald-900 transition shrink-0"
            title="移除引用"
          >
            <X size={12} />
          </button>
        </div>
      )}

      {/* 输入栏 */}
      <div className="px-3 pb-3 pt-2 border-t border-stone-100 shrink-0">
        {/* 思考状态：只渲染三点动画，无文字（修复：原模板字符串写在普通引号里导致常驻显示） */}
        {sending && (
          <div className="flex items-center px-1 pb-1.5" aria-live="polite">
            <span className="flex items-center gap-1.5 h-4">
              <span className="kimi-dot text-emerald-500" />
              <span className="kimi-dot text-emerald-500" style={{ animationDelay: '0.18s' }} />
              <span className="kimi-dot text-emerald-500" style={{ animationDelay: '0.36s' }} />
            </span>
          </div>
        )}
        <div className="rounded-2xl border border-stone-200 bg-white pl-4 pr-1.5 py-1.5 flex items-end gap-1.5 focus-within:border-emerald-400 focus-within:ring-2 focus-within:ring-emerald-200/40 transition shadow-sm">
          <textarea
            id="assistant-chat-input"
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={activeQuote ? '关于这段文字，你想问什么？' : '问 AI 任何关于这部作品的问题…'}
            rows={1}
            className="min-h-[28px] flex-1 resize-none bg-transparent py-1 text-sm leading-6 text-stone-800 placeholder-stone-400 outline-none disabled:opacity-50 max-h-32 overflow-auto"
            disabled={sending}
          />
          <button
            onClick={sending ? stop : send}
            disabled={!sending && !input.trim()}
            className={`h-8 w-8 shrink-0 rounded-full disabled:opacity-30 disabled:cursor-not-allowed flex items-center justify-center transition-all duration-200 active:scale-90 ${sending
                ? 'bg-rose-500 hover:bg-rose-600 text-white'
                : 'bg-emerald-500 hover:bg-emerald-600 hover:shadow-md hover:shadow-emerald-200 text-white'
            }`}
            title={sending ? '停止生成' : '发送（Enter）'}
          >
            {sending ? <Square size={13} /> : <Send size={14} />}
          </button>
        </div>
      </div>
    </div>
  );
}

function MessageBubble({ msg, sending }: {
  msg: ConversationMessage;
  sending?: boolean;
}) {
  const isUser = msg.role === 'user';
  return (
    <div className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
      <div className="max-w-[85%] animate-message-in">
        {msg.quote && (
          <div className="mb-1 rounded-md border border-emerald-200 bg-emerald-50/60 px-2 py-1 text-[10px] text-emerald-800/85 leading-snug">
            <div className="flex items-center gap-1 mb-0.5 text-emerald-700">
              <Quote size={9} />
              <span className="font-semibold">引用</span>
              <span className="text-emerald-600/60">·</span>
              <span>{msg.quote.length} 字</span>
            </div>
            <div className="line-clamp-2">
              {msg.quote.length > QUOTE_PREVIEW_MAX
                ? msg.quote.slice(0, QUOTE_PREVIEW_MAX) + '…'
                : msg.quote}
            </div>
          </div>
        )}
        <div
          className={`rounded-2xl px-3.5 py-2.5 text-xs leading-relaxed ${
            isUser ? 'whitespace-pre-wrap' : ''
          } ${
            isUser
              ? 'bg-gradient-to-br from-emerald-500 to-emerald-600 text-white rounded-br-md shadow-[0_4px_12px_-4px_rgba(16,185,129,0.4)]'
              : 'chat-bubble-ai bg-stone-100 text-stone-800 rounded-bl-md'
          }`}
        >
          {!isUser && sending && !msg.content.trim() ? (
            /* Kimi 式：呼吸圆点 */
            <span className="inline-flex items-center gap-1.5 h-4 min-w-[48px]">
              <span className="kimi-dot" />
              <span className="kimi-dot" style={{ animationDelay: '0.18s' }} />
              <span className="kimi-dot" style={{ animationDelay: '0.36s' }} />
            </span>
          ) : (
            <RichContent text={msg.content} />
          )}
        </div>
      </div>
    </div>
  );
}

/** 把 AI 回复渲染为 Markdown，其中「【第N章】」出处标记渲染成高亮标签（引用溯源）。
 * remark-gfm：启用 GFM 扩展（表格 / 删除线 / 任务列表 / 自动链接），
 * 否则 AI 输出的 Markdown 表格会原样显示为管道符文本。 */
function RichContent({ text }: { text: string }) {
  const parts = text.split(/(【第\d+章[^】]*】)/g);
  if (parts.length === 1) {
    return (
      <div className="chat-markdown">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
      </div>
    );
  }
  return (
    <div className="chat-markdown">
      {parts.map((p, i) =>
        /^【第\d+章[^】]*】$/.test(p) ? (
          <span
            key={i}
            className="mx-0.5 inline-flex items-center rounded bg-emerald-100 px-1 py-px text-[10px] font-semibold text-emerald-700 align-middle cursor-help"
            title="AI 回答引用的作品出处（引用溯源）"
          >
            {p.slice(1, -1)}
          </span>
        ) : (
          <ReactMarkdown key={i} remarkPlugins={[remarkGfm]}>{p}</ReactMarkdown>
        ),
      )}
    </div>
  );
}
