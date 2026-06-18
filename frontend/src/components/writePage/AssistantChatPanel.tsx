/**
 * 写作页右侧栏的「AI 对话」Tab 内容。
 *
 * 设计原则：
 * - 多轮对话承接（区别于 SelectionAIBubble 的一次性变换）。
 * - 接收选区气泡的「询问」事件：选中文字 → 浮气泡点询问 → 这里以引用气泡形式承接。
 * - 引用气泡可显示原文片段；后续 V2 再加回跳定位 / 把回复内容插回正文 等闭环动作。
 *
 * 当前实现：纯前端骨架，对话发送与流式接入下个 PR 接 backend `/api/ai/...`。
 * 之所以不直接用现有 ChatPanel：
 * 1) ChatPanel 与 chapter 强耦合（导入小说全文 / 章节 refresh 等），右侧栏要的是更轻量的"和 AI 聊聊这段"。
 * 2) 引用气泡是这个 panel 独有的承接机制，混进 ChatPanel 反而让那边更乱。
 */
import { useEffect, useRef, useState } from 'react';
import { Send, MessageCircle, Quote, X, Sparkles, Loader2 } from 'lucide-react';

export interface ChatQuote {
  /** 选中的原文（用作引用气泡显示）。 */
  text: string;
  /** ProseMirror 位置，用作未来回跳定位（V2）。 */
  from: number;
  to: number;
  /** 用户输入这条消息时（询问按钮按下时）的时间戳，去重用。 */
  capturedAt: number;
}

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  quote?: ChatQuote;
  pending?: boolean;
}

interface Props {
  /** 当前故事 id —— 后续接 backend 时会带上 */
  storyId: number;
  /** 从父级（WritePage）传入的待处理"询问"引用：变化时插入新的引用气泡到输入框上方 */
  pendingQuote?: ChatQuote | null;
  /** 引用消费完毕通知父级清空 pending */
  onQuoteConsumed?: () => void;
}

const QUOTE_PREVIEW_MAX = 80;

