import { useEffect, useRef, useState } from 'react';
import { Send, Image, Square, MessageSquare, FileText, Save } from 'lucide-react';
import { chatStream, importNovel, type Chapter } from '../api';

type Mode = 'chat' | 'import';
const MAX_IMPORT_CHARS = 50000;

interface Props {
  chapter: Chapter | null;
  onMessageSent?: () => void;
  onChapterRefresh?: (chapterId: number) => void;
  onGoToManga?: () => void;
}

export default function ChatPanel({ chapter, onMessageSent, onChapterRefresh, onGoToManga }: Props) {
  const [messages, setMessages] = useState<{ role: string; content: string }[]>([]);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [streamContent, setStreamContent] = useState('');
  const [mode, setMode] = useState<Mode>('chat');
  const [importText, setImportText] = useState('');
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const streamingChapterIdRef = useRef<number | null>(null);
  const userScrolledUp = useRef(false);
  const source = chapter?.content_source ?? null;
  const isImportLocked = source === 'import';
  const isChatLocked = source === 'chat' || (!!chapter && !source && chapter.messages.length > 0);

  const autoResize = (el: HTMLTextAreaElement) => {
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  };

  useEffect(() => {
    // Abort any in-progress stream when switching chapters
    if (abortRef.current) {
      const abortedChapterId = streamingChapterIdRef.current;
      abortRef.current.abort();
      abortRef.current = null;
      if (abortedChapterId !== null) {
        window.setTimeout(() => onChapterRefresh?.(abortedChapterId), 500);
      }
    }
    streamingChapterIdRef.current = null;
    if (chapter) {
      setMessages(chapter.messages.map((m) => ({ role: m.role, content: m.content })));
      setImportText(chapter.content_source === 'import' ? chapter.novel_content || '' : '');
      setMode(chapter.content_source === 'import' ? 'import' : 'chat');
    } else {
      setMessages([]);
      setImportText('');
      setMode('chat');
    }
    setImportError('');
    setStreamContent('');
    setStreaming(false);
  }, [chapter?.id]);

  // Auto-scroll only if user hasn't scrolled up.
  // Use instant scroll during streaming to avoid animation fighting with user scroll.
  useEffect(() => {
    if (!userScrolledUp.current) {
      messagesEndRef.current?.scrollIntoView({ behavior: streaming ? 'instant' : 'smooth' });
    }
  }, [messages, streamContent]);

  // Reset scroll lock when user sends a new message
  useEffect(() => {
    userScrolledUp.current = false;
  }, [messages.length]);

  // Detect manual scroll
  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const handleScroll = () => {
      const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
      userScrolledUp.current = !atBottom;
    };
    el.addEventListener('scroll', handleScroll, { passive: true });
    return () => el.removeEventListener('scroll', handleScroll);
  }, []);

  const handleSend = () => {
    if (!input.trim() || !chapter || streaming || isImportLocked) return;
    const userMsg = { role: 'user', content: input.trim() };
    setMessages((prev) => [...prev, userMsg]);
    setInput('');
    if (textareaRef.current) textareaRef.current.style.height = 'auto';
    setStreaming(true);
    setStreamContent('');

    let accumulated = '';
    streamingChapterIdRef.current = chapter.id;
    abortRef.current = chatStream(
      chapter.id,
      userMsg.content,
      (token) => {
        accumulated += token;
        setStreamContent(accumulated);
      },
      (fullContent) => {
        abortRef.current = null;
        streamingChapterIdRef.current = null;
        setMessages((prev) => [...prev, { role: 'assistant', content: fullContent }]);
        setStreamContent('');
        setStreaming(false);
        onMessageSent?.();
      },
      (err) => {
        abortRef.current = null;
        streamingChapterIdRef.current = null;
        setMessages((prev) => [...prev, { role: 'assistant', content: `错误: ${err}` }]);
        setStreamContent('');
        setStreaming(false);
      },
    );
  };

  const handleAbort = () => {
    const abortedChapterId = streamingChapterIdRef.current;
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    streamingChapterIdRef.current = null;
    if (streamContent) {
      setMessages((prev) => [...prev, { role: 'assistant', content: streamContent + '\n\n[已中止]' }]);
    }
    setStreamContent('');
    setStreaming(false);
    window.setTimeout(() => {
      if (abortedChapterId !== null) {
        onChapterRefresh?.(abortedChapterId);
      } else {
        onMessageSent?.();
      }
    }, 500);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleImportSave = async () => {
    if (!chapter || importing || isChatLocked) return;
    const text = importText.trim();
    if (!text) {
      setImportError('请输入小说内容');
      return;
    }
    if (text.length > MAX_IMPORT_CHARS) {
      setImportError(`内容过长，请控制在 ${MAX_IMPORT_CHARS} 字以内（当前 ${text.length} 字）`);
      return;
    }
    setImporting(true);
    setImportError('');
    try {
      const updated = await importNovel(chapter.id, text);
      setMessages(updated.messages.map((m) => ({ role: m.role, content: m.content })));
      setImportText(updated.novel_content || text);
      onChapterRefresh?.(chapter.id);
    } catch (err: any) {
      setImportError(err.message || '保存失败');
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="flex flex-col h-full">
      {/* Header with mode tabs */}
      <div className="h-12 px-4 md:px-5 border-b border-stone-200 bg-white flex items-center justify-between gap-3 shrink-0">
        <h2 className="text-sm font-bold text-stone-900 tracking-wide shrink-0 flex items-center gap-1.5">
          <span className="text-base">✍️</span>
          第 {chapter?.chapter_number ?? '–'} 话 · 创作批注
        </h2>
        <div className="flex items-center gap-1 bg-stone-100 rounded-lg p-1 border border-stone-200">
          <button
            onClick={() => setMode('chat')}
            disabled={streaming || isImportLocked}
            className={`flex items-center gap-1.5 px-3 py-1 text-xs font-semibold rounded-full transition-all ${
              mode === 'chat'
                ? 'bg-emerald-500 text-white shadow-sm'
                : 'text-stone-500 hover:text-stone-900 hover:bg-white disabled:opacity-30 disabled:cursor-not-allowed'
            }`}
          >
            <MessageSquare size={12} />
            AI 对话
          </button>
          <button
            onClick={() => setMode('import')}
            disabled={streaming || isChatLocked}
            className={`flex items-center gap-1.5 px-3 py-1 text-xs font-semibold rounded-full transition-all ${
              mode === 'import'
                ? 'bg-emerald-500 text-white shadow-sm'
                : 'text-stone-500 hover:text-stone-900 hover:bg-white disabled:opacity-30 disabled:cursor-not-allowed'
            }`}
          >
            <FileText size={12} />
            粘贴小说
          </button>
        </div>
      </div>

      {mode === 'import' ? (
        <div className="flex-1 flex flex-col min-h-0">
          <div className="px-5 pt-4 pb-2 text-xs text-slate-500 leading-relaxed shrink-0">
            {isImportLocked
              ? '本话已导入小说，不能再使用 AI 对话。右侧「漫画」面板可继续生成分镜与漫画图片。'
              : isChatLocked
                ? '本话已使用 AI 对话创作，不能再粘贴小说。请新建下一话后导入已有小说。'
                : '将你已有的小说内容粘贴到下方，保存后本话将锁定为「粘贴小说」模式。'}
          </div>
          <div className="flex-1 px-5 pb-3 min-h-0">
            <textarea
              value={importText}
              onChange={(e) => {
                setImportText(e.target.value);
                if (importError) setImportError('');
              }}
              disabled={isImportLocked || isChatLocked}
              placeholder={`粘贴小说全文…（最长 ${MAX_IMPORT_CHARS} 字）`}
              className="w-full h-full bg-white border border-stone-200 rounded-xl p-5 text-sm text-stone-800
                         placeholder-stone-400 resize-none outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-500 transition disabled:opacity-70
                         leading-8"
            />
          </div>
          <div className="px-5 pb-4 shrink-0 flex items-center justify-between gap-3">
            <div className="text-xs text-slate-500 px-2.5 py-1 rounded-full bg-white/50">
              {importText.length.toLocaleString()} / {MAX_IMPORT_CHARS.toLocaleString()} 字
              {importError && <span className="ml-3 text-rose-500">{importError}</span>}
            </div>
            <button
              onClick={handleImportSave}
              disabled={!chapter || importing || isImportLocked || isChatLocked || !importText.trim()}
              className="flex items-center gap-1.5 px-5 py-2 text-xs font-semibold rounded-lg
                         bg-emerald-500 text-white disabled:opacity-30 disabled:cursor-not-allowed transition hover:bg-emerald-600"
            >
              <Save size={13} />
              {isImportLocked ? '已导入' : importing ? '保存中…' : '保存小说'}
            </button>
          </div>
        </div>
      ) : (
        <>
          {/* Messages */}
          <div ref={scrollContainerRef} className="flex-1 overflow-y-auto px-4 md:px-5 py-4 space-y-4 bg-stone-50">
            {messages.length === 0 && !streaming && (
              <div className="flex flex-col items-center justify-center h-full text-slate-400 gap-3">
                <div className="w-16 h-16 rounded-2xl bg-white border border-stone-200 flex items-center justify-center shadow-sm">
                  <MessageSquare size={26} className="text-emerald-500" />
                </div>
                <span className="text-sm text-stone-500">像写旁批一样，和 AI 讨论这一话的走向</span>
              </div>
            )}
            {messages.map((msg, i) => (
              <div key={i} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                <div
                  className={`max-w-[80%] px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap shadow-sm ${
                    msg.role === 'user'
                      ? 'rounded-2xl rounded-br-md bg-emerald-500 text-white'
                      : 'rounded-2xl rounded-bl-md bg-white text-stone-800 border border-stone-200'
                  }`}
                >
                  {msg.content}
                </div>
              </div>
            ))}
            {streaming && !streamContent && (
              <div className="flex justify-start">
                <div className="flex items-center gap-3 px-4 py-3 rounded-2xl rounded-bl-md bg-white border border-stone-200">
                  <svg className="w-5 h-5 animate-spin text-emerald-500" viewBox="0 0 24 24" fill="none">
                    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
                    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                  </svg>
                  <span className="text-sm text-stone-500">AI 正在翻阅草稿…</span>
                </div>
              </div>
            )}
            {streaming && streamContent && (
              <div className="flex justify-start">
                <div className="max-w-[80%] px-4 py-2.5 rounded-2xl rounded-bl-md bg-white border border-stone-200 text-stone-800 text-sm leading-relaxed whitespace-pre-wrap">
                  {streamContent}
                  <span className="inline-block w-1.5 h-4 ml-0.5 bg-emerald-500 animate-pulse rounded-full" />
                </div>
              </div>
            )}
            {/* Mobile: Go to manga button */}
            {onGoToManga && messages.length > 0 && !streaming && (
              <div className="flex justify-center py-3">
                <button
                  onClick={onGoToManga}
                  className="flex items-center gap-1.5 px-4 py-2 text-xs font-semibold rounded-lg
                         bg-emerald-500 text-white transition hover:bg-emerald-600"
                >
                  <Image size={14} />
                  查看漫画 / 生成分镜
                </button>
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>

          {/* Input */}
          <div className="px-4 py-3 border-t border-stone-200 bg-white">
            <div className="flex items-end gap-2 bg-stone-50 rounded-xl px-4 py-2.5 border border-stone-200 focus-within:ring-2 focus-within:ring-emerald-500/20 focus-within:border-emerald-500 transition">
              <textarea
                ref={textareaRef}
                value={input}
                onChange={(e) => {
                  setInput(e.target.value);
                  autoResize(e.target);
                }}
                onKeyDown={handleKeyDown}
                placeholder="写下这一话的剧情、冲突或角色对白…"
                disabled={isImportLocked}
                rows={1}
                className="flex-1 bg-transparent text-sm text-stone-800 placeholder-stone-400 resize-none outline-none disabled:opacity-50"
                style={{ maxHeight: '160px', overflow: 'auto' }}
              />
              {streaming ? (
                <button
                  onClick={handleAbort}
                  className="p-2.5 rounded-lg bg-rose-500 hover:bg-rose-600 text-white transition shadow-sm shrink-0"
                  title="停止生成"
                >
                  <Square size={16} />
                </button>
              ) : (
                <button
                  onClick={handleSend}
                  disabled={!input.trim() || isImportLocked}
                  className="p-2.5 rounded-lg bg-emerald-500 text-white disabled:opacity-30
                         disabled:cursor-not-allowed transition shrink-0 hover:bg-emerald-600"
                >
                  <Send size={16} />
                </button>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
