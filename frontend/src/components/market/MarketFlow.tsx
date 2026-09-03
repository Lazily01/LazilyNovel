/**
 * 市场扫榜主流程：扫榜 → 书籍预览弹窗 → 标杆拆解 → 生成选项弹窗 → 新书设定候选 → 一键建书。
 *
 * 单组件内部状态机（rank → benchmark → candidates），不依赖路由。
 * 流程对齐 qimao-novel-scraper skill：扫榜看简介 → 挑标杆 → 拆解 → 候选拍板 → 建书。
 *
 * v2 设计概念「快报编辑部」：榜单是报纸——刊头双细线、前三名是头版头条（podium）、
 * 其余走内页账本（ledger）、右栏是一张编辑手记横线稿纸、标杆推荐是主编按 + 红章。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  ArrowLeft,
  BookOpen,
  Check,
  CheckCircle2,
  Flame,
  History,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  X,
} from 'lucide-react';
import Sidebar, { type SidebarKey } from '../Sidebar';
import { authStore } from '../../lib/auth/authStore';
import type { Story } from '../../lib/api/stories';
import {
  createStoryFromCandidate,
  submitMarketDissect,
  submitMarketCandidates,
  getMarketTask,
  fetchMarketRank,
  type BookDetail,
  type Candidate,
  type CandidatesResponse,
  type Dissection,
  type RankBook,
  type RankResponse,
} from '../../lib/api/market';
import { getStoryDraft, listStoryDrafts, markStoryDraft, saveStoryDraft, type StoryDraftItem } from '../../lib/api';
import { HonestProgress, SkeletonCandidates, Spinner } from './loading';
import BookPreviewModal from './BookPreviewModal';
import '../home/v2/home-v2.css';
import './market-v2.css';

interface Props {
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  /** 建书成功 → 直接进入编辑器 */
  onStoryCreated: (story: Story) => void;
}

/** 轮询后台任务直到完成/失败（组件卸载后闭包仍会继续：完成即写草稿+全局通知）。 */
async function waitMarketTask(taskId: string, timeoutMs = 300_000): Promise<Record<string, unknown>> {
  const start = Date.now();
  for (;;) {
    const t = await getMarketTask(taskId);
    if (t.status === 'completed') return t.result ?? {};
    if (t.status === 'failed') throw new Error(t.error || '任务失败');
    if (Date.now() - start > timeoutMs) throw new Error('任务超时，请稍后重试');
    await new Promise((r) => setTimeout(r, 2000));
  }
}

type Step =
  | { name: 'rank' }
  | { name: 'benchmark'; book: BookDetail; dissection?: Dissection }
  | { name: 'candidates'; book: BookDetail; dissection: Dissection; initial?: CandidatesResponse };

// ─── 常量 ──────────────────────────────────────────────

const POLICY_NOTES = [
  '男频高保底签约向「都市脑洞 + 强钩子开头」倾斜',
  '新书期热度窗口：23–50 万字 / 2–3 个月，日更稳定是上榜门槛',
  '首页政策动态随榜单更新，扫榜时留意最新征稿方向',
];