export default function AssistantChatPanel({ storyId, pendingQuote, onQuoteConsumed }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [activeQuote, setActiveQuote] = useState<ChatQuote | null>(null);
  const [sending, setSending] = useState(false);
  const lastQuoteRef = useRef<number | null>(null);
  const scrollerRef = useRef<HTMLDivElement | null>(null);

  // 接收来自 SelectionAIBubble 的"询问"事件。
  // 用 capturedAt 去重，避免同一引用因 props 引用变化重复触发。
  useEffect(() => {
    if (!pendingQuote) return;
    if (lastQuoteRef.current === pendingQuote.capturedAt) return;
    lastQuoteRef.current = pendingQuote.capturedAt;
    setActiveQuote(pendingQuote);
    onQuoteConsumed?.();
    // 聚焦输入框（用 microtask，避免抢走键盘事件）
    queueMicrotask(() => {
      const ta = document.getElementById('assistant-chat-input') as HTMLTextAreaElement | null;
      ta?.focus();
    });
  }, [pendingQuote, onQuoteConsumed]);

  // 自动滚到底
  useEffect(() => {
    const el = scrollerRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  const send = () => {
    const trimmed = input.trim();
    if (!trimmed || sending) return;
    const msgId = `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    const userMsg: ChatMessage = {
      id: msgId,
      role: 'user',
      content: trimmed,
      quote: activeQuote ?? undefined,
    };
    setMessages((m) => [...m, userMsg]);
    setInput('');
    setActiveQuote(null);
    setSending(true);

    // TODO(C2-V2): 接 backend /api/ai/chat（SSE）。这里先打一条占位 assistant 消息，
    // 让交互闭环可见，避免空界面让人误以为坏了。
    const placeholderId = `${msgId}-r`;
    setMessages((m) => [
      ...m,
      { id: placeholderId, role: 'assistant', content: '', pending: true },
    ]);
    setTimeout(() => {
      setMessages((m) =>
        m.map((x) =>
          x.id === placeholderId
            ? {
                ...x,
                pending: false,
                content:
                  '（AI 对话接入开发中）已收到你的问题' +
                  (userMsg.quote ? `，引用片段共 ${userMsg.quote.text.length} 字。` : '。') +
                  ' 下一步会用流式接到后端 LLM 端点，复用你在 API Key 设置中配置的端点。',
              }
            : x,
        ),
      );
      setSending(false);
    }, 600);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  return (
    <div className="-mx-4 -mt-4 flex flex-col h-full min-h-0">
      {/* Header */}
      <div className="px-4 py-2 border-b border-stone-100 flex items-center gap-2 text-stone-500 shrink-0">
        <MessageCircle size={13} className="text-emerald-600" />
        <span className="text-xs font-semibold text-stone-700">AI 对话</span>
        <span className="text-[10px] text-stone-400">·</span>
        <span className="text-[10px] text-stone-400">选中正文，浮气泡点「询问」可送来引用</span>
      </div>

      {/* 消息列表 */}
      <div ref={scrollerRef} className="flex-1 overflow-y-auto px-4 py-3 space-y-3">
        {messages.length === 0 && (
          <div className="h-full min-h-[200px] flex flex-col items-center justify-center text-center text-stone-400">
            <Sparkles size={20} className="mb-2 opacity-60" />
            <div className="text-xs">
              在编辑器里选中文字，点浮气泡的「询问」即可在这里聊聊那段话；
              <br />
              也可以直接输入问题。
            </div>
          </div>
        )}
        {messages.map((m) => (
          <MessageBubble key={m.id} msg={m} />
        ))}
      </div>

      {/* 待处理的引用气泡 */}
      {activeQuote && (
        <div className="mx-4 mb-2 rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 flex items-start gap-2 shrink-0">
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
      <div className="px-4 pb-3 pt-1 border-t border-stone-100 shrink-0">
        <div className="rounded-xl border border-stone-200 bg-white p-2 flex items-end gap-2 focus-within:border-emerald-400 focus-within:ring-2 focus-within:ring-emerald-200/40 transition">
          <textarea
            id="assistant-chat-input"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={activeQuote ? '关于这段文字，你想问什么？' : '问 AI 任何关于这一章的问题…'}
            rows={2}
            className="flex-1 resize-none bg-transparent text-sm text-stone-800 placeholder-stone-400 outline-none disabled:opacity-50"
            disabled={sending}
          />
          <button
            onClick={send}
            disabled={!input.trim() || sending}
            className="h-8 w-8 rounded-lg bg-emerald-500 text-white disabled:opacity-30 disabled:cursor-not-allowed hover:bg-emerald-600 flex items-center justify-center transition"
            title="发送（Enter）"
          >
            {sending ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
          </button>
        </div>
        <div className="mt-1 text-[10px] text-stone-400 px-1">
          Enter 发送 / Shift+Enter 换行 · storyId: {storyId}
        </div>
      </div>
    </div>
  );
}

function MessageBubble({ msg }: { msg: ChatMessage }) {
  const isUser = msg.role === 'user';
  return (
    <div className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
      <div className="max-w-[85%]">
        {/* 引用气泡（仅 user 消息可能有） */}
        {msg.quote && (
          <div className="mb-1 rounded-md border border-emerald-200 bg-emerald-50/60 px-2 py-1 text-[10px] text-emerald-800/85 leading-snug">
            <div className="flex items-center gap-1 mb-0.5 text-emerald-700">
              <Quote size={9} />
              <span className="font-semibold">引用</span>
              <span className="text-emerald-600/60">·</span>
              <span>{msg.quote.text.length} 字</span>
            </div>
            <div className="line-clamp-2">
              {msg.quote.text.length > QUOTE_PREVIEW_MAX
                ? msg.quote.text.slice(0, QUOTE_PREVIEW_MAX) + '…'
                : msg.quote.text}
            </div>
          </div>
        )}
        <div
          className={`rounded-2xl px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap ${
            isUser
              ? 'bg-emerald-500 text-white rounded-br-sm'
              : 'bg-stone-100 text-stone-800 rounded-bl-sm'
          }`}
        >
          {msg.pending ? (
            <span className="inline-flex items-center gap-1 text-stone-500">
              <Loader2 size={11} className="animate-spin" />
              思考中…
            </span>
          ) : (
            msg.content
          )}
        </div>
      </div>
    </div>
  );
}
