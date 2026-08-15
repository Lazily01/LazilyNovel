/**
 * 市场扫榜主流程：扫榜 → 书籍预览弹窗 → 标杆拆解 → 生成选项弹窗 → 新书设定候选 → 一键建书。
 *
 * 单组件内部状态机（rank → benchmark → candidates），不依赖路由。
 * 流程对齐 qimao-novel-scraper skill：扫榜看简介 → 挑标杆 → 拆解 → 候选拍板 → 建书。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  ArrowLeft,
  BookOpen,
  Check,
  CheckCircle2,
  Flame,
  Info,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  TriangleAlert,
  X,
} from 'lucide-react';
import Sidebar, { type SidebarKey } from '../Sidebar';
import { authStore } from '../../lib/auth/authStore';
import type { Story } from '../../lib/api/stories';
import {
  createStoryFromCandidate,
  dissectMarketBook,
  generateMarketCandidates,
  fetchMarketRank,
  type BookDetail,
  type Candidate,
  type CandidatesResponse,
  type Dissection,
  type RankBook,
  type RankResponse,
} from '../../lib/api/market';
import { LLMProgress, ScanProgress, SkeletonCandidates, Spinner } from './loading';
import BookPreviewModal from './BookPreviewModal';

interface Props {
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  /** 建书成功 → 直接进入编辑器 */
  onStoryCreated: (story: Story) => void;
}

type Step =
  | { name: 'rank' }
  | { name: 'benchmark'; book: BookDetail }
  | { name: 'candidates'; book: BookDetail; dissection: Dissection; initial?: CandidatesResponse };

// ─── 常量 ──────────────────────────────────────────────

const SCAN_STEPS = ['连接七猫榜单接口…', '解析榜单数据…', '提炼题材分布与热度断层…'];

const DISSECT_STEPS = [
  '正在分析开局钩子…',
  '正在对照金手指兑现节奏…',
  '正在梳理每章爽点与章末钩子…',
  '正在提炼可迁移的爽感骨架…',
];

const POLICY_NOTES = [
  '男频高保底签约向「都市脑洞 + 强钩子开头」倾斜',
  '新书期热度窗口：23–50 万字 / 2–3 个月，日更稳定是上榜门槛',
  '首页政策动态随榜单更新，扫榜时留意最新征稿方向',
];

function parseHeat(heat: string): number {
  const m = heat.replace(/,/g, '').match(/^([\d.]+)/);
  return m ? Number(m[1]) : 0;
}

function parseWords(words: string): number {
  const m = words.match(/^([\d.]+)/);
  return m ? Number(m[1]) : 0;
}

// ─── 小部件 ────────────────────────────────────────────