/** 题材色带的六色油墨（与封面渐变同族） */
const GENRE_INK = ['#0a7a4d', '#b45309', '#3d537e', '#8a3a44', '#5a4a80', '#20706c'];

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
    <div className="mk2-seg">
      {options.map((o) => (
        <button
          key={o.value}
          onClick={() => onChange(o.value)}
          className={value === o.value ? 'on' : ''}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** 刊头上的流程刻度：扫榜 → 拆解 → 拍板 */
function StepMarks({ now }: { now: 0 | 1 | 2 }) {
  const names = ['扫榜', '拆解', '拍板'];
  return (
    <span className="mk2-steps">
      {names.map((n, i) => (
        <span key={n}>
          {i > 0 && <span style={{ opacity: 0.5 }}> → </span>}
          <i className={i === now ? 'now' : ''}>{n}</i>
        </span>
      ))}
    </span>
  );
}

// ─── 主组件 ────────────────────────────────────────────

export default function MarketFlow({ onOpenApiKey, onNavigate, onStoryCreated }: Props) {
  const [step, setStep] = useState<Step>({ name: 'rank' });
  // 历史建书：候选快照(云端) + 历史弹窗
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState<StoryDraftItem[]>([]);
  const [histKind, setHistKind] = useState<'dissect' | 'candidates'>('dissect');
  const KIND_TAB: Record<string, 'dissect' | 'candidates'> = {
    market_dissect: 'dissect',
    market_candidates: 'candidates',
    gen_wizard: 'candidates',
  };
  const openHistory = () => {
    void listStoryDrafts().then(setHistory).catch(() => setHistory([]));
    setHistoryOpen(true);
  };

  // 打开市场页：不强制跳进上次流程(用户觉得奇怪)——改为在排名页顶部显示提示条，点「恢复继续」才进入
  const [resumeDraft, setResumeDraft] = useState<{
    status?: string;
    book?: BookDetail;
    dissection?: Dissection;
    candidates?: Candidate[];
  } | null>(null);

  useEffect(() => {
    try {
      const raw = localStorage.getItem('lazilynovel.marketDraft');
      if (!raw) return;
      const d = JSON.parse(raw) as {
        status?: string;
        book?: BookDetail;
        dissection?: Dissection;
        candidates?: Candidate[];
      };
      if (!d.book?.title) return;
      setResumeDraft(d);
      // 断点续传：有未完成的拆解/候选，进市场直接回到那一步（可「丢弃」清除）
      if (d.status === 'candidates' && d.candidates) {
        setStep({
          name: 'candidates',
          book: d.book,
          dissection: d.dissection!,
          initial: { candidates: d.candidates, reasoning: '' },
        });
        toast.info(`已恢复《${d.book.title}》的新书候选`);
      } else if (d.book) {
        setStep({ name: 'benchmark', book: d.book });
        toast.info(`已回到上次拆解《${d.book.title}》`);
      }
    } catch { /* 草稿损坏略过 */ }
  }, []);

  const resumeFromDraft = () => {
    const d = resumeDraft;
    if (!d) return;
    if (d.status === 'candidates' && d.candidates) {
      setStep({
        name: 'candidates',
        book: d.book!,
        dissection: d.dissection!,
        initial: { candidates: d.candidates, reasoning: '' },
      });
      toast.info(`已恢复《${d.book!.title}》的新书候选`);
    } else if (d.book) {
      setStep({ name: 'benchmark', book: d.book });
      toast.info(`已进入上次拆解《${d.book.title}》`);
    }
  };

  const discardDraft = () => {
    localStorage.removeItem('lazilynovel.marketDraft');
    setResumeDraft(null);
  };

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
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <Sidebar active="market" onChange={handleSidebarChange} onOpenApiKey={onOpenApiKey} />
      <main className="hv2-shell flex-1 flex flex-col min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm overflow-hidden">
        <div className="hv2-noise" />
        <div className="hv2-orb hv2-orb-a" />
        <div className="hv2-orb hv2-orb-b" />
        <div className="mk2-inner">
          {step.name === 'rank' && (
            <RankStep
              onBenchmark={(book) => setStep({ name: 'benchmark', book })}
              onOpenHistory={openHistory}
              resumeDraft={resumeDraft}
              onResume={resumeFromDraft}
              onDiscard={discardDraft}
            />
          )}
          {step.name === 'benchmark' && (
            <BenchmarkStep
              book={step.book}
              initialDissection={step.dissection}
              ensureTextApiKey={ensureTextApiKey}
              onBack={() => setStep({ name: 'rank' })}
              onOpenHistory={openHistory}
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
              onOpenHistory={openHistory}
            />
          )}
        </div>
      </main>

      {/* 扫榜记录弹窗：拆解与候选快照（花token生成的都会留档，可恢复/继续） */}
      {historyOpen && (
        <div className="mk2-modal" onClick={() => setHistoryOpen(false)}>
          <div className="mk2-modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="mk2-modal-head">
              <span>扫榜记录 · 花过的 token 都在这里</span>
              <button className="hv2-ghost mk2-sm" onClick={() => setHistoryOpen(false)}>关闭</button>
            </div>
            <div className="mk2-modal-tabs">
              {(
                [
                  ['dissect', '拆解记录'],
                  ['candidates', '候选记录'],
                ] as const
              ).map(([k, label]) => (
                <span
                  key={k}
                  className={`mk2-modal-tab${histKind === k ? ' on' : ''}`}
                  onClick={() => setHistKind(k)}
                >
                  {label}
                </span>
              ))}
            </div>
            <div className="mk2-modal-list">
              {(history ?? []).filter((h) => (KIND_TAB[h.kind] ?? h.kind) === histKind).length === 0 && (
                <div className="mk2-empty">
                  {histKind === 'dissect' ? '还没有拆解记录——对标杆做一次拆解后自动存档' : '还没有候选记录——生成新书候选后自动存档'}
                </div>
              )}
              {history
                .filter((h) => (KIND_TAB[h.kind] ?? h.kind) === histKind)
                .map((h) => (
                  <div key={h.id} className="mk2-history-row">
                    <span className={`mk2-htag ${h.status === 'created' ? 'done' : ''}`}>
                      {histKind === 'dissect' ? '拆解' : h.status === 'created' ? '已建书' : '待建书'}
                    </span>
                    <span className="mk2-history-title">{h.title}</span>
                    <span className="mk2-history-time">{(h.updated_at ?? '').slice(0, 10)}</span>
                    <button
                      className="hv2-ghost mk2-sm"
                      onClick={() => {
                        void (async () => {
                          try {
                            const d = await getStoryDraft(h.id);
                            const p = (d.payload ?? {}) as {
                              book?: BookDetail;
                              dissection?: Dissection;
                              candidates?: Candidate[];
                            };
                            if (histKind === 'dissect') {
                              if (p.book?.title && p.dissection?.items) {
                                setStep({ name: 'benchmark', book: p.book, dissection: p.dissection });
                                setHistoryOpen(false);
                              } else {
                                toast.info('这份拆解记录不完整，无法恢复（可能是早期测试数据）');
                              }
                              return;
                            }
                            if (p.book && p.dissection && p.candidates) {
                              setStep({
                                name: 'candidates',
                                book: p.book,
                                dissection: p.dissection,
                                initial: { candidates: p.candidates, reasoning: '' },
                              });
                              setHistoryOpen(false);
                            } else {
                              toast.info('这份快照不完整，无法恢复');
                            }
                          } catch {
                            toast.error('恢复失败，请重试');
                          }
                        })();
                      }}
                    >
                      {histKind === 'dissect' ? '查看拆解' : h.status === 'created' ? '去写作' : '恢复候选'}
                    </button>
                  </div>
                ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// ═══════════════════════════ 第一步：扫榜 ═══════════════════════════

function RankStep({
  onBenchmark,
  onOpenHistory,
  resumeDraft,
  onResume,
  onDiscard,
}: {
  onBenchmark: (book: BookDetail) => void;
  onOpenHistory: () => void;
  resumeDraft: { book?: BookDetail } | null;
  onResume: () => void;
  onDiscard: () => void;
}) {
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

  const books = data?.books ?? [];
  const podium = books.slice(0, 3);
  const ledger = books.slice(3);
  const topBook = books[0];
  const total = books.length || 1;

  return (
    <>
      {/* 刊头 */}
      {resumeDraft?.book?.title && (
        <div className="mk2-resume">
          <span>上次拆解《{resumeDraft.book.title}》还没拍板 — 已保留</span>
          <button onClick={onResume} className="hv2-cta mk2-sm">恢复继续</button>
          <button onClick={onDiscard} className="hv2-ghost mk2-sm">丢弃</button>
        </div>
      )}
      <div className="mk2-mast">
        <div className="min-w-0">
          <div className="mk2-mast-kicker">七猫实时榜单 · 选题情报</div>
          <h1 className="mk2-mast-title">市场扫榜</h1>
        </div>
        <div className="mk2-mast-r">
          {data && (
            <div className="mk2-issue">
              <b>{data.label}</b>
              <span>{data.date} · 缓存一天内更新</span>
            </div>
          )}
          <button
            onClick={onOpenHistory}
            className="hv2-ghost mk2-sm"
          >
            <History size={13} />
            扫榜记录
          </button>
          <button
            onClick={() => topBook && setPreview(topBook)}
            disabled={!topBook}
            className="hv2-cta mk2-sm"
          >
            <Flame size={13} />
            挑标杆并拆解
          </button>
        </div>
      </div>
      <div className="mk2-rule" />

      {/* 版次筛选 + 流程刻度 */}
      <div className="mk2-filters">
        <Seg value={sex} onChange={setSex} options={[{ value: 'boy', label: '男频' }, { value: 'girl', label: '女频' }]} />
        <Seg value={type} onChange={setType} options={[{ value: 'new', label: '新书榜' }, { value: 'hot', label: '热销榜' }]} />
        <Seg value={time} onChange={setTime} options={[{ value: 'date', label: '日榜' }, { value: 'month', label: '月榜' }]} />
        <select
          value={top}
          onChange={(e) => setTop(Number(e.target.value))}
          className="mk2-select"
        >
          {[10, 20, 30, 50].map((n) => (
            <option key={n} value={n}>TOP {n}</option>
          ))}
        </select>
        <StepMarks now={0} />
      </div>

      <div className="mk2-body">
        {loading && <HonestProgress text="正在获取七猫榜单并解析，稍候…" />}

        {!loading && data && (
          <>
            <div className="mk2-rank-hero">
              {/* 头版头条：前三名 */}
              {podium.length > 0 && (
                <section className="mk2-podium">
                  {podium.map((b, i) => (
                    <button
                      key={b.book_id}
                      className={`mk2-pod ${i === 0 ? 'lead' : ''}`}
                      style={{ animationDelay: `${i * 90}ms` }}
                      onClick={() => setPreview(b)}
                    >
                      <span className="mk2-pod-rank">{b.rank}</span>
                      <span className="mk2-stamp">{b.category1}</span>
                      <h3 className="mk2-pod-t" title={b.title}>{b.title}</h3>
                      <div className="mk2-pod-by">{b.author} · {b.words} · {b.status}</div>
                      <div className="mk2-pod-heat">
                        <span className="v">{b.heat}</span>
                        <span className="l">热度</span>
                      </div>
                    </button>
                  ))}
                </section>
              )}

              {/* 主编按：与前三名同一行，自动匹配最高卡片的高度 */}
              {topBook && (
                <div className="mk2-editor">
                  <span className="mk2-seal">荐</span>
                  <div className="l">主编按 · 本期标杆</div>
                  <div className="t">《{topBook.title}》</div>
                  <p>
                    赛道占比第一 + 排名第一 + 热度断层领先（{topBook.heat}），标题本身就是完整钩子。
                  </p>
                  <button onClick={() => setPreview(topBook)}>
                    翻阅简介与前几章 →
                  </button>
                </div>
              )}
            </div>

            <div className="mk2-layout">
              <div className="min-w-0">
                {/* 内页账本：第 4 名起 */}
              <section className="mk2-ledger">
                <div className="mk2-row head">
                  <span>#</span>
                  <span>书名</span>
                  <span>类别</span>
                  <span>字数</span>
                  <span>热度</span>
                  <span>状态</span>
                </div>
                {ledger.map((b) => (
                  <button key={b.book_id} className="mk2-row" onClick={() => setPreview(b)}>
                    <span className="rk">{b.rank}</span>
                    <span className="tt">
                      <b>{b.title}</b>
                      <em>{b.author}</em>
                    </span>
                    <span className="cat">{b.category1}</span>
                    <span className="wd">{b.words}</span>
                    <span className="ht">{b.heat}</span>
                    <span className={`st ${b.status === '连载' ? 'on' : ''}`}>{b.status}</span>
                  </button>
                ))}
                <div className="mk2-ledger-note">
                  点击任意一本书查看简介与前几章原文预览
                </div>
              </section>
            </div>

              {/* 编辑手记 */}
              <aside className="mk2-rail">
              <div className="mk2-notes">
                <div className="mk2-notes-h">
                  编辑手记
                  <button className="mk2-notes-history" onClick={onOpenHistory}>
                    <History size={12} /> 扫榜记录
                  </button>
                </div>

                <div className="mk2-notes-sec">题材版图 · TOP{top}</div>
                <div className="mk2-band">
                  {genreDist.map(([name, count], i) => (
                    <span
                      key={name}
                      style={{ width: `${(count / total) * 100}%`, background: GENRE_INK[i % GENRE_INK.length] }}
                      title={`${name} ${count} 本`}
                    />
                  ))}
                </div>
                <ul className="mk2-legend">
                  {genreDist.map(([name, count], i) => (
                    <li key={name}>
                      <i style={{ background: GENRE_INK[i % GENRE_INK.length] }} />
                      {name} <b>{count}</b>
                    </li>
                  ))}
                </ul>

                {stats && (
                  <>
                    <div className="mk2-notes-sec">关键情报</div>
                    <div className="mk2-intel-hero">
                      <span className="v">{stats.gap ? `${stats.gap}×` : '—'}</span>
                      <span className="l">热度断层<br />第 1 名 / 第 2 名</span>
                    </div>
                    <div className="mk2-intel-grid">
                      <div>
                        <b>{stats.wordsMin != null ? `${stats.wordsMin}–${stats.wordsMax}万` : '—'}</b>
                        <span>字数窗口</span>
                      </div>
                      <div>
                        <b>{stats.topCategory?.[0] ?? '—'}</b>
                        <span>榜首题材</span>
                      </div>
                      <div>
                        <b>{stats.dailyCount} 本</b>
                        <span>当日更新中</span>
                      </div>
                    </div>
                  </>
                )}

                <div className="mk2-notes-sec">政策动态</div>
                <ul className="mk2-policy">
                  {POLICY_NOTES.map((n) => (
                    <li key={n}>{n}</li>
                  ))}
                </ul>
              </div>
              </aside>
            </div>
          </>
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
  initialDissection,
  ensureTextApiKey,
  onBack,
  onCandidates,
  onOpenHistory,
}: {
  book: BookDetail;
  initialDissection?: Dissection | null;
  ensureTextApiKey: () => boolean;
  onBack: () => void;
  onCandidates: (dissection: Dissection, initial: CandidatesResponse) => void;
  onOpenHistory: () => void;
}) {
  const [dissection, setDissection] = useState<Dissection | null>(initialDissection ?? null);
  const [dissecting, setDissecting] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [showGenOptions, setShowGenOptions] = useState(false);
  // 拆解草稿：进行中/完成都本地持久化（刷新/返回/任务中心可恢复）
  const MARKET_DRAFT_KEY = 'lazilynovel.marketDraft';
  const [marketDraft, setMarketDraft] = useState<{
    status: 'running' | 'done';
    title: string;
    book: BookDetail;
    dissection?: Dissection;
  } | null>(null);

  useEffect(() => {
    try {
      const raw = localStorage.getItem(MARKET_DRAFT_KEY);
      if (!raw || dissection) return;
      const d = JSON.parse(raw) as {
        status?: string;
        title: string;
        book?: BookDetail;
        dissection?: Dissection;
        task_id?: string;
      };
      if (d.dissection?.items) {
        setMarketDraft({ status: 'done', title: d.title, book: d.book!, dissection: d.dissection });
      } else if (d.task_id) {
        // 后台任务可能已跑完：进入时自动取回结果，避免重复花钱
        setMarketDraft({ status: 'running', title: d.title, book: d.book! });
        void (async () => {
          try {
            const t = await getMarketTask(d.task_id!);
            if (t.status === 'completed' && t.result?.dissection) {
              const dissection = t.result.dissection as Dissection;
              localStorage.setItem(
                MARKET_DRAFT_KEY,
                JSON.stringify({ status: 'done', title: d.title, book: d.book, dissection }),
              );
              setMarketDraft({ status: 'done', title: d.title, book: d.book!, dissection });
              setDissection(dissection);
              toast.success(`《${d.title}》拆解已完成`);
            } else if (t.status === 'failed') {
              toast.error(`拆解失败：${t.error || '请重试'}`);
            }
          } catch { /* 任务文件已被清理 */ }
        })();
      }
    } catch { /* 忽略损坏草稿 */ }
  }, [dissection]);

  const runDissect = useCallback(async () => {
    if (!ensureTextApiKey()) return;
    setDissecting(true);
    setDissection(null);
    try {
      const { task_id } = await submitMarketDissect(book);
      // 后台任务已提交：切走/刷新后任务中心可见，任务继续跑
      localStorage.setItem(
        MARKET_DRAFT_KEY,
        JSON.stringify({ status: 'running', task_id, title: book.title, book }),
      );
      const res = await waitMarketTask(task_id);
      const dissection = res.dissection as Dissection;
      localStorage.setItem(
        MARKET_DRAFT_KEY,
        JSON.stringify({ status: 'done', title: book.title, book, dissection }),
      );
      setDissection(dissection);
      toast.success('拆解完成', { description: '爽感骨架已提炼（换皮不换骨）' });
      // 拆解云存档（扫榜记录）：花token生成的就该留档，关闭页面后可恢复
      try {
        await saveStoryDraft({
          kind: 'market_dissect',
          title: book.title,
          payload: { book, dissection },
        });
      } catch {
        /* 存档失败不阻塞 */
      }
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
        const { task_id } = await submitMarketCandidates({
          book_title: book.title,
          book_author: book.author,
          dissection,
          candidate_count: count,
        });
        // 后台任务已提交：切走/刷新后任务中心可见，任务继续跑
        localStorage.setItem(
          MARKET_DRAFT_KEY,
          JSON.stringify({ status: 'running', task_id, kind: 'candidates', title: book.title, book, dissection }),
        );
        const data = await waitMarketTask(task_id);
        const res = (data.candidates ?? {}) as CandidatesResponse;
        // 候选已生成（花了钱）→ 草稿升级为候选态：关闭后可恢复，不重复生成
        localStorage.setItem(
          MARKET_DRAFT_KEY,
          JSON.stringify({
            status: 'candidates',
            title: book.title,
            book,
            dissection,
            candidates: res.candidates,
          }),
        );
        // 候选结果随步骤传下去，避免下一步重复调用 LLM（省 token）
        onCandidates(dissection, res);
      } catch (err) {
        toast.error('生成候选失败', { description: err instanceof Error ? err.message : '未知错误' });
        setGenerating(false);
      }
    },
    [dissection, book, ensureTextApiKey, onCandidates],
  );

  const restoreDraft = () => {
    if (!marketDraft) return;
    setDissection(marketDraft.dissection ?? null);
    setMarketDraft(null);
    toast.info(`已恢复《${marketDraft.title}》的拆解结果`);
  };
  const discardDraft = () => {
    localStorage.removeItem(MARKET_DRAFT_KEY);
    setMarketDraft(null);
  };

  return (
    <>
      {/* 拆解草稿恢复条 */}
      {marketDraft && (
        <div className="mk2-mast" style={{ borderBottom: '1px solid var(--c-border)', paddingBottom: 10 }}>
          <span className="mk2-mast-kicker" style={{ color: 'var(--c-brand-brown, #8a5a32)' }}>
            {marketDraft.status === 'running'
              ? `上次拆解《${marketDraft.title}》没跑完 — 重新开始即可`
              : `上次拆解《${marketDraft.title}》还没拍板 — 已保留`}
          </span>
          <span className="mk2-mast-r" style={{ gap: 8 }}>
            <button onClick={onOpenHistory} className="hv2-ghost mk2-sm" style={{ padding: '6px 14px', fontSize: 12 }}>
              <History size={12} /> 扫榜记录
            </button>
            {marketDraft.status === 'done' ? (
              <button onClick={restoreDraft} className="hv2-cta mk2-sm" style={{ padding: '6px 14px', fontSize: 12 }}>
                恢复继续
              </button>
            ) : (
              <button onClick={() => void runDissect()} className="hv2-cta mk2-sm" style={{ padding: '6px 14px', fontSize: 12 }}>
                重新拆解
              </button>
            )}
            <button onClick={discardDraft} className="hv2-ghost mk2-sm">
              丢弃
            </button>
          </span>
        </div>
      )}
      {/* 刊头（解剖台） */}
      <div className="mk2-mast">
        <div className="min-w-0">
          <div className="mk2-mast-kicker">解剖台 · 换皮不换骨</div>
          <h1 className="mk2-mast-title">标杆拆解</h1>
        </div>
        <div className="mk2-mast-r">
          <button onClick={onBack} className="hv2-ghost mk2-sm">
            <ArrowLeft size={13} /> 返回扫榜
          </button>
          <span className="mk2-shield">
            <ShieldCheck size={12} /> 防抄袭边界
          </span>
          {!dissection && !dissecting && (
            <button onClick={() => void runDissect()} className="hv2-cta mk2-sm">
              <Sparkles size={13} /> 开始拆解
            </button>
          )}
          {dissection && (
            <button
              onClick={() => setShowGenOptions(true)}
              disabled={generating}
              className="hv2-cta mk2-sm"
            >
              {generating ? <Spinner /> : <Sparkles size={13} />}
              {generating ? '生成中…' : '生成新书设定候选'}
            </button>
          )}
        </div>
      </div>
      <div className="mk2-rule" />
      <div className="mk2-filters">
        <span style={{ fontSize: 12, color: 'var(--c-text-soft)' }}>
          案卷：《{book.title}》· {book.author} · 前 {(book.chapters ?? []).length} 章
        </span>
        <StepMarks now={1} />
      </div>

      <div className="mk2-body">
        <div className="mk2-bm-grid">
          {/* 案卷：书信息 + 原文入口 */}
          <div className="mk2-aside">
            <div className="mk2-card">
              <h3 className="mk2-h3">标杆案卷</h3>
              <div className="mk2-book-t">{book.title}</div>
              <div className="mk2-book-a">{book.author}</div>
              <p className="mk2-book-i">{book.intro || '（无简介）'}</p>
              <div className="mk2-book-note">
                对标原则：保留「爽感骨架」（身份反差、金手指快速兑现、每章爽点+钩子），世界观、身份、金手指机制全部换掉。
              </div>
            </div>

            <button
              onClick={() => setShowPreview(true)}
              className="hv2-ghost mk2-sm mk2-srcbtn"
            >
              <BookOpen size={13} />
              查看前 {(book.chapters ?? []).length} 章原文
            </button>
          </div>

          {/* 批注单：爽感骨架 checklist */}
          <div className="mk2-card">
            <h3 className="mk2-h3">爽感骨架批注单（6 项）</h3>
            {dissecting && (
            <HonestProgress
              text={`正在拆解《${book.title}》——分析开局钩子、金手指节奏、章末钩子…`}
            />
          )}
            {!dissecting && !dissection && (
              <div className="mk2-empty">
                点击「开始拆解」，AI 将逐项批注前 {(book.chapters ?? []).length} 章的爽感骨架
              </div>
            )}
            {!dissecting && dissection && (
              <div className="mk2-items">
                {dissection.items.map((item, i) => (
                  <div key={item.key} className="mk2-item" style={{ animationDelay: `${i * 70}ms` }}>
                    <span className="mk2-num">{String(i + 1).padStart(2, '0')}</span>
                    <span className={`mk2-dot ${item.passed ? 'ok' : 'warn'}`}>
                      {item.passed ? <Check size={13} strokeWidth={3} /> : <TriangleAlert size={13} />}
                    </span>
                    <div className="min-w-0">
                      <div className="mk2-item-t">
                        {item.label}
                        <span className={`c ${item.passed ? 'ok' : 'warn'}`}>
                          {item.conclusion}
                        </span>
                      </div>
                      <div className="mk2-item-d">{item.detail}</div>
                    </div>
                  </div>
                ))}
                <div className="mk2-note">
                  <div className="l">可迁移的爽感骨架</div>
                  <p>{dissection.skeleton}</p>
                </div>
                {dissection.avoid && (
                  <div className="mk2-warn">
                    <div className="l">写的时候要避开</div>
                    <p>{dissection.avoid}</p>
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
      className="hwz-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="hwz-panel" style={{ maxWidth: 460 }} role="dialog" aria-modal="true">
        <div className="hwz-head">
          <span className="hwz-step">付印前拍板</span>
          <span className="t">生成新书设定候选</span>
          <button onClick={onClose} className="hwz-x" title="关闭">
            <X size={15} />
          </button>
        </div>
        <div className="hwz-body">
          <div>
            <div className="hwz-label">出几份清样？</div>
            <Seg
              value={count === 2 ? '2' : '3'}
              onChange={(v) => setCount(Number(v))}
              options={[{ value: '2', label: '2 份清样' }, { value: '3', label: '3 份清样' }]}
            />
            <p className="hwz-note" style={{ marginTop: 10, lineHeight: 1.7 }}>
              每份清样包含：题材、书名、一句话钩子、主角反差、金手指、关键人物、前 3 章钩子。出稿后由你拍板选一份建书。
            </p>
          </div>
        </div>
        <div className="hwz-foot mk2-foot-r">
          <button onClick={onClose} className="hv2-ghost mk2-sm">取消</button>
          <button onClick={() => onConfirm(count)} className="hv2-cta mk2-sm">
            <Sparkles size={13} /> 出 {count} 份清样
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
  onOpenHistory,
}: {
  book: BookDetail;
  dissection: Dissection;
  initial?: CandidatesResponse;
  onBack: () => void;
  onStoryCreated: (story: Story) => void;
  onOpenHistory: () => void;
}) {
  const [selected, setSelected] = useState(0);
  const [candidates, setCandidates] = useState<Candidate[] | null>(initial?.candidates ?? null);
  const [loading, setLoading] = useState(!initial);
  const [creating, setCreating] = useState(false);
  const genFired = useRef(false);
  const draftIdRef = useRef<number | null>(null);

  // 无初始结果时进入本步骤自动生成（正常流程由拆解页弹窗拍板后传入）
  useEffect(() => {
    if (initial || genFired.current) return;
    genFired.current = true;
    let cancelled = false;
    void (async () => {
      try {
        const { task_id } = await submitMarketCandidates({
          book_title: book.title,
          book_author: book.author,
          dissection,
        });
        localStorage.setItem(
          'lazilynovel.marketDraft',
          JSON.stringify({
            status: 'running',
            task_id,
            kind: 'candidates',
            title: book.title,
            book,
            dissection,
          }),
        );
        const data = await waitMarketTask(task_id);
        const res = (data.candidates ?? {}) as CandidatesResponse;
        // 候选已生成（花了钱）→ 立即落草稿：关闭/刷新后可从任务中心恢复，不重复生成
        localStorage.setItem(
          'lazilynovel.marketDraft',
          JSON.stringify({
            status: 'candidates',
            title: book.title,
            book,
            dissection,
            candidates: res.candidates,
          }),
        );
        if (!cancelled) setCandidates(res.candidates);
        // 候选云端存档（历史建书）：关掉页面/刷新后可从「扫榜记录」恢复
        try {
          const saved = await saveStoryDraft({
            kind: 'market_candidates',
            title: book.title,
            payload: { book, dissection, candidates: res.candidates },
          });
          draftIdRef.current = saved.id;
        } catch {
          /* 存档失败不阻塞流程 */
        }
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
      toast.success('新书已创建', { description: `《${cand.title}》已创建，进入写作页` });
      // 历史快照标记已建书
      try {
        if (draftIdRef.current) {
          await markStoryDraft(draftIdRef.current, { status: 'created', story_id: story.id });
        }
      } catch {
        /* 标记失败不影响 */
      }
      // 建书成功：市场草稿使命完成
      localStorage.removeItem('lazilynovel.marketDraft');
      onStoryCreated(story);
    } catch (err) {
      toast.error('创建失败', { description: err instanceof Error ? err.message : '未知错误' });
      setCreating(false);
    }
  }, [candidates, selected, onStoryCreated]);

  return (
    <>
      {/* 刊头（清样台） */}
      <div className="mk2-mast">
        <div className="min-w-0">
          <div className="mk2-mast-kicker">清样台 · 付印前最后一眼</div>
          <h1 className="mk2-mast-title">新书设定候选</h1>
        </div>
        <div className="mk2-mast-r">
          <button onClick={onOpenHistory} className="hv2-ghost mk2-sm">
            <History size={12} /> 扫榜记录
          </button>
          <button onClick={onBack} className="hv2-ghost mk2-sm">
            <ArrowLeft size={13} /> 返回拆解
          </button>
        </div>
      </div>
      <div className="mk2-rule" />
      <div className="mk2-filters">
        <span style={{ fontSize: 12, color: 'var(--c-text-soft)' }}>
          对标《{book.title}》· 爽感骨架保留，世界观 / 身份 / 金手指全部换掉
        </span>
        <StepMarks now={2} />
      </div>

      <div className="mk2-body">
        {loading && <SkeletonCandidates />}

        {!loading && candidates && candidates.length === 0 && (
          <div className="mk2-empty">生成失败，请返回拆解页重试</div>
        )}

        {!loading && candidates && candidates.length > 0 && (
          <>
            <div className={`mk2-cands ${candidates.length === 2 ? 'two' : ''}`}>
              {candidates.map((cand, i) => (
                <button
                  key={cand.title}
                  onClick={() => setSelected(i)}
                  className={`mk2-cand ${selected === i ? 'on' : ''}`}
                  style={{ animationDelay: `${i * 80}ms` }}
                >
                  <span className="mk2-badge">
                    清样 {['A', 'B', 'C'][i] ?? i + 1} · {cand.genre}
                  </span>
                  {selected === i && (
                    <span className="mk2-check">
                      <CheckCircle2 size={13} />
                    </span>
                  )}
                  <div className="tt">{cand.title}</div>
                  <div className="hook">{cand.hook}</div>
                  <div className="mk2-kvs">
                    <div className="mk2-kv"><span className="k">主角反差</span><span>{cand.hero}</span></div>
                    <div className="mk2-kv"><span className="k">金手指</span><span>{cand.golden_finger}</span></div>
                    <div className="mk2-kv"><span className="k">关键人物</span><span>{cand.supporting}</span></div>
                  </div>
                  <div className="mk2-chs">
                    {cand.chapters.map((ch, j) => (
                      <div key={j} className="mk2-ch">
                        <span className="n">第{j + 1}章</span>
                        <span>{ch}</span>
                      </div>
                    ))}
                  </div>
                </button>
              ))}
            </div>

            <div className="mk2-foot-create">
              {candidates[selected] && (
                <div className="mk2-confirm">
                  <div className="mk2-confirm-head">
                    <span className="mk2-confirm-t">清样确认单 · {candidates[selected].title}</span>
                    <span className="mk2-confirm-sub">看一眼完整设定，确认后建书进写作页</span>
                  </div>
                  <div className="mk2-confirm-grid">
                    <div className="mk2-confirm-item">
                      <span className="k">一句话钩子</span>
                      <p>{candidates[selected].hook}</p>
                    </div>
                    <div className="mk2-confirm-item">
                      <span className="k">主角反差</span>
                      <p>{candidates[selected].hero}</p>
                    </div>
                    <div className="mk2-confirm-item">
                      <span className="k">金手指·机制 / 限制 / 代价</span>
                      <p>{candidates[selected].golden_finger}</p>
                    </div>
                    <div className="mk2-confirm-item">
                      <span className="k">关键人物</span>
                      <p>{candidates[selected].supporting}</p>
                    </div>
                  </div>
                  <div className="mk2-confirm-chs">
                    <span className="k">前 3 章钩子</span>
                    {candidates[selected].chapters.map((ch, j) => (
                      <p key={j}><b>第{j + 1}章</b> {ch}</p>
                    ))}
                  </div>
                </div>
              )}
              <button
                onClick={() => void handleCreate()}
                disabled={creating}
                className="hv2-cta mk2-sm"
              >
                {creating ? <Spinner /> : <Sparkles size={14} />}
                {creating ? '正在付印建书…' : `确认清样 ${['A', 'B', 'C'][selected] ?? ''} · 建书并开始写作`}
              </button>
              <span className="hint">
                建书后直接进入写作页；圣经 / 蓝图 / 创作材料已由后台自动补全，前 3 章大纲已写入。
              </span>
            </div>
          </>
        )}
      </div>
    </>
  );
}
