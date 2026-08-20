/**
 * 标杆书预览弹窗：点击榜单任意一本书打开。
 * 内容：书籍信息 + 简介 + 前 N 章原文（N 可切换 3/5/8）+ 「设为标杆并拆解」。
 * 已抓过（initialBook）则直接展示；切换章数时按需重抓。
 *
 * v2 呈现层：复用创作向导的 hwz-* 弹窗骨架 + mk2-* 内容样式（ATELIER）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { Flame, X } from 'lucide-react';
import { fetchMarketBook, type BookDetail, type RankBook } from '../../lib/api/market';
import { Spinner } from './loading';
import '../home/v2/home-v2.css';
import './market-v2.css';

const CHAPTER_OPTIONS = [3, 5, 8];

/** 封面兜底渐变：与首页精装书同一组（按 bookId 稳定取色） */
function coverClass(bookId: string): string {
  let sum = 0;
  for (let i = 0; i < bookId.length; i++) sum += bookId.charCodeAt(i);
  return `hv2-c${sum % 6}`;
}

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
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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

  const title = book?.title ?? meta?.title ?? '书籍预览';
  const author = book?.author ?? meta?.author ?? '';

  return (
    <div
      className="hwz-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="hwz-panel mk2-wide" role="dialog" aria-modal="true">
        {/* 头部：迷你精装封面 + 标题 + 榜单信息 */}
        <div className="hwz-head" style={{ alignItems: 'flex-start' }}>
          <div className={`mk2-thumb ${coverClass(bookId)}`}>
            {title.slice(0, 1)}
          </div>
          <div className="min-w-0" style={{ flex: 1 }}>
            <span className="hwz-step">标杆书预览</span>
            <div className="t" style={{ fontSize: 17 }}>{title}</div>
            {meta ? (
              <div className="mk2-meta">
                <span>{author}</span>
                {meta.category1 && <span className="mk2-cat">{meta.category1}</span>}
                <span>{meta.words}</span>
                <span className="heat"><Flame size={11} /> {meta.heat}</span>
                <span className={meta.status === '连载' ? 'on' : ''}>{meta.status}</span>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  最新：{meta.latest_chapter}
                </span>
              </div>
            ) : (
              author && <div className="mk2-meta"><span>{author}</span></div>
            )}
          </div>
          <button onClick={onClose} className="hwz-x" title="关闭">
            <X size={15} />
          </button>
        </div>

        {/* 内容 */}
        <div className="hwz-body">
          {/* 简介 */}
          <div>
            <div className="hwz-label">简介</div>
            {loading && !book ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {[0, 1, 2].map((i) => (
                  <div key={i} className="mk2-skel" style={{ animationDelay: `${i * 80}ms`, width: `${95 - i * 12}%` }} />
                ))}
              </div>
            ) : (
              <p className="mk2-intro">{book?.intro || '（无简介）'}</p>
            )}
          </div>

          {/* 章数切换 + 原文 */}
          <div>
            <div className="mk2-labelrow" style={{ marginBottom: 12 }}>
              <div className="hwz-label" style={{ marginBottom: 0 }}>原文预览</div>
              <div className="mk2-seg">
                {CHAPTER_OPTIONS.map((n) => (
                  <button
                    key={n}
                    onClick={() => handleChaptersChange(n)}
                    disabled={switching}
                    className={chapters === n && book?.chapters.length === n ? 'on' : ''}
                  >
                    前{n}章
                  </button>
                ))}
              </div>
            </div>

            {(loading || switching) && !book && (
              <div className="mk2-center">
                <span><Spinner size={18} /></span>
                <span>正在抓取正文…</span>
              </div>
            )}

            {book && (
              <div className={`mk2-chaps ${switching ? 'dim' : ''}`}>
                {book.chapters.map((c, i) => (
                  <section key={c.n} className="mk2-chap">
                    {/* 章头（书页感） */}
                    <span className="cn">第 {c.n} 章</span>
                    <h3>{c.title.replace(/^第\d+章\s*/, '')}</h3>
                    {/* 正文（书页质感：衬线 + 首行缩进 + 宽松行距） */}
                    <p>{c.text}</p>
                    {i < book.chapters.length - 1 && (
                      <div className="mk2-chap-div" aria-hidden>
                        · · ·
                      </div>
                    )}
                  </section>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* 底部操作 */}
        <div className="hwz-foot mk2-foot-r">
          <span className="note">
            预览仅用于选题学习；对标遵循「换皮不换骨」边界。
          </span>
          <button onClick={onClose} className="hv2-ghost mk2-sm">
            关闭
          </button>
          <button
            onClick={handleBenchmark}
            disabled={loading || !book}
            className="hv2-cta mk2-sm"
          >
            {loading ? <Spinner size={12} /> : <Flame size={13} />}
            设为标杆并拆解
          </button>
        </div>
      </div>
    </div>
  );
}
