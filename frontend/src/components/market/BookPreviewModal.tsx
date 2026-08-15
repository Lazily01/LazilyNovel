/**
 * 标杆书预览弹窗：点击榜单任意一本书打开。
 * 内容：书籍信息 + 简介 + 前 N 章原文（N 可切换 3/5/8）+ 「设为标杆并拆解」。
 * 已抓过（initialBook）则直接展示；切换章数时按需重抓。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { BookOpen, Flame, X } from 'lucide-react';
import { fetchMarketBook, type BookDetail, type RankBook } from '../../lib/api/market';
import { Spinner } from './loading';

const CHAPTER_OPTIONS = [3, 5, 8];

interface Props {
  bookId: string;
  /** 榜单行数据（类别/字数/热度/状态/最新章），预览头部展示用 */
  meta?: RankBook;
  /** 已抓取的书数据（拆解页复用），有则不再初始请求 */
  initialBook?: BookDetail;
  onClose: () => void;
  /** 用户在弹窗内拍板：这本书作为标杆 */
  onBenchmark: (book: BookDetail) => void;
}

export default function BookPreviewModal({ bookId, meta, initialBook, onClose, onBenchmark }: Props) {
  const [book, setBook] = useState<BookDetail | null>(initialBook ?? null);
  const [chapters, setChapters] = useState(initialBook?.chapters.length ?? 3);
  const [loading, setLoading] = useState(!initialBook);
  const [switching, setSwitching] = useState(false);
  const loadRef = useRef(0);

  const load = useCallback(
    async (n: number, silent = false) => {
      const token = ++loadRef.current;
      if (!silent) setLoading(true);
      else setSwitching(true);
      try {
        const res = await fetchMarketBook(bookId, n);
        if (token !== loadRef.current) return;
        setBook(res);
        setChapters(n);
      } catch (err) {
        if (token !== loadRef.current) return;
        toast.error('抓取失败', { description: err instanceof Error ? err.message : '未知错误' });
      } finally {
        if (token === loadRef.current) {
          setLoading(false);
          setSwitching(false);
        }
      }
    },
    [bookId],
  );

  useEffect(() => {
    if (!initialBook) void load(chapters);
    // 仅首次挂载抓取；章数切换由用户点击触发
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- 只在挂载时抓取一次

  const handleChaptersChange = (n: number) => {
    if (n === chapters && book) return;
    void load(n, true);
  };

  const handleBenchmark = () => {
    if (!book || book.chapters.length === 0) {
      toast.error('还没有抓到正文', { description: '稍等抓取完成后再拆解' });
      return;
    }
    onBenchmark(book);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 backdrop-blur-[2px] p-4 sm:p-8 animate-fade-in"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-3xl max-h-[86vh] flex flex-col rounded-2xl bg-[var(--c-surface)] border border-stone-200 shadow-2xl overflow-hidden">
        {/* 头部 */}
        <div className="px-6 pt-5 pb-4 border-b border-stone-100 shrink-0">
          <div className="flex items-start gap-3">
            <span className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-emerald-500 text-white">
              <BookOpen size={17} />
            </span>
            <div className="min-w-0 flex-1">
              <h2 className="font-display text-lg font-bold text-stone-900 leading-snug">
                {book?.title ?? meta?.title ?? '书籍预览'}
              </h2>
              <div className="text-[12px] text-stone-400 mt-0.5">{book?.author ?? meta?.author ?? ''}</div>
              {meta && (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mt-2 text-[11px] text-stone-500">
                  {meta.category1 && <span className="px-1.5 py-0.5 rounded-full bg-stone-100">{meta.category1}</span>}
                  <span>{meta.words}</span>
                  <span className="flex items-center gap-1 text-orange-600 font-semibold"><Flame size={11} /> {meta.heat}</span>
                  <span className={meta.status === '连载' ? 'text-emerald-600' : ''}>{meta.status}</span>
                  <span className="truncate">最新：{meta.latest_chapter}</span>
                </div>
              )}
            </div>
            <button
              onClick={onClose}
              className="p-1.5 rounded-lg text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition shrink-0"
              title="关闭"
            >
              <X size={17} />
            </button>
          </div>
        </div>

        {/* 内容 */}
        <div className="flex-1 min-h-0 overflow-y-auto px-6 py-4 space-y-4">
          {/* 简介 */}
          <div>
            <div className="text-[11px] font-semibold text-stone-400 mb-1.5">简介</div>
            {loading && !book ? (
              <div className="space-y-1.5">
                {[0, 1, 2].map((i) => (
                  <div key={i} className="h-3.5 rounded bg-stone-100 animate-shimmer-row" style={{ animationDelay: `${i * 80}ms`, width: `${95 - i * 12}%` }} />
                ))}
              </div>
            ) : (
              <p className="text-[13px] text-stone-600 leading-6 whitespace-pre-wrap">{book?.intro || '（无简介）'}</p>
            )}
          </div>

          {/* 章数切换 + 原文 */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <div className="text-[11px] font-semibold text-stone-400">原文预览</div>
              <div className="inline-flex bg-stone-100 rounded-lg p-0.5 gap-0.5">
                {CHAPTER_OPTIONS.map((n) => (
                  <button
                    key={n}
                    onClick={() => handleChaptersChange(n)}
                    disabled={switching}
                    className={`px-2.5 py-1 rounded-[6px] text-[11px] transition-all ${
                      chapters === n && book?.chapters.length === n
                        ? 'bg-white text-stone-900 font-semibold shadow-sm'
                        : 'text-stone-500 hover:text-stone-800'
                    }`}
                  >
                    前{n}章
                  </button>
                ))}
              </div>
            </div>

            {(loading || switching) && !book && (
              <div className="py-10 flex flex-col items-center gap-3">
                <div className="relative w-9 h-9">
                  <div className="absolute inset-0 rounded-full border-2 border-stone-200" />
                  <div className="absolute inset-0 rounded-full border-2 border-emerald-500 border-t-transparent animate-spin" />
                </div>
                <span className="text-[12px] text-stone-400">正在抓取正文…</span>
              </div>
            )}

            {book && (
              <div className={`space-y-4 ${switching ? 'opacity-50 pointer-events-none transition-opacity' : ''}`}>
                {book.chapters.map((c) => (
                  <div key={c.n}>
                    <div className="font-display text-[13px] font-bold text-stone-800 mb-1.5">
                      第{c.n}章 {c.title.replace(/^第\d+章\s*/, '')}
                    </div>
                    <p className="text-[12.5px] text-stone-500 leading-6 whitespace-pre-wrap">{c.text}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* 底部操作 */}
        <div className="px-6 py-4 border-t border-stone-100 shrink-0 flex items-center gap-2.5">
          <span className="text-[11px] text-stone-400 flex-1">
            预览仅用于选题学习；对标遵循「换皮不换骨」边界。
          </span>
          <button onClick={onClose} className="ghost-button inline-flex items-center px-3.5 py-2 text-xs">
            关闭
          </button>
          <button
            onClick={handleBenchmark}
            disabled={loading || !book}
            className="brand-button inline-flex items-center gap-1.5 px-4 py-2 text-xs"
          >
            {loading ? <Spinner size={12} /> : <Flame size={13} />}
            设为标杆并拆解
          </button>
        </div>
      </div>
    </div>
  );
}