function Seg<T extends string>({
  value,
  onChange,
  options,
}: {
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: string }[];
}) {
  return (
    <div className="inline-flex bg-stone-100/80 rounded-lg p-0.5 gap-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          onClick={() => onChange(o.value)}
          className={`px-3 py-1.5 rounded-[6px] text-xs transition-all ${
            value === o.value
              ? 'bg-white text-stone-900 font-semibold shadow-sm'
              : 'text-stone-500 hover:text-stone-800'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// ─── 主组件 ────────────────────────────────────────────

export default function MarketFlow({ onOpenApiKey, onNavigate, onStoryCreated }: Props) {
  const [step, setStep] = useState<Step>({ name: 'rank' });

  const ensureTextApiKey = useCallback((): boolean => {
    const user = authStore.getState().user;
    if (user?.has_active_text_endpoint) return true;
    toast.error('尚未配置文本模型', { description: '拆解与新书设定需要先在「模型设置」里激活一个文本模型端点' });
    onOpenApiKey();
    return false;
  }, [onOpenApiKey]);

  const handleSidebarChange = useCallback(
    (key: SidebarKey) => {
      if (key === 'market') return;
      onNavigate(key);
    },
    [onNavigate],
  );

  return (
    <div className="flex h-screen p-4 gap-4 text-stone-800 bg-[var(--c-bg)]">
      <Sidebar active="market" onChange={handleSidebarChange} onOpenApiKey={onOpenApiKey} />
      <main className="flex-1 flex flex-col min-w-0 rounded-xl bg-[var(--c-surface)] border border-stone-200/80 shadow-sm overflow-hidden">
        {step.name === 'rank' && (
          <RankStep
            onBenchmark={(book) => setStep({ name: 'benchmark', book })}
          />
        )}
        {step.name === 'benchmark' && (
          <BenchmarkStep
            book={step.book}
            ensureTextApiKey={ensureTextApiKey}
            onBack={() => setStep({ name: 'rank' })}
            onCandidates={(dissection, initial) =>
              setStep({ name: 'candidates', book: step.book, dissection, initial })
            }
          />
        )}
        {step.name === 'candidates' && (
          <CandidatesStep
            book={step.book}
            dissection={step.dissection}
            initial={step.initial}
            onBack={() => setStep({ name: 'benchmark', book: step.book })}
            onStoryCreated={onStoryCreated}
          />
        )}
      </main>
    </div>
  );
}

// ═══════════════════════════ 第一步：扫榜 ═══════════════════════════

function RankStep({ onBenchmark }: { onBenchmark: (book: BookDetail) => void }) {
  const [sex, setSex] = useState<'boy' | 'girl'>('boy');
  const [type, setType] = useState<'new' | 'hot'>('new');
  const [time, setTime] = useState<'date' | 'month'>('date');
  const [top, setTop] = useState(20);
  const [data, setData] = useState<RankResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [preview, setPreview] = useState<RankBook | null>(null);

  const runScan = useCallback(async (force = false) => {
    setLoading(true);
    setData(null);
    try {
      const res = await fetchMarketRank({ sex, type, time, top, force });
      setData(res);
    } catch (err) {
      toast.error('扫榜失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setLoading(false);
    }
  }, [sex, type, time, top]);

  // 首屏/筛选变化：优先命中日级缓存（秒回，不触发风控）；「重新扫榜」按钮强制实抓
  useEffect(() => {
    void runScan(false);
  }, [runScan]);

  const genreDist = useMemo(() => {
    const counts = new Map<string, number>();
    for (const b of data?.books ?? []) {
      counts.set(b.category1, (counts.get(b.category1) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6);
  }, [data]);

  // 情报提炼（skill Step 2）：热度断层 + 字数窗口，用真实数据
  const stats = useMemo(() => {
    const books = data?.books ?? [];
    if (books.length === 0) return null;
    const heats = books.map((b) => parseHeat(b.heat)).filter((h) => h > 0);
    const words = books.map((b) => parseWords(b.words)).filter((w) => w > 0);
    const gap = heats.length >= 2 && heats[0] > 0 ? (heats[0] / heats[1]).toFixed(1) : null;
    const topCategory = genreDist[0];
    return {
      gap,
      wordsMin: words.length ? Math.min(...words) : null,
      wordsMax: words.length ? Math.max(...words) : null,
      topCategory,
      dailyCount: books.filter((b) => b.status === '连载').length,
    };
  }, [data, genreDist]);

  const topBook = data?.books[0];

  return (
    <>
      <div className="px-6 pt-5 pb-4 border-b border-stone-100 shrink-0">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500 text-white">
            <TrendingUp size={16} />
          </span>
          <div className="min-w-0">
            <h1 className="font-display text-lg font-bold text-stone-900">市场扫榜</h1>
            <p className="text-xs text-stone-500 mt-0.5">扫榜看简介 → 挑热门赛道里最能打的标杆 → 拆解前 3 章 → 生成新书设定</p>
          </div>
          <div className="ml-auto flex items-center gap-2 shrink-0">
            {data && (
              <span className="text-[11px] text-stone-400 hidden xl:inline">
                {data.label} · {data.date}（缓存一天内更新）
              </span>
            )}
            <button
              onClick={() => void runScan(true)}
              disabled={loading}
              className="ghost-button inline-flex items-center gap-1.5 px-3 py-2 text-xs"
            >
              <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
              重新扫榜
            </button>
            <button
              onClick={() => topBook && setPreview(topBook)}
              disabled={!topBook}
              className="brand-button inline-flex items-center gap-1.5 px-3.5 py-2 text-xs"
            >
              <Flame size={13} />
              挑标杆并拆解
            </button>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2.5 mt-3.5">
          <Seg value={sex} onChange={setSex} options={[{ value: 'boy', label: '男频' }, { value: 'girl', label: '女频' }]} />
          <Seg value={type} onChange={setType} options={[{ value: 'new', label: '新书榜' }, { value: 'hot', label: '热销榜' }]} />
          <Seg value={time} onChange={setTime} options={[{ value: 'date', label: '日榜' }, { value: 'month', label: '月榜' }]} />
          <select
            value={top}
            onChange={(e) => setTop(Number(e.target.value))}
            className="h-[30px] rounded-lg border border-stone-200 bg-white px-2 text-xs text-stone-600 focus:outline-none focus:ring-2 focus:ring-emerald-200"
          >
            {[10, 20, 30, 50].map((n) => (
              <option key={n} value={n}>TOP {n}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto p-5">
        {loading && <ScanProgress steps={SCAN_STEPS} />}

        {!loading && data && (
          <div className="grid lg:grid-cols-[minmax(0,1fr)_300px] gap-5 items-start animate-fade-in">
            {/* 榜单表格：点击行打开书籍预览弹窗 */}
            <div className="rounded-xl border border-stone-200/80 bg-white overflow-hidden">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-[11px] text-stone-400 border-b border-stone-100">
                    <th className="py-2.5 pl-4 pr-2 font-medium">#</th>
                    <th className="py-2.5 px-2 font-medium">书名</th>
                    <th className="py-2.5 px-2 font-medium">类别</th>
                    <th className="py-2.5 px-2 font-medium">字数</th>
                    <th className="py-2.5 px-2 font-medium">热度</th>
                    <th className="py-2.5 px-2 font-medium">状态</th>
                    <th className="py-2.5 pl-2 pr-4 font-medium"></th>
                  </tr>
                </thead>
                <tbody>
                  {data.books.map((b) => (
                    <tr
                      key={b.book_id}
                      onClick={() => setPreview(b)}
                      className="border-b border-stone-50 hover:bg-emerald-50/40 transition-colors cursor-pointer group"
                    >
                      <td className={`py-2.5 pl-4 pr-2 font-display font-bold ${b.rank <= 3 ? 'text-emerald-600 text-[15px]' : 'text-stone-400'}`}>
                        {b.rank}
                      </td>
                      <td className="py-2.5 px-2 min-w-0 max-w-[280px]">
                        <div className="font-semibold text-stone-800 truncate" title={b.title}>{b.title}</div>
                        <div className="text-[11px] text-stone-400 truncate">{b.author}</div>
                      </td>
                      <td className="py-2.5 px-2">
                        <span className="inline-flex px-1.5 py-0.5 rounded-full bg-stone-100 text-[11px] text-stone-500 whitespace-nowrap">
                          {b.category1}
                        </span>
                      </td>
                      <td className="py-2.5 px-2 text-[12px] text-stone-500 whitespace-nowrap">{b.words}</td>
                      <td className="py-2.5 px-2 text-[13px] font-semibold text-orange-600 tabular-nums whitespace-nowrap">{b.heat}</td>
                      <td className="py-2.5 px-2">
                        <span className={`text-[11px] ${b.status === '连载' ? 'text-emerald-600' : 'text-stone-400'}`}>{b.status}</span>
                      </td>
                      <td className="py-2.5 pl-2 pr-4 text-right">
                        <span className="inline-flex items-center gap-1 text-[11px] px-2 py-1 rounded-md border border-stone-200 text-stone-500 opacity-0 group-hover:opacity-100 group-hover:border-emerald-300 group-hover:text-emerald-700 group-hover:bg-emerald-50 transition-all">
                          <BookOpen size={11} /> 预览
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="px-4 py-2.5 border-t border-stone-100 text-[11px] text-stone-400">
                点击任意一本书查看简介与前几章原文预览
              </div>
            </div>

            {/* 右栏：情报提炼 */}
            <div className="flex flex-col gap-4">
              <div className="rounded-xl border border-stone-200/80 bg-white p-4">
                <h3 className="text-[13px] font-bold text-stone-800 mb-3">题材分布（TOP{top}）</h3>
                {genreDist.map(([name, count]) => (
                  <div key={name} className="flex items-center gap-2.5 mb-2.5">
                    <span className="w-11 text-right text-[11px] text-stone-500 shrink-0">{name}</span>
                    <div className="flex-1 h-2 rounded-full bg-stone-100 overflow-hidden">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-emerald-600 transition-all duration-700"
                        style={{ width: `${(count / (data?.books.length ?? 1)) * 100}%` }}
                      />
                    </div>
                    <span className="w-7 text-[11px] text-stone-400 tabular-nums">{count}本</span>
                  </div>
                ))}
                {stats && (
                  <div className="mt-3 pt-3 border-t border-stone-100 grid grid-cols-2 gap-x-3 gap-y-2">
                    <div className="flex flex-col">
                      <span className="text-[10.5px] text-stone-400">热度断层（第1/第2）</span>
                      <span className="text-[13px] font-bold text-orange-600 tabular-nums">
                        {stats.gap ? `${stats.gap}×` : '—'}
                      </span>
                    </div>
                    <div className="flex flex-col">
                      <span className="text-[10.5px] text-stone-400">字数窗口</span>
                      <span className="text-[13px] font-bold text-stone-700 tabular-nums">
                        {stats.wordsMin != null ? `${stats.wordsMin}–${stats.wordsMax}万` : '—'}
                      </span>
                    </div>
                    <div className="flex flex-col">
                      <span className="text-[10.5px] text-stone-400">榜首题材</span>
                      <span className="text-[13px] font-bold text-emerald-700">{stats.topCategory?.[0] ?? '—'}</span>
                    </div>
                    <div className="flex flex-col">
                      <span className="text-[10.5px] text-stone-400">当日更新中</span>
                      <span className="text-[13px] font-bold text-stone-700 tabular-nums">{stats.dailyCount} 本</span>
                    </div>
                  </div>
                )}
              </div>

              <div className="rounded-xl border border-stone-200/80 bg-white p-4">
                <h3 className="text-[13px] font-bold text-stone-800 mb-2.5 flex items-center gap-1.5">
                  <Info size={13} className="text-emerald-600" /> 平台政策动态
                </h3>
                <ul className="space-y-1.5">
                  {POLICY_NOTES.map((n) => (
                    <li key={n} className="text-[11.5px] text-stone-500 leading-5 flex gap-1.5">
                      <span className="text-emerald-500 mt-0.5">·</span>
                      {n}
                    </li>
                  ))}
                </ul>
              </div>

              {topBook && (
                <div className="rounded-xl border border-emerald-200 bg-emerald-50/60 p-4">
                  <h3 className="text-[13px] font-bold text-emerald-800 mb-2 flex items-center gap-1.5">
                    <Flame size={13} /> 本次标杆推荐
                  </h3>
                  <div className="text-[13px] font-semibold text-stone-800">{topBook.title}</div>
                  <p className="text-[11.5px] text-stone-500 leading-5 mt-1.5">
                    赛道占比第一 + 排名第一 + 热度断层领先（{topBook.heat}）+ 标题本身就是完整钩子。
                  </p>
                  <button
                    onClick={() => setPreview(topBook)}
                    className="mt-3 inline-flex items-center gap-1 text-[11.5px] font-semibold text-emerald-700 hover:text-emerald-800"
                  >
                    查看简介并预览前几章 →
                  </button>
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* 书籍预览弹窗：弹窗内拍板「设为标杆并拆解」 */}
      {preview && (
        <BookPreviewModal
          bookId={preview.book_id}
          meta={preview}
          onClose={() => setPreview(null)}
          onBenchmark={(book) => {
            setPreview(null);
            onBenchmark(book);
          }}
        />
      )}
    </>
  );
}

// ═══════════════════════════ 第二步：标杆拆解 ═══════════════════════════

function BenchmarkStep({
  book,
  ensureTextApiKey,
  onBack,
  onCandidates,
}: {
  book: BookDetail;
  ensureTextApiKey: () => boolean;
  onBack: () => void;
  onCandidates: (dissection: Dissection, initial: CandidatesResponse) => void;
}) {
  const [dissection, setDissection] = useState<Dissection | null>(null);
  const [dissecting, setDissecting] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [showGenOptions, setShowGenOptions] = useState(false);

  const runDissect = useCallback(async () => {
    if (!ensureTextApiKey()) return;
    setDissecting(true);
    setDissection(null);
    try {
      const res = await dissectMarketBook(book);
      setDissection(res);
      toast.success('拆解完成', { description: '爽感骨架已提炼（换皮不换骨）' });
    } catch (err) {
      toast.error('拆解失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setDissecting(false);
    }
  }, [book, ensureTextApiKey]);

  const runCandidates = useCallback(
    async (count: number) => {
      if (!dissection) return;
      if (!ensureTextApiKey()) return;
      setGenerating(true);
      try {
        const res = await generateMarketCandidates({
          book_title: book.title,
          book_author: book.author,
          dissection,
          candidate_count: count,
        });
        // 候选结果随步骤传下去，避免下一步重复调用 LLM（省 token）
        onCandidates(dissection, res);
      } catch (err) {
        toast.error('生成候选失败', { description: err instanceof Error ? err.message : '未知错误' });
        setGenerating(false);
      }
    },
    [dissection, book, ensureTextApiKey, onCandidates],
  );

  return (
    <>
      <div className="px-6 pt-5 pb-4 border-b border-stone-100 shrink-0">
        <div className="flex items-center gap-3">
          <button onClick={onBack} className="ghost-button inline-flex items-center gap-1.5 px-3 py-2 text-xs">
            <ArrowLeft size={13} /> 返回扫榜
          </button>
          <h1 className="font-display text-lg font-bold text-stone-900">标杆拆解</h1>
          <span className="text-xs text-stone-400 truncate max-w-[280px]">《{book.title}》· 前 {book.chapters.length} 章</span>
          <div className="ml-auto flex items-center gap-2 shrink-0">
            <span className="hidden md:inline-flex items-center gap-1 px-2 py-1 rounded-full bg-emerald-50 text-emerald-700 text-[11px] font-medium">
              <ShieldCheck size={12} /> 换皮不换骨 · 防抄袭边界
            </span>
            {!dissection && !dissecting && (
              <button onClick={() => void runDissect()} className="brand-button inline-flex items-center gap-1.5 px-3.5 py-2 text-xs">
                <Sparkles size={13} /> 开始拆解
              </button>
            )}
            {dissection && (
              <button
                onClick={() => setShowGenOptions(true)}
                disabled={generating}
                className="brand-button inline-flex items-center gap-1.5 px-3.5 py-2 text-xs"
              >
                {generating ? <Spinner /> : <Sparkles size={13} />}
                {generating ? '生成中…' : '生成新书设定候选'}
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto p-5">
        <div className="grid lg:grid-cols-[300px_minmax(0,1fr)] gap-5 items-start">
          {/* 书信息 + 原文入口 */}
          <div className="flex flex-col gap-4">
            <div className="rounded-xl border border-stone-200/80 bg-white p-4">
              <h3 className="text-[13px] font-bold text-stone-800 mb-2">标杆书信息</h3>
              <div className="font-display text-[15px] font-bold text-stone-900 leading-snug">{book.title}</div>
              <div className="text-[11px] text-stone-400 mt-1 mb-3">{book.author}</div>
              <p className="text-[12px] text-stone-500 leading-6 whitespace-pre-wrap">{book.intro || '（无简介）'}</p>
              <div className="mt-3 pt-3 border-t border-stone-100 text-[11px] text-stone-400 leading-5">
                对标原则：保留「爽感骨架」（身份反差、金手指快速兑现、每章爽点+钩子），世界观、身份、金手指机制全部换掉。
              </div>
            </div>

            <button
              onClick={() => setShowPreview(true)}
              className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2.5 rounded-lg border border-stone-200 bg-white text-[12px] text-stone-600 hover:border-emerald-300 hover:text-emerald-700 hover:bg-emerald-50 transition"
            >
              <BookOpen size={13} />
              查看前 {book.chapters.length} 章原文
            </button>
          </div>

          {/* 拆解 checklist */}
          <div className="rounded-xl border border-stone-200/80 bg-white p-4">
            <h3 className="text-[13px] font-bold text-stone-800 mb-2">爽感骨架拆解（6 项 checklist）</h3>
            {dissecting && <LLMProgress steps={DISSECT_STEPS} />}
            {!dissecting && !dissection && (
              <div className="py-16 text-center">
                <p className="text-[13px] text-stone-400">点击「开始拆解」，AI 将逐项分析前 {book.chapters.length} 章的爽感骨架</p>
              </div>
            )}
            {!dissecting && dissection && (
              <div className="animate-fade-in">
                {dissection.items.map((item) => (
                  <div key={item.key} className="flex gap-2.5 py-3 border-b border-stone-50 last:border-0">
                    <span
                      className={`mt-0.5 flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full ${
                        item.passed ? 'bg-emerald-100 text-emerald-600' : 'bg-amber-100 text-amber-600'
                      }`}
                    >
                      {item.passed ? <Check size={12} strokeWidth={3} /> : <TriangleAlert size={12} />}
                    </span>
                    <div className="min-w-0">
                      <div className="text-[13px] font-semibold text-stone-800">
                        {item.label}
                        <span className={`ml-1.5 text-[11px] font-medium ${item.passed ? 'text-emerald-600' : 'text-amber-600'}`}>
                          {item.conclusion}
                        </span>
                      </div>
                      <div className="text-[12px] text-stone-500 leading-5 mt-0.5">{item.detail}</div>
                    </div>
                  </div>
                ))}
                <div className="mt-3 rounded-lg bg-stone-50 p-3">
                  <div className="text-[11px] font-semibold text-stone-400 mb-1">可迁移的爽感骨架</div>
                  <p className="text-[12.5px] text-stone-700 leading-6">{dissection.skeleton}</p>
                </div>
                {dissection.avoid && (
                  <div className="mt-2 rounded-lg bg-amber-50 p-3">
                    <div className="text-[11px] font-semibold text-amber-600 mb-1">写的时候要避开</div>
                    <p className="text-[12.5px] text-stone-700 leading-6">{dissection.avoid}</p>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 原文预览弹窗（复用已抓数据） */}
      {showPreview && (
        <BookPreviewModal
          bookId={book.book_id}
          initialBook={book}
          onClose={() => setShowPreview(false)}
          onBenchmark={() => setShowPreview(false)}
        />
      )}

      {/* 生成选项弹窗：候选数量拍板（skill Step 7 要求用户确认后再产出） */}
      {showGenOptions && (
        <GenOptionsModal
          onClose={() => setShowGenOptions(false)}
          onConfirm={(count) => {
            setShowGenOptions(false);
            void runCandidates(count);
          }}
        />
      )}
    </>
  );
}

// ─── 生成选项弹窗 ──────────────────────────────────────

function GenOptionsModal({
  onClose,
  onConfirm,
}: {
  onClose: () => void;
  onConfirm: (candidateCount: number) => void;
}) {
  const [count, setCount] = useState(3);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 backdrop-blur-[2px] p-4 animate-fade-in"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-md rounded-2xl bg-[var(--c-surface)] border border-stone-200 shadow-2xl overflow-hidden">
        <div className="px-6 pt-5 pb-4 border-b border-stone-100 flex items-center justify-between">
          <div>
            <h2 className="font-display text-[15px] font-bold text-stone-900">生成新书设定候选</h2>
            <p className="text-[11.5px] text-stone-400 mt-0.5">基于标杆书的爽感骨架，换皮不换骨</p>
          </div>
          <button onClick={onClose} className="p-1.5 rounded-lg text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition">
            <X size={16} />
          </button>
        </div>
        <div className="px-6 py-4 space-y-4">
          <div>
            <div className="text-[12px] font-semibold text-stone-600 mb-2">生成几个候选？</div>
            <Seg
              value={count === 2 ? '2' : '3'}
              onChange={(v) => setCount(Number(v))}
              options={[{ value: '2', label: '2 个候选' }, { value: '3', label: '3 个候选' }]}
            />
            <p className="text-[11px] text-stone-400 mt-2 leading-5">
              每个候选包含：题材、书名、一句话钩子、主角反差、金手指、关键人物、前 3 章钩子。生成后由你拍板选一个建书。
            </p>
          </div>
        </div>
        <div className="px-6 py-4 border-t border-stone-100 flex items-center justify-end gap-2">
          <button onClick={onClose} className="ghost-button inline-flex items-center px-3.5 py-2 text-xs">取消</button>
          <button
            onClick={() => onConfirm(count)}
            className="brand-button inline-flex items-center gap-1.5 px-4 py-2 text-xs"
          >
            <Sparkles size={13} /> 生成 {count} 个候选
          </button>
        </div>
      </div>
    </div>
  );
}

// ═══════════════════════════ 第三步：新书设定候选 ═══════════════════════════

function CandidatesStep({
  book,
  dissection,
  initial,
  onBack,
  onStoryCreated,
}: {
  book: BookDetail;
  dissection: Dissection;
  initial?: CandidatesResponse;
  onBack: () => void;
  onStoryCreated: (story: Story) => void;
}) {
  const [selected, setSelected] = useState(0);
  const [candidates, setCandidates] = useState<Candidate[] | null>(initial?.candidates ?? null);
  const [loading, setLoading] = useState(!initial);
  const [creating, setCreating] = useState(false);
  const genFired = useRef(false);

  // 无初始结果时进入本步骤自动生成（正常流程由拆解页弹窗拍板后传入）
  useEffect(() => {
    if (initial || genFired.current) return;
    genFired.current = true;
    let cancelled = false;
    void (async () => {
      try {
        const res = await generateMarketCandidates({
          book_title: book.title,
          book_author: book.author,
          dissection,
        });
        if (!cancelled) setCandidates(res.candidates);
      } catch (err) {
        toast.error('生成候选失败', { description: err instanceof Error ? err.message : '未知错误' });
        if (!cancelled) setCandidates([]);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [initial, book, dissection]);

  const handleCreate = useCallback(async () => {
    const cand = candidates?.[selected];
    if (!cand) return;
    setCreating(true);
    try {
      const story = await createStoryFromCandidate({
        title: cand.title,
        genre: cand.genre,
        description: `${cand.hook}\n\n主角反差：${cand.hero}\n金手指：${cand.golden_finger}\n关键人物：${cand.supporting}`,
        outline: `前 3 章大纲：\n${cand.chapters.map((c, i) => `第${i + 1}章：${c}`).join('\n')}`,
      });
      toast.success('新书已创建', { description: `《${cand.title}》已创建，进入创作工作流` });
      onStoryCreated(story);
    } catch (err) {
      toast.error('创建失败', { description: err instanceof Error ? err.message : '未知错误' });
      setCreating(false);
    }
  }, [candidates, selected, onStoryCreated]);

  return (
    <>
      <div className="px-6 pt-5 pb-4 border-b border-stone-100 shrink-0">
        <div className="flex items-center gap-3">
          <button onClick={onBack} className="ghost-button inline-flex items-center gap-1.5 px-3 py-2 text-xs">
            <ArrowLeft size={13} /> 返回拆解
          </button>
          <h1 className="font-display text-lg font-bold text-stone-900">新书设定候选</h1>
          <span className="text-xs text-stone-400 truncate">对标《{book.title}》· 爽感骨架已提炼，世界观 / 身份 / 金手指全部换掉</span>
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto p-5">
        {loading && <SkeletonCandidates />}

        {!loading && candidates && candidates.length === 0 && (
          <div className="py-16 text-center text-[13px] text-stone-400">生成失败，请返回拆解页重试</div>
        )}

        {!loading && candidates && candidates.length > 0 && (
          <div className="animate-fade-in">
            <div className={`grid gap-5 ${candidates.length === 2 ? 'lg:grid-cols-2 max-w-4xl' : 'lg:grid-cols-3'}`}>
              {candidates.map((cand, i) => (
                <button
                  key={cand.title}
                  onClick={() => setSelected(i)}
                  className={`relative text-left rounded-xl border bg-white p-5 transition-all duration-200 ${
                    selected === i
                      ? 'border-emerald-400 shadow-[0_0_0_3px_rgba(16,185,129,0.12)]'
                      : 'border-stone-200 hover:border-emerald-200 hover:shadow-md'
                  }`}
                >
                  <span className="absolute -top-2.5 left-4 px-2.5 py-0.5 rounded-full bg-emerald-500 text-white text-[10.5px] font-bold">
                    候选 {['A', 'B', 'C'][i] ?? i + 1} · {cand.genre}
                  </span>
                  {selected === i && (
                    <span className="absolute top-3 right-3 flex h-5 w-5 items-center justify-center rounded-full bg-emerald-500 text-white">
                      <CheckCircle2 size={13} />
                    </span>
                  )}
                  <div className="font-display text-[16px] font-bold text-stone-900 mt-1 leading-snug">{cand.title}</div>
                  <div className="text-[12.5px] text-emerald-700 font-semibold mt-1.5 leading-5">{cand.hook}</div>
                  <div className="mt-3.5 space-y-1.5 text-[12px] text-stone-500 leading-5">
                    <div className="flex gap-2"><span className="w-14 shrink-0 text-stone-400">主角反差</span><span>{cand.hero}</span></div>
                    <div className="flex gap-2"><span className="w-14 shrink-0 text-stone-400">金手指</span><span>{cand.golden_finger}</span></div>
                    <div className="flex gap-2"><span className="w-14 shrink-0 text-stone-400">关键人物</span><span>{cand.supporting}</span></div>
                  </div>
                  <div className="mt-3.5 pt-3 border-t border-dashed border-stone-200 space-y-1">
                    {cand.chapters.map((ch, j) => (
                      <div key={j} className="flex gap-2 text-[11.5px] text-stone-400 leading-5">
                        <span className="w-10 shrink-0 text-stone-500 font-medium">第{j + 1}章</span>
                        <span>{ch}</span>
                      </div>
                    ))}
                  </div>
                </button>
              ))}
            </div>

            <div className="mt-6 flex items-center gap-3">
              <button
                onClick={() => void handleCreate()}
                disabled={creating}
                className="brand-button inline-flex items-center gap-1.5 px-4 py-2.5 text-[13px]"
              >
                {creating ? <Spinner /> : <Sparkles size={14} />}
                {creating ? '正在创建新书…' : `选定候选 ${['A', 'B', 'C'][selected] ?? ''} · 以此创建新书`}
              </button>
              <span className="text-[11.5px] text-stone-400">
                创建后直接进入「创作工作流」：六阶段（需求 → 角色 DNA → 大纲 → 节拍 → 正文 → 润色），前 3 章大纲已自动写入。
              </span>
            </div>
          </div>
        )}
      </div>
    </>
  );
}
