import AppModal from '../shared/AppModal';
import '../homePage/genWizard/gen-wizard.css';
/**
 * 市场扫榜主流程：扫榜 → 书籍预览弹窗 → 标杆拆解 → 生成选项弹窗 → 新书设定候选 → 一键建书。
 *
 * 单组件内部状态机（rank → benchmark → candidates），不依赖路由。
 * 流程对齐 qimao-novel-scraper skill：扫榜看简介 → 挑标杆 → 拆解 → 候选拍板 → 建书。
 *
 * v2 设计概念「快报编辑部」：榜单是报纸——刊头双细线、前三名是头版头条（podium）、
 * 其余走内页账本（ledger）、右栏是一张编辑手记横线稿纸、标杆推荐是主编按 + 红章。
 */
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { toast } from 'sonner';
import {
  ArrowLeft,
  BookOpen,
  Check,
  CheckCircle2,
  FileText,
  Flame,
  History,
  Pencil,
  RefreshCw,
  ShieldCheck,
  TriangleAlert,
  X,
} from 'lucide-react';
import { type SidebarKey } from '../Sidebar';
import { authStore } from '../../lib/auth/authStore';
import {
  submitMarketDissect,
  submitMarketCandidates,
  getMarketTask,
  fetchMarketRank,
  type BookDetail,
  type Candidate,
  type CandidatesResponse,
  type Dissection,
  type MarketPlatform,
  type RankBook,
  type RankResponse,
} from '../../lib/api/market';
import { getStoryDraft, listStoryDrafts, saveStoryDraft, applyOutline, updateStoryDraft, type StoryDraftItem } from '../../lib/api';
import { LS_KEYS, lsSetJSON } from '../../lib/persist';
import {
  benchmarkVolumeOf,
  initPlanParams,
  recommendStylePack,
  rerollOnCandidateChange,
  type PlanParams,
} from '../../lib/api/planParams';
import { listWritingPacks, type WritingPack } from '../../lib/api/writingPacks';
import PlanParamsBar from './PlanParamsBar';
import PlanGenPanel, { type PlanGenPhase } from './PlanGenPanel';
import {
  getPlanRun,
  hydratePlanRun,
  patchPlanOutline,
  planRunKey,
  resetPlanRun,
  startPlanRun,
  subscribePlanRun,
} from './marketPlanRun';
import type { WizardOutline } from '../homePage/genWizard/types';
import { finalizeBible } from '../../lib/plan/bible';
import { HonestProgress, SkeletonCandidates, Spinner } from './loading';
import BookPreviewModal from './BookPreviewModal';
import CustomDissectModal from './CustomDissectModal';
import '../home/v2/home-v2.css';
import './market-v2.css';


interface Props {
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  /** 一步闭环：拍板页内生成规划后建书成功，App 负责取书并进入写作页 */
  onBuilt: (storyId: number) => void;
}

/** 中止导致的错误：调用方静默忽略（不弹 toast） */
function isAbortError(err: unknown): boolean {
  return (err as Error | null)?.name === 'AbortError';
}

class MarketTaskFailedError extends Error {}

type MarketDraft = {
  status?: string;
  kind?: string;
  task_id?: string;
  title?: string;
  book?: BookDetail;
  dissection?: Dissection;
  candidates?: Candidate[];
  draftId?: number | null;
  selected?: number;
  planParams?: PlanParams;
  planOutline?: WizardOutline;
};

function loadMarketDraft(): MarketDraft | null {
  try {
    return JSON.parse(localStorage.getItem('lazilynovel.marketDraft') || 'null') as MarketDraft | null;
  } catch { return null; }
}

/** 只有服务端确认任务终态失败，才释放原 task_id；网络错误仍允许接回。 */
function releaseFailedMarketTask(taskId: string): MarketDraft | null | undefined {
  const draft = loadMarketDraft();
  if (draft?.status !== 'running' || draft.task_id !== taskId) return undefined;
  if (draft.book && draft.dissection?.items) {
    const next = { status: 'done', title: draft.book.title, book: draft.book, dissection: draft.dissection };
    localStorage.setItem('lazilynovel.marketDraft', JSON.stringify(next));
    return next;
  }
  localStorage.removeItem('lazilynovel.marketDraft');
  return null;
}

function pendingMarketTask(kind: 'dissect' | 'candidates', bookId: string, dissection?: Dissection): string | null {
  const draft = loadMarketDraft();
  if (draft?.status !== 'running' || draft.book?.book_id !== bookId) return null;
  if ((draft.kind ?? 'dissect') !== kind) return null;
  if (dissection && JSON.stringify(draft.dissection) !== JSON.stringify(dissection)) return null;
  return draft.task_id || null;
}

export function marketPlanIssue(outline: WizardOutline | undefined, totalChapters: number): string | null {
  if (!Number.isInteger(totalChapters) || totalChapters < 1) return '目标章数无效，请重新设置规划参数';
  if (!Array.isArray(outline?.outline)) return '模型未返回可用的卷章规划，请重试';
  const required = Math.min(10, totalChapters);
  const chapters: WizardOutline['outline'][number]['chapters'] = [];
  for (const volume of outline.outline) {
    if (!Array.isArray(volume?.chapters) || volume.chapters.length === 0) {
      return '规划中有空卷或章节结构错误，请重新生成';
    }
    const goal = (volume as typeof volume & { goal?: string }).goal;
    if (chapters.length < required && (typeof goal !== 'string' || !goal.trim())) {
      return `前 ${required} 章所在卷缺少卷目标，请重新生成`;
    }
    chapters.push(...volume.chapters);
  }
  if (chapters.length < required) {
    return `首批规划只有 ${chapters.length} 章，至少需要前 ${required} 章；请重新生成`;
  }
  if (chapters.slice(0, required).some((chapter) =>
    typeof chapter?.name !== 'string' || !chapter.name.trim()
    || typeof chapter.summary !== 'string' || !chapter.summary.trim()
  )) {
    return `前 ${required} 章中有章名或阶段摘要缺失，请重新生成`;
  }
  return null;
}

export function buildMarketOutlinePrompt(candidate: Candidate, dissection: Dissection): string {
  const items = dissection.items ?? [];
  return [
    `【已拍板的新书设定】\n一句话钩子：${candidate.hook}\n主角反差：${candidate.hero}\n关键人物：${candidate.supporting}`,
    candidate.chapters?.length
      ? `【已拍板的前 ${candidate.chapters.length} 章钩子——按章序写入大纲，不要替换、调换或延后核心事件】\n${candidate.chapters.map((chapter, i) => `第 ${i + 1} 章：${chapter}`).join('\n')}`
      : '',
    dissection.skeleton || items.length || dissection.avoid
      ? `【市场扫榜拆解参考——只吸收结构方法论，新书设定必须原创】\n${[
        dissection.skeleton ? `爽感骨架：${dissection.skeleton}` : '',
        items.length ? `拆解要点：${items.map((item) => `${item.label}——${item.conclusion}`).join('；')}` : '',
        dissection.avoid ? `要避开的问题：${dissection.avoid}` : '',
      ].filter(Boolean).join('\n')}`
      : '',
  ].filter(Boolean).join('\n\n');
}

/**
 * 轮询后台任务直到完成/失败。
 *
 * 每 2 秒一轮，调用方必须传 signal 并在组件卸载时 abort——否则页面切走后
 * 这个循环会一直请求下去（后台任务本身仍在服务端跑，结果由草稿/云存档兜住）。
 * 中止时抛 AbortError，调用方 catch 里用 isAbortError 忽略。
 */
async function waitMarketTask(
  taskId: string,
  timeoutMs = 300_000,
  signal?: AbortSignal,
): Promise<Record<string, unknown>> {
  const start = Date.now();
  for (;;) {
    if (signal?.aborted) throw new DOMException('轮询已中止', 'AbortError');
    const t = await getMarketTask(taskId, signal);
    if (signal?.aborted) throw new DOMException('轮询已中止', 'AbortError');
    if (t.status === 'completed') return t.result ?? {};
    if (t.status === 'failed') throw new MarketTaskFailedError(t.error || '任务失败');
    if (Date.now() - start > timeoutMs) throw new Error('任务超时，请稍后重试');
    await new Promise((r) => setTimeout(r, 2000));
  }
}

type Step =
  | { name: 'rank' }
  | { name: 'benchmark'; book: BookDetail; dissection?: Dissection }
  | { name: 'candidates'; book: BookDetail; dissection: Dissection; initial?: CandidatesResponse; draftId?: number | null;
      selected?: number; planParams?: PlanParams; planOutline?: WizardOutline };

// ─── 常量 ──────────────────────────────────────────────

const MARKET_PLATFORMS = [
  { id: 'qimao', label: '七猫', mark: '七' },
  { id: 'fanqie', label: '番茄', mark: '番' },
  { id: 'qidian', label: '起点', mark: '起' },
] as const;

/** 题材色带的六色油墨（与封面渐变同族） */
const GENRE_INK = ['#0a7a4d', '#b45309', '#3d537e', '#8a3a44', '#5a4a80', '#20706c'];

function parseHeat(heat: string): number {
  const m = heat.replace(/,/g, '').match(/^([\d.]+)\s*([万亿]?)/);
  if (!m) return 0;
  const factor = m[2] === '亿' ? 100_000_000 : m[2] === '万' ? 10_000 : 1;
  return Number(m[1]) * factor;
}

function parseWords(words: string): number {
  const m = words.match(/^([\d.]+)/);
  return m ? Number(m[1]) : 0;
}

// ─── 小部件 ────────────────────────────────────────────

function Seg<T extends string | number>({
  value,
  onChange,
  options,
  ariaLabel,
}: {
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: string }[];
  ariaLabel?: string;
}) {
  return (
    <div className="mk2-seg" role="group" aria-label={ariaLabel}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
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
function StepMarks({ now }: { now: 0 | 1 | 2 | 3 }) {
  const names = ['扫榜', '拆解', '拍板', '生成规划'];
  return (
    <span className="mk2-steps">
      {names.map((n, i) => (
        <span key={n}>
          {i > 0 && <span style={{ opacity: 0.5 }}> → </span>}
          <i className={`${i === now ? 'now' : ''} ${i === 3 ? 'auto' : ''}`}>{n}</i>
        </span>
      ))}
    </span>
  );
}

// ─── 主组件 ────────────────────────────────────────────

export default function MarketFlow({ onOpenApiKey, onNavigate, onBuilt }: Props) {
  const [step, setStep] = useState<Step>({ name: 'rank' });
  const scrollRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [step.name]);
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

  /** 从「扫榜记录」恢复一条存档（整行可点，右侧按钮是同一个动作的显式入口）。 */
  const restoreHistory = (h: StoryDraftItem, kind: 'dissect' | 'candidates') => {
    if (kind === 'candidates' && h.status === 'created') {
      if (h.story_id) onBuilt(h.story_id);
      else toast.error('这条建书记录缺少作品编号，无法打开');
      return;
    }
    void (async () => {
      try {
        const d = await getStoryDraft(h.id);
        const p = (d.payload ?? {}) as {
          book?: BookDetail;
          dissection?: Dissection;
          candidates?: Candidate[];
          selected?: number;
          planParams?: PlanParams;
          planOutline?: WizardOutline;
        };
        if (kind === 'dissect') {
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
            draftId: h.id,
            // 云端快照里若有已生成的规划（含参数与拍板），一并带回——
            // 规划是花过 token 的产物，恢复时不能让作者重新生成
            selected: p.selected,
            planParams: p.planParams,
            planOutline: p.planOutline,
          });
          setHistoryOpen(false);
        } else {
          toast.info('这份快照不完整，无法恢复');
        }
      } catch {
        toast.error('恢复失败，请重试');
      }
    })();
  };

  // 打开市场页：不强制跳进上次流程(用户觉得奇怪)——改为在排名页顶部显示提示条，点「恢复继续」才进入
  const [resumeDraft, setResumeDraft] = useState<MarketDraft | null>(null);
  const [recoveringResume, setRecoveringResume] = useState(false);
  const resumeCtrl = useRef<AbortController | null>(null);
  useEffect(() => () => resumeCtrl.current?.abort(), []);

  useEffect(() => {
    const draft = loadMarketDraft();
    if (draft?.book?.title) {
      setResumeDraft(draft);
      // 规划流还在后台跑（或刚跑完）：直接回到拍板页。
      // 停在榜单首页 + 一条「恢复继续」，用户会以为生成丢了。
      const run = getPlanRun();
      const draftKey = planRunKey(draft.book.book_id ?? '', String(draft.selected ?? 0));
      if (run.phase !== 'idle' && run.key === draftKey && draft.dissection && draft.candidates) {
        setStep({
          name: 'candidates',
          book: draft.book,
          dissection: draft.dissection,
          initial: { candidates: draft.candidates, reasoning: '' },
          draftId: draft.draftId,
          selected: draft.selected,
          planParams: draft.planParams,
          planOutline: draft.planOutline,
        });
      }
      return;
    }
    // 本地没有快照（换浏览器/清过缓存）：从云端把花过钱的候选与规划找回来。
    // 只认 pending——created 的已经成书，走「历史建书」入口。
    void (async () => {
      try {
        const drafts = await listStoryDrafts('market_candidates');
        const pending = drafts.filter((x) => x.status === 'pending').sort((a, b) => b.id - a.id)[0];
        if (!pending) return;
        const full = await getStoryDraft(pending.id);
        const p = (full.payload ?? {}) as Partial<MarketDraft> & { book?: MarketDraft['book'] };
        if (!p?.book?.title || !p.dissection || !p.candidates) return;
        setResumeDraft({
          status: 'candidates',
          title: p.book.title,
          book: p.book,
          dissection: p.dissection,
          candidates: p.candidates,
          draftId: pending.id,
          selected: p.selected,
          planParams: p.planParams,
          planOutline: p.planOutline,
        });
      } catch { /* 云端恢复失败静默：本地没有就是没有，不阻塞扫榜 */ }
    })();
  }, []);

  const resumeFromDraft = async () => {
    const d = resumeDraft;
    if (!d || recoveringResume) return;
    if (d.status === 'candidates' && d.candidates && d.dissection && d.book) {
      const selected = typeof d.selected === 'number' && d.selected >= 0 && d.selected < d.candidates.length
        ? d.selected : undefined;
      const planParams = typeof d.planParams?.chapterPlan?.chapters === 'number'
        && d.planParams.chapterPlan.chapters > 0 ? d.planParams : undefined;
      const oldPlanIssue = d.planOutline && planParams
        ? marketPlanIssue(d.planOutline, planParams.chapterPlan.chapters) : null;
      const planOutline = selected != null && planParams
        && !oldPlanIssue && d.planOutline
        ? d.planOutline : undefined;
      setStep({
        name: 'candidates',
        book: d.book!,
        dissection: d.dissection!,
        initial: { candidates: d.candidates, reasoning: '' },
        draftId: d.draftId,
        selected,
        planParams,
        planOutline,
      });
      if (oldPlanIssue) toast.warning(`已保留候选，但旧规划不能直接建书：${oldPlanIssue}`);
      toast.info(`已恢复《${d.book!.title}》的新书候选`);
    } else if (d.status === 'running' && d.task_id && d.book) {
      // 已提交的模型任务只查询原 task_id；刷新后绝不重新提交一份收费任务。
      const ctrl = new AbortController();
      resumeCtrl.current = ctrl;
      setRecoveringResume(true);
      try {
        const result = await waitMarketTask(d.task_id, 300_000, ctrl.signal);
        if (d.kind === 'candidates') {
          const candidates = (result.candidates as CandidatesResponse | undefined)?.candidates;
          if (!Array.isArray(candidates) || candidates.length === 0 || !d.dissection) {
            throw new MarketTaskFailedError('候选任务结果不完整，请重新生成');
          }
          const recovered = { status: 'candidates', title: d.book.title, book: d.book, dissection: d.dissection, candidates };
          localStorage.setItem('lazilynovel.marketDraft', JSON.stringify(recovered));
          setResumeDraft(recovered);
          let draftId: number | null = null;
          try {
            const saved = await saveStoryDraft({
              kind: 'market_candidates', title: d.book.title,
              payload: { book: d.book, dissection: d.dissection, candidates },
            });
            draftId = saved.id;
          } catch { /* 本地恢复仍可继续 */ }
          const next = { ...recovered, draftId };
          localStorage.setItem('lazilynovel.marketDraft', JSON.stringify(next));
          setResumeDraft(next);
          setStep((current) => current.name === 'rank' ? {
            name: 'candidates', book: d.book!, dissection: d.dissection!,
            initial: { candidates, reasoning: '' }, draftId,
          } : current);
        } else {
          const dissection = result.dissection as Dissection | undefined;
          if (!Array.isArray(dissection?.items)) throw new MarketTaskFailedError('拆解任务结果不完整，请重新拆解');
          const next = { status: 'done', title: d.book.title, book: d.book, dissection };
          localStorage.setItem('lazilynovel.marketDraft', JSON.stringify(next));
          setResumeDraft(next);
          void saveStoryDraft({ kind: 'market_dissect', title: d.book.title, payload: { book: d.book, dissection } })
            .catch(() => { /* 本地恢复仍可继续 */ });
          setStep((current) => current.name === 'rank' ? {
            name: 'benchmark', book: d.book!, dissection,
          } : current);
        }
      } catch (err) {
        if (err instanceof MarketTaskFailedError) {
          const recovered = releaseFailedMarketTask(d.task_id);
          if (recovered !== undefined) setResumeDraft(recovered);
          setStep({ name: 'benchmark', book: d.book, dissection: recovered?.dissection });
          toast.warning('上次任务已失败，可重新生成', { description: d.dissection ? '拆解结果已保留' : err.message });
        } else if (!isAbortError(err)) {
          toast.error('恢复任务失败', { description: err instanceof Error ? err.message : '请稍后重试' });
        }
      } finally {
        if (resumeCtrl.current === ctrl) resumeCtrl.current = null;
        setRecoveringResume(false);
      }
    } else if (d.book) {
      setStep({ name: 'benchmark', book: d.book, dissection: d.dissection });
      toast.info(`已进入上次拆解《${d.book.title}》`);
    }
  };

  const discardDraft = () => {
    resumeCtrl.current?.abort();
    localStorage.removeItem('lazilynovel.marketDraft');
    setResumeDraft(null);
  };

  const ensureTextApiKey = useCallback((): boolean => {
    const user = authStore.getState().user;
    if (user?.has_active_text_endpoint) return true;
    toast.error('尚未配置模型', { description: '拆解与新书设定需要先在「模型设置」里激活一个模型端点' });
    onOpenApiKey();
    return false;
  }, [onOpenApiKey]);

  return (
    <div className="flex-1 min-w-0 flex flex-col">

      <main className="hv2-shell flex-1 flex flex-col min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm overflow-hidden">
        <div className="hv2-noise" />
        <div className="hv2-orb hv2-orb-a" />
        <div className="hv2-orb hv2-orb-b" />
        <div className="mk2-inner" ref={scrollRef}>
          {step.name === 'rank' && (
            <RankStep
              onBenchmark={(book) => {
                resumeCtrl.current?.abort();
                setStep({ name: 'benchmark', book });
              }}
              onOpenHistory={openHistory}
              resumeDraft={resumeDraft}
              onResume={() => void resumeFromDraft()}
              recoveringResume={recoveringResume}
              onDiscard={discardDraft}
            />
          )}
          {step.name === 'benchmark' && (
            <BenchmarkStep
              book={step.book}
              initialDissection={step.dissection}
              ensureTextApiKey={ensureTextApiKey}
              onBack={() => {
                setResumeDraft(loadMarketDraft());
                setStep({ name: 'rank' });
              }}
              onOpenHistory={openHistory}
              onCandidates={(dissection, initial, draftId) =>
                setStep({ name: 'candidates', book: step.book, dissection, initial, draftId })
              }
            />
          )}
          {step.name === 'candidates' && (
            <CandidatesStep
              book={step.book}
              dissection={step.dissection}
              initial={step.initial}
              initialDraftId={step.draftId ?? null}
              initialSelected={step.selected}
              initialPlanParams={step.planParams}
              initialPlanOutline={step.planOutline}
              onBack={() => setStep({ name: 'benchmark', book: step.book })}
              onBuilt={onBuilt}
              onOpenHistory={openHistory}
              onBackground={() => onNavigate('home')}
            />
          )}
        </div>
      </main>

      {/* 扫榜记录弹窗：拆解与候选快照（花token生成的都会留档，可恢复/继续） */}
      {historyOpen && (
        <AppModal
          title="扫榜记录 · 花过的 token 都在这里"
          onClose={() => setHistoryOpen(false)}
          size="lg"
          className="mk2-history-modal"
        >
          <div className="mk2-modal-tabs" role="tablist" aria-label="扫榜记录类型">
            {(
              [
                ['dissect', '拆解记录'],
                ['candidates', '候选记录'],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                type="button"
                role="tab"
                aria-selected={histKind === k}
                className={`mk2-modal-tab${histKind === k ? ' on' : ''}`}
                onClick={() => setHistKind(k)}
              >
                {label}
              </button>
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
                <div
                  key={h.id}
                  className="mk2-history-row clickable"
                  role="button"
                  tabIndex={0}
                  title="点这一行恢复这份存档"
                  onClick={() => restoreHistory(h, histKind)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      restoreHistory(h, histKind);
                    }
                  }}
                >
                  <span className={`mk2-htag ${h.status === 'created' ? 'done' : ''}`}>
                    {histKind === 'dissect' ? '拆解' : h.status === 'created' ? '已建书' : '待建书'}
                  </span>
                  <span className="mk2-history-title">{h.title}</span>
                  <span className="mk2-history-time">{(h.updated_at ?? '').slice(0, 10)}</span>
                  <button
                    className="hv2-ghost mk2-sm"
                    onClick={(e) => {
                      // 整行已是同一个动作，这里只是可见入口：别再冒泡触发第二次
                      e.stopPropagation();
                      restoreHistory(h, histKind);
                    }}
                  >
                    {histKind === 'dissect' ? '查看拆解' : h.status === 'created' ? '去写作' : '恢复候选'}
                  </button>
                </div>
              ))}
          </div>
        </AppModal>
      )}
    </div>
  );
}

// ═══════════════════════════ 第一步：扫榜 ═══════════════════════════

/** 榜单封面：加载失败时退回首字块，避免 CDN 拒绝后留下空白占位。 */
function CoverThumb({ src, fallback, variant }: { src?: string; fallback: string; variant: 'pod' | 'row' }) {
  const [failed, setFailed] = useState(false);
  if (variant === 'pod') {
    // 旧缓存没有封面字段：保持原样不占位，文字占满卡片
    if (!src) return null;
    return (
      <span className="mk2-pod-cover">
        {failed ? (
          <i aria-hidden="true">{fallback}</i>
        ) : (
          <img src={src} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(true)} />
        )}
      </span>
    );
  }
  return (
    <span className="cv">
      {!src || failed ? (
        <i aria-hidden="true">{fallback}</i>
      ) : (
        <img src={src} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(true)} />
      )}
    </span>
  );
}

function RankStep({
  onBenchmark,
  onOpenHistory,
  resumeDraft,
  onResume,
  recoveringResume,
  onDiscard,
}: {
  onBenchmark: (book: BookDetail) => void;
  onOpenHistory: () => void;
  resumeDraft: MarketDraft | null;
  onResume: () => void;
  recoveringResume: boolean;
  onDiscard: () => void;
}) {
  const [sex, setSex] = useState<'boy' | 'girl'>('boy');
  const [type, setType] = useState<'new' | 'hot'>('new');
  const [time, setTime] = useState<'date' | 'month'>('date');
  const [top, setTop] = useState(20);
  const [platform, setPlatform] = useState<MarketPlatform>('qimao');
  const [category, setCategory] = useState('');
  const [data, setData] = useState<RankResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [scanError, setScanError] = useState<string | null>(null);
  const [preview, setPreview] = useState<RankBook | null>(null);
  const [customDissectOpen, setCustomDissectOpen] = useState(false);
  const scanVersion = useRef(0);
  useEffect(() => () => { scanVersion.current += 1; }, []);
  const timeSupported = platform === 'qimao' || (platform === 'qidian' && type === 'hot');
  const scanTime = timeSupported ? time : 'date';

  const runScan = useCallback(async (force = false) => {
    const version = ++scanVersion.current;
    setLoading(true);
    setData(null);
    setScanError(null);
    try {
      const res = await fetchMarketRank({
        platform, sex, type, time: scanTime, top, category, force,
      });
      if (version !== scanVersion.current) return;
      setData(res);
      // 升级前扫的榜没有封面字段：静默补一次实抓，避免首屏只看到纯色块/首字
      if (!force && res.books.length > 0 && res.books.every((b) => !b.cover)) {
        try {
          const fresh = await fetchMarketRank({
            platform, sex, type, time: scanTime, top, category, force: true,
          });
          if (version === scanVersion.current) setData(fresh);
        } catch {
          // 补抓失败就保持旧数据，不打扰作者
        }
      }
    } catch (err) {
      if (version === scanVersion.current) {
        const message = err instanceof Error ? err.message : '未知错误';
        setScanError(message);
        toast.error('扫榜失败', { description: message });
      }
    } finally {
      if (version === scanVersion.current) setLoading(false);
    }
  }, [platform, sex, type, scanTime, top, category]);

  // 首屏/筛选变化：优先命中日级缓存（秒回，不触发风控）；「重新扫榜」按钮强制实抓
  useEffect(() => {
    void runScan(false);
  }, [runScan]);

  useEffect(() => {
    setCategory('');
  }, [platform, sex]);

  useEffect(() => {
    if (!timeSupported && time !== 'date') setTime('date');
  }, [timeSupported, time]);

  const categoryOptions = useMemo(() => {
    const configured = data?.categories?.filter((item) => item.id && item.name) ?? [];
    if (configured.length > 0) return configured;
    const names = new Set<string>();
    for (const book of data?.books ?? []) {
      if (book.category1?.trim()) names.add(book.category1.trim());
    }
    return [...names].map((name) => ({ id: name, name }));
  }, [data]);

  const selectedCategory = category || data?.active_category || '';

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
      serialCount: books.filter((b) => b.status === '连载').length,
      completedCount: books.filter((b) => b.status === '完结').length,
    };
  }, [data, genreDist]);

  const allBooks = data?.books ?? [];
  const books = allBooks;
  const podium = books.slice(0, 3);
  const ledger = books.slice(3);
  const topBook = books[0];
  const total = allBooks.length || 1;
  const platformLabel = MARKET_PLATFORMS.find((item) => item.id === platform)?.label ?? '七猫';
  const showHeat = allBooks.some((book) => book.heat && book.heat !== '—');
  const showStatus = allBooks.some((book) => book.status && book.status !== '—');
  const metricLabel = allBooks.find((book) => book.metric_label && book.metric_label !== '—')?.metric_label ?? '指标';
  const activeCategoryName = categoryOptions.find((item) => item.id === selectedCategory)?.name ?? '全站';

  const choosePlatform = (item: (typeof MARKET_PLATFORMS)[number]) => {
    setCategory('');
    setPlatform(item.id);
  };

  return (
    <>
      {/* 刊头 */}
      {resumeDraft?.book?.title && (
        <div className="mk2-resume">
          <span>
            上次拆解《{resumeDraft.book.title}》还没拍板 — 已保留
            {resumeDraft.planOutline ? '（规划已生成，恢复后可直接建书）' : ''}
          </span>
          <button onClick={onResume} disabled={recoveringResume} className="hv2-cta mk2-sm">
            {recoveringResume ? '正在接回原任务…' : '恢复继续'}
          </button>
          <button onClick={onDiscard} disabled={recoveringResume} className="hv2-ghost mk2-sm">丢弃</button>
        </div>
      )}
      <div className="mk2-mast">
        <div className="min-w-0">
          <div className="mk2-mast-kicker">多平台实时榜单 · 选题情报</div>
          <h1 className="mk2-mast-title">市场扫榜</h1>
        </div>
        <div className="mk2-mast-r">
          {data && (
            <div className="mk2-issue">
              <b>{platformLabel} · {data.label}</b>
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
            onClick={() => void runScan(true)}
            disabled={loading}
            className="hv2-ghost mk2-sm"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            刷新当前榜
          </button>
          <button
            type="button"
            onClick={() => setCustomDissectOpen(true)}
            className="hv2-ghost mk2-sm"
          >
            <FileText size={13} />
            指定书号 / 贴正文拆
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

      {/* 平台 → 题材 → 榜单参数；下面是原有页面结构 */}
      <div className="mk2-filter-block">
        <div className="mk2-platform-row" role="tablist" aria-label="榜单平台">
          {MARKET_PLATFORMS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={platform === item.id}
              className={`mk2-platform ${platform === item.id ? 'on' : ''}`}
              onClick={() => choosePlatform(item)}
              title={`查看${item.label}榜单`}
            >
              <span className={`mk2-platform-mark ${item.id}`}>{item.mark}</span>
              {item.label}
              <small>已接入</small>
            </button>
          ))}
        </div>
        <div className="mk2-category-row" aria-label="题材分类">
          <span className="mk2-category-label">题材分类</span>
          {data?.supports_all !== false && (
            <button
              type="button"
              className={`mk2-category-chip ${selectedCategory === '' ? 'on' : ''}`}
              aria-pressed={selectedCategory === ''}
              onClick={() => setCategory('')}
            >
              全部
            </button>
          )}
          {categoryOptions.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`mk2-category-chip ${selectedCategory === item.id ? 'on' : ''}`}
              aria-pressed={selectedCategory === item.id}
              onClick={() => setCategory(item.id)}
            >
              {item.name}
            </button>
          ))}
        </div>
        <div className="mk2-filters">
          <Seg ariaLabel="频道" value={sex} onChange={setSex} options={[{ value: 'boy', label: '男频' }, { value: 'girl', label: '女频' }]} />
          <Seg ariaLabel="榜单类型" value={type} onChange={setType} options={[{ value: 'new', label: '新书榜' }, { value: 'hot', label: '热销榜' }]} />
          {timeSupported ? (
            <Seg ariaLabel="榜期" value={time} onChange={setTime} options={[{ value: 'date', label: '日榜' }, { value: 'month', label: '月榜' }]} />
          ) : (
            <span className="mk2-filter-note">此榜型没有日/月切换</span>
          )}
          <Seg
            ariaLabel="榜单数量"
            value={top}
            onChange={setTop}
            options={[10, 20, 30, 50].map((n) => ({ value: n, label: `TOP ${n}` }))}
          />
          <StepMarks now={0} />
        </div>
      </div>

      <div className="mk2-body">
        {loading && <HonestProgress text={`正在获取${platformLabel}榜单并解析（最多约 60 秒）…`} />}

        {!loading && scanError && (
          <div className="mk2-error" role="alert">
            <TriangleAlert size={16} />
            <div>
              <b>这次没扫到榜单</b>
              <p>{scanError}</p>
              <p>{platformLabel}页面结构可能变了；可以重试，或先换榜单/榜单类型。</p>
            </div>
            <button className="hv2-cta mk2-sm" onClick={() => void runScan(true)}>重新扫榜</button>
          </div>
        )}

        {!loading && !scanError && data && (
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
                      <div className="mk2-pod-main">
                        <CoverThumb src={b.cover} fallback={(b.category1 || '书').slice(0, 1)} variant="pod" />
                        <div className="min-w-0">
                          <h3 className="mk2-pod-t" title={b.title}>{b.title}</h3>
                          <div className="mk2-pod-by">
                            {[b.author, b.words, showStatus ? b.status : ''].filter(Boolean).join(' · ')}
                          </div>
                        </div>
                      </div>
                      {showHeat && b.heat !== '—' && (
                        <div className="mk2-pod-heat">
                          <span className="v">{b.heat}</span>
                          <span className="l">{metricLabel}</span>
                        </div>
                      )}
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
                    本期榜首来自「{topBook.category1 || '未分类'}」，位列第 {topBook.rank} 名
                    {showHeat && topBook.heat !== '—' ? `，${metricLabel} ${topBook.heat}` : ''}
                    ；当前样本字数 {topBook.words}。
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
                <div className={`mk2-row head ${showHeat ? '' : 'no-heat'} ${showStatus ? '' : 'no-status'}`}>
                  <span>#</span>
                  <span />
                  <span>书名</span>
                  <span>类别</span>
                  <span>字数</span>
                  {showHeat && <span>{metricLabel}</span>}
                  {showStatus && <span>状态</span>}
                </div>
                {ledger.map((b) => (
                  <button
                    key={b.book_id}
                    className={`mk2-row ${showHeat ? '' : 'no-heat'} ${showStatus ? '' : 'no-status'}`}
                    onClick={() => setPreview(b)}
                  >
                    <span className="rk">{b.rank}</span>
                    <CoverThumb src={b.cover} fallback={(b.category1 || '书').slice(0, 1)} variant="row" />
                    <span className="tt">
                      <b>{b.title}</b>
                      <em>{b.author}</em>
                    </span>
                    <span className="cat">{b.category1}</span>
                    <span className="wd">{b.words}</span>
                    {showHeat && <span className="ht">{b.heat}</span>}
                    {showStatus && (
                      <span className={`st ${b.status === '连载' ? 'on' : ''}`}>{b.status}</span>
                    )}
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

                <div className="mk2-notes-sec">题材版图 · {activeCategoryName} · {allBooks.length} 本</div>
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
                    {showHeat && stats.gap && (
                      <div className="mk2-intel-hero">
                        <span className="v">{stats.gap}×</span>
                        <span className="l">{metricLabel}断层<br />第 1 名 / 第 2 名</span>
                      </div>
                    )}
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
                        <b>{showStatus ? `${stats.serialCount} / ${stats.completedCount}` : `${allBooks.length} 本`}</b>
                        <span>{showStatus ? '连载 / 完结' : '当前样本'}</span>
                      </div>
                    </div>
                  </>
                )}

                <div className="mk2-notes-sec">数据核对</div>
                <ul className="mk2-policy">
                  <li>平台：{platformLabel}</li>
                  <li>榜单：{data.label}</li>
                  <li>范围：{activeCategoryName}</li>
                  <li>抓取日期：{data.date}</li>
                  <li>指标：{showHeat ? metricLabel : '平台未公开'}</li>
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
          platform={platform}
          meta={preview}
          onClose={() => setPreview(null)}
          onBenchmark={(book) => {
            setPreview(null);
            onBenchmark(book);
          }}
        />
      )}

      {/* 榜外自由拆解弹窗：支持书号/URL抓取或贴入本地竞品开篇直接送入解剖台 */}
      {customDissectOpen && (
        <CustomDissectModal
          initialPlatform={platform}
          onClose={() => setCustomDissectOpen(false)}
          onBenchmark={(customBook) => {
            setCustomDissectOpen(false);
            onBenchmark(customBook);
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
  onCandidates: (dissection: Dissection, initial: CandidatesResponse, draftId: number | null) => void;
  onOpenHistory: () => void;
}) {
  const [dissection, setDissection] = useState<Dissection | null>(initialDissection ?? null);
  const [dissecting, setDissecting] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [showGenOptions, setShowGenOptions] = useState(false);
  // 轮询中止：卸载时把还在跑的 waitMarketTask 全部 abort（每 2 秒一轮，卸载后继续轮询是泄漏）
  const pollCtrls = useRef(new Set<AbortController>());
  useEffect(() => {
    const ctrls = pollCtrls.current;
    return () => {
      for (const c of ctrls) c.abort();
      ctrls.clear();
    };
  }, []);

  // 拆解草稿：进行中/完成都本地持久化（刷新/返回/任务中心可恢复）
  const MARKET_DRAFT_KEY = 'lazilynovel.marketDraft';
  const [marketDraft, setMarketDraft] = useState<{
    status: 'running' | 'done';
    title: string;
    book: BookDetail;
    dissection?: Dissection;
    task_id?: string;
  } | null>(null);

  useEffect(() => {
    try {
      const raw = localStorage.getItem(MARKET_DRAFT_KEY);
      if (!raw || dissection) return;
      const d = JSON.parse(raw) as {
        status?: string;
        kind?: string;
        title: string;
        book?: BookDetail;
        dissection?: Dissection;
        task_id?: string;
      };
      if (d.book?.book_id !== book.book_id || d.kind === 'candidates') return;
      if (d.dissection?.items) {
        setMarketDraft({ status: 'done', title: d.title, book: d.book!, dissection: d.dissection });
      } else if (d.task_id) {
        // 保留原 task_id 继续等待；重进页面不再发起第二次模型调用。
        setMarketDraft({ status: 'running', title: d.title, book: d.book!, task_id: d.task_id });
        const ctrl = new AbortController();
        pollCtrls.current.add(ctrl);
        setDissecting(true);
        void (async () => {
          try {
            const result = await waitMarketTask(d.task_id!, 300_000, ctrl.signal);
            const dissection = result.dissection as Dissection | undefined;
            if (!Array.isArray(dissection?.items)) throw new MarketTaskFailedError('任务结果不完整');
            localStorage.setItem(
              MARKET_DRAFT_KEY,
              JSON.stringify({ status: 'done', title: d.title, book: d.book, dissection }),
            );
            setMarketDraft({ status: 'done', title: d.title, book: d.book!, dissection });
            setDissection(dissection);
            toast.success(`《${d.title}》拆解已完成`);
            void saveStoryDraft({ kind: 'market_dissect', title: d.title, payload: { book: d.book, dissection } })
              .catch(() => { /* 本地恢复仍可继续 */ });
          } catch (err) {
            if (err instanceof MarketTaskFailedError) {
              releaseFailedMarketTask(d.task_id!);
              setMarketDraft(null);
              toast.error('上次拆解任务已失败，请重新拆解', { description: err.message });
            } else if (!isAbortError(err)) {
              toast.error('接回拆解任务失败', { description: err instanceof Error ? err.message : '请稍后重试' });
            }
          } finally {
            pollCtrls.current.delete(ctrl);
            if (!ctrl.signal.aborted) setDissecting(false);
          }
        })();
      }
    } catch { /* 忽略损坏草稿 */ }
  }, [book.book_id, dissection]);

  const runDissect = useCallback(async () => {
    const existingTaskId = pendingMarketTask('dissect', book.book_id);
    if (!existingTaskId && !ensureTextApiKey()) return;
    setDissecting(true);
    setDissection(null);
    const ctrl = new AbortController();
    pollCtrls.current.add(ctrl);
    let taskId = existingTaskId;
    try {
      taskId = taskId ?? (await submitMarketDissect(book)).task_id;
      // 后台任务已提交：切走/刷新后任务中心可见，任务继续跑
      if (!existingTaskId) {
        localStorage.setItem(
          MARKET_DRAFT_KEY,
          JSON.stringify({ status: 'running', task_id: taskId, kind: 'dissect', title: book.title, book }),
        );
      }
      const res = await waitMarketTask(taskId, 300_000, ctrl.signal);
      const dissection = res.dissection as Dissection | undefined;
      if (!Array.isArray(dissection?.items)) throw new MarketTaskFailedError('拆解任务结果不完整');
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
      // 卸载中止：静默（任务仍在服务端跑，重进页面会自动取回结果）
      if (err instanceof MarketTaskFailedError && taskId) {
        releaseFailedMarketTask(taskId);
        setMarketDraft(null);
        toast.error('拆解任务已失败，请重新拆解', { description: err.message });
      } else if (!isAbortError(err)) {
        toast.error('拆解失败', { description: err instanceof Error ? err.message : '未知错误' });
      }
    } finally {
      pollCtrls.current.delete(ctrl);
      setDissecting(false);
    }
  }, [book, ensureTextApiKey]);

  const runCandidates = useCallback(
    async (count: number) => {
      if (!dissection) return;
      const existingTaskId = pendingMarketTask('candidates', book.book_id, dissection);
      if (!existingTaskId && !ensureTextApiKey()) return;
      if (existingTaskId) toast.info('正在接回上一轮候选任务，候选数量沿用原请求');
      setGenerating(true);
      const ctrl = new AbortController();
      pollCtrls.current.add(ctrl);
      let taskId = existingTaskId;
      try {
        taskId = taskId ?? (await submitMarketCandidates({
          book_title: book.title,
          book_author: book.author,
          book_intro: book.intro,
          dissection,
          candidate_count: count,
        })).task_id;
        // 后台任务已提交：切走/刷新后任务中心可见，任务继续跑
        if (!existingTaskId) {
          localStorage.setItem(
            MARKET_DRAFT_KEY,
            JSON.stringify({ status: 'running', task_id: taskId, kind: 'candidates', title: book.title, book, dissection, candidate_count: count }),
          );
        }
        const data = await waitMarketTask(taskId, 300_000, ctrl.signal);
        const res = (data.candidates ?? {}) as CandidatesResponse;
        if (!Array.isArray(res.candidates) || res.candidates.length === 0) {
          throw new MarketTaskFailedError('候选任务结果不完整');
        }
        // 候选已生成（花了钱）→ 草稿升级为候选态：关闭后可恢复，不重复生成
        const nextDraft = { status: 'candidates', title: book.title, book, dissection, candidates: res.candidates };
        localStorage.setItem(MARKET_DRAFT_KEY, JSON.stringify(nextDraft));
        // 候选云存档（扫榜记录）：主路径也要留档，退出/刷新后可从「扫榜记录」恢复
        let draftId: number | null = null;
        try {
          const saved = await saveStoryDraft({
            kind: 'market_candidates',
            title: book.title,
            payload: { book, dissection, candidates: res.candidates },
          });
          draftId = saved.id;
          localStorage.setItem(MARKET_DRAFT_KEY, JSON.stringify({ ...nextDraft, draftId }));
        } catch {
          /* 存档失败不阻塞流程 */
        }
        // 候选结果随步骤传下去，避免下一步重复调用 LLM（省 token）
        onCandidates(dissection, res, draftId);
      } catch (err) {
        // 卸载中止：静默（候选任务仍在服务端跑，结果可从「扫榜记录」恢复）
        if (err instanceof MarketTaskFailedError && taskId) {
          releaseFailedMarketTask(taskId);
          toast.error('候选任务已失败，可重新生成', { description: `拆解结果已保留：${err.message}` });
        } else if (!isAbortError(err)) {
          toast.error('生成候选失败', { description: err instanceof Error ? err.message : '未知错误' });
        }
        setGenerating(false);
      } finally {
        pollCtrls.current.delete(ctrl);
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
              ? `上次拆解《${marketDraft.title}》仍在任务中 — 正在接回结果`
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
            ) : null}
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
              开始拆解
            </button>
          )}
          {dissection && (
            <button
              onClick={() => setShowGenOptions(true)}
              disabled={generating}
              className="hv2-cta mk2-sm"
            >
              {generating && <Spinner />}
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
          platform={book.platform ?? 'qimao'}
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
    <AppModal title="生成新书设定候选" description="选好清样数量，再开始生成。" onClose={onClose} size="sm" className="popup-genoptions" footer={
        <div className="hwz-foot mk2-foot-r">
          <button onClick={onClose} className="popup-secondary">取消</button>
          <button onClick={() => onConfirm(count)} className="popup-primary">
            出 {count} 份清样
          </button>
        </div>
    }>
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
    </AppModal>
  );
}

// ═══════════════════════════ 第三步：新书设定候选 ═══════════════════════════

function CandidatesStep({
  book,
  dissection,
  initial,
  initialDraftId,
  initialSelected,
  initialPlanParams,
  initialPlanOutline,
  onBack,
  onBuilt,
  onOpenHistory,
  onBackground,
}: {
  book: BookDetail;
  dissection: Dissection;
  initial?: CandidatesResponse;
  /** 主路径生成候选时的云存档 id（拍板建书后由 App 标记 created） */
  initialDraftId?: number | null;
  initialSelected?: number;
  initialPlanParams?: PlanParams;
  initialPlanOutline?: WizardOutline;
  onBack: () => void;
  /** 一步闭环：拍板页内生成规划后建书成功 */
  onBuilt: (storyId: number) => void;
  onOpenHistory: () => void;
  /** 「转入后台」：切到工作台（生成流在模块级单例里，不会中断） */
  onBackground?: () => void;
}) {
  const [selected, setSelected] = useState(() =>
    initialSelected != null && initialSelected >= 0 && initialSelected < (initial?.candidates?.length ?? 0)
      ? initialSelected : 0,
  );
  const [candidates, setCandidates] = useState<Candidate[] | null>(initial?.candidates ?? null);
  const [loading, setLoading] = useState(!initial);
  const genFired = useRef(false);
  const [draftId, setDraftId] = useState<number | null>(initialDraftId ?? null);

  // ── 方案B：规划参数（推荐制）+ 页内一步生成 ──
  const benchVol = useMemo(() => benchmarkVolumeOf(book), [book]);
  const [planParams, setPlanParams] = useState<PlanParams>(() => {
    const base = initPlanParams(initial?.candidates?.[selected], benchVol);
    // 旧快照（文风字段上线前存的草稿）没有 style/stylePackId：用默认值补齐，
    // 否则下面的文风推荐会往 params 里写 undefined。
    return initialPlanParams ? { ...base, ...initialPlanParams } : base;
  });
  // ── 规划生成状态放在模块级 store（marketPlanRun）里 ──
  // 这个流是花 token 生成的：挂在组件上时，切页面 → 卸载 → abort → 进度和结果全丢。
  // 现在组件只订阅，卸载不中止；重进拍板页能接回正在跑或已完成的规划。
  const runKey = planRunKey(book.book_id, String(selected));
  const planRun = useSyncExternalStore(subscribePlanRun, getPlanRun);
  const activePlanRun = planRun.key === runKey ? planRun : null;
  const planPhase: PlanGenPhase = activePlanRun?.phase ?? 'idle';
  const planOutline = activePlanRun?.outline ?? null;
  const planMats = activePlanRun?.materials ?? null;
  // 旧草稿（localStorage / 云端快照）里的规划灌进 store。
  // 只在**首次挂载**灌一次：换候选时 runKey 会变，但旧规划已经作废，不能再灌回来。
  const hydratedRef = useRef(false);
  useEffect(() => {
    if (hydratedRef.current) return;
    hydratedRef.current = true;
    if (initialPlanOutline) hydratePlanRun(runKey, initialPlanOutline);
  }, []);
  // 文风包（后端 app/data/writing_packs/styles 的权威清单，与一句话建书同源）
  const [stylePacks, setStylePacks] = useState<WritingPack[]>([]);
  useEffect(() => {
    let alive = true;
    void listWritingPacks('novel')
      .then((groups) => { if (alive) setStylePacks(groups.styles ?? []); })
      .catch(() => { /* 拉不到就只显示「不指定」，不影响其余参数 */ });
    return () => { alive = false; };
  }, []);
  const [entering, setEntering] = useState(false);
  /** 建书后自动连续写前 N 章：0=仅建书，默认先写第 1 章试写，可一键选 2-5 章 */
  const [planAutoWriteCount, setPlanAutoWriteCount] = useState(1);
  // 清样确认单就地微调状态
  const [editingCandidate, setEditingCandidate] = useState(false);
  const [candDraft, setCandDraft] = useState<Candidate | null>(null);
  useEffect(() => {
    setEditingCandidate(false);
    setCandDraft(null);
  }, [selected, planPhase]);
  // 候选异步到位后：参数跟随首个候选初始化/重算（手动改过的字段保留）
  useEffect(() => {
    if (!candidates?.length) return;
    if (initialPlanParams) return;
    setPlanParams((prev) => rerollOnCandidateChange(prev, candidates[selected], benchVol));
    // 仅在候选从无到有时触发；selected 变化走卡片 onClick 的重算
  }, [candidates]);

  // 未手动选文风时跟随 平台/题材/读者 推荐。只在「还没生成规划」时回填 ——
  // 否则会顶掉用户已经花钱生成的那版规划（invalidatePlan 会清空 planOutline）。
  useEffect(() => {
    if (!stylePacks.length) return;
    if (planOutline || planPhase !== 'idle') return;
    if ((planParams.manualFields ?? []).includes('style')) return;
    const rec = recommendStylePack(stylePacks, planParams.platform, planParams.genre, planParams.audience);
    const nextStyle = rec?.name ?? '';
    const nextId = rec?.id ?? '';
    if (planParams.style === nextStyle && planParams.stylePackId === nextId) return;
    setPlanParams((prev) => ({ ...prev, style: nextStyle, stylePackId: nextId }));
  }, [stylePacks, planOutline, planPhase, planParams.platform, planParams.genre, planParams.audience, planParams.style, planParams.stylePackId, planParams.manualFields]);

  /** 清样或规划参数改变后，旧规划不再匹配拍板内容，禁止带旧规划建书。 */
  const invalidatePlan = (nextSelected: number, nextParams: PlanParams) => {
    // 换候选/改参数：旧规划作废，正在跑的流也一并中止（结果已经不匹配拍板内容）
    resetPlanRun();
    try {
      localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
        status: 'candidates', title: book.title, book, dissection, candidates,
        draftId, selected: nextSelected, planParams: nextParams,
      }));
    } catch { /* 草稿失败不阻塞 */ }
  };

  // 无初始结果时进入本步骤自动生成（正常流程由拆解页弹窗拍板后传入）
  useEffect(() => {
    if (initial || genFired.current) return;
    genFired.current = true;
    let cancelled = false;
    // 卸载即中止轮询（waitMarketTask 每 2 秒一轮）
    const ctrl = new AbortController();
    void (async () => {
      let taskId: string | null = null;
      try {
        const submitted = await submitMarketCandidates({
          book_title: book.title,
          book_author: book.author,
          book_intro: book.intro,
          dissection,
        });
        taskId = submitted.task_id;
        localStorage.setItem(
          'lazilynovel.marketDraft',
          JSON.stringify({
            status: 'running',
            task_id: taskId,
            kind: 'candidates',
            title: book.title,
            book,
            dissection,
          }),
        );
        const data = await waitMarketTask(taskId, 300_000, ctrl.signal);
        const res = (data.candidates ?? {}) as CandidatesResponse;
        if (!Array.isArray(res.candidates) || res.candidates.length === 0) {
          throw new MarketTaskFailedError('候选任务结果不完整');
        }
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
          setDraftId(saved.id);
          localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
            status: 'candidates', title: book.title, book, dissection,
            candidates: res.candidates, draftId: saved.id,
          }));
        } catch {
          /* 存档失败不阻塞流程 */
        }
      } catch (err) {
        // 卸载中止：静默（任务仍在服务端跑，可从「扫榜记录」恢复）
        if (err instanceof MarketTaskFailedError && taskId) {
          releaseFailedMarketTask(taskId);
          toast.error('候选任务已失败，可返回拆解页重试', { description: err.message });
          if (!cancelled) setCandidates([]);
        } else if (!isAbortError(err)) {
          toast.error('生成候选失败', { description: err instanceof Error ? err.message : '未知错误' });
          if (!cancelled) setCandidates([]);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
      ctrl.abort();
    };
  }, [initial, book, dissection]);

  // ── 方案B 一步闭环：确认清样 → 页内直接生成全书规划（1 次点击、0 个弹窗） ──
  // 真正的流跑在 marketPlanRun（模块级单例）里：切页面/卸载不会中断，回来能接回。
  const handleGeneratePlan = useCallback(async () => {
    const cand = candidates?.[selected];
    if (!cand) return;
    const promptText = buildMarketOutlinePrompt(cand, dissection);

    await startPlanRun({
      key: runKey,
      payload: {
        prompt: promptText,
        genre: planParams.genre,
        audience: planParams.audience,
        length: planParams.type,
        // 文风与一句话建书同一口径：名字进提示词，id 让规划阶段也能拿到完整规则
        style: planParams.style,
        style_pack_id: planParams.stylePackId,
        protagonist: cand.hero,
        opening: cand.chapters?.[0] ?? '',
        title: cand.title,
        viewpoint: planParams.viewpoint,
        // 每章字数 / 总章数：gen-outline 会注入"每章字数约N字"+"大纲卷章数必须与总章数对齐"
        word_count: planParams.chapterPlan.wordsPerChapter,
        total_chapters: planParams.chapterPlan.chapters,
        adjust: '',
        platform: planParams.platform,
        golden_finger: cand.golden_finger,
        reference_work: book.title,
      },
      // 与一句话向导共用同一份 bible 固化实现（lib/plan/bible.ts），避免两条建书路径漂移
      validate: (outline) => marketPlanIssue(outline, planParams.chapterPlan.chapters),
      finalize: (outline) => finalizeBible(outline, {
        wordsPerChapter: planParams.chapterPlan.wordsPerChapter,
        totalChapters: planParams.chapterPlan.chapters,
        platform: planParams.platform,
        goldenFinger: cand.golden_finger,
        referenceWork: book.title,
      }),
      materialsStyle: { style: planParams.style, stylePackId: planParams.stylePackId },
      onDone: (finalized) => {
        // 规划草稿落 localStorage：刷新后拍板页可恢复参数与结果（云端候选快照已有）
        try {
          localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
            status: 'candidates', title: book.title, book, dissection, candidates,
            draftId, selected, planParams, planOutline: finalized,
          }));
        } catch { /* 草稿失败不阻塞 */ }
        // 云端同步：规划是本轮最贵的产物，不能只存浏览器本地
        if (draftId) {
          void updateStoryDraft(draftId, {
            payload: { book, dissection, candidates, selected, planParams, planOutline: finalized },
            title: finalized.title || book.title,
          }).catch(() => { /* 云端失败不阻塞；本地快照仍在 */ });
        }
        toast.success(`《${finalized.title || '全书规划'}》已生成，可进入写作页`);
      },
    });
  }, [candidates, selected, dissection, planParams, book, runKey, draftId]);

  // 生成失败统一从这里弹一次（组件卸载期间失败，回来也能看到）
  const planErrorToastRef = useRef<string | null>(null);
  useEffect(() => {
    const message = activePlanRun?.error;
    if (!message || message === planErrorToastRef.current) return;
    planErrorToastRef.current = message;
    toast.error('全书规划生成失败', { description: message });
  }, [activePlanRun?.error]);

  const handleEnterStory = useCallback(async () => {
    if (!planOutline) return;
    setEntering(true);
    const loadingId = toast.loading('正在创建作品…');
    try {
      const result = await applyOutline({
        title: planOutline.title,
        style_note: planOutline.style_note,
        // 文风包 id：建书时落 story.style_constraint —— 不传的话「选了文风」等于没选
        style_pack_id: planParams.stylePackId,
        // 视角：落 story.perspective，章契约按它查 POV
        perspective: planParams.viewpoint,
        premise: planOutline.premise,
        genre: planParams.genre,
        audience: planParams.audience,
        length: planParams.type,
        outline: planOutline.outline,
        bible: planOutline.bible ?? {},
        dna: planMats?.dna ?? '',
        beats: planMats?.beats ?? '',
        // 拍板候选云快照：随请求交给后端，由后端建书成功后同事务标记 created。
        // 此前是前端拿到 story_id 后再发 PATCH，依赖 draftId 变量存活 ——
        // 中途刷新/切页就会丢掉，快照永远卡 pending。
        draft_id: draftId,
        auto_write_chapters: planAutoWriteCount,
      });
      const { story_id } = result;
      const planningTaskId = result.planning_task_id;
      const planningReady = result.planning_status === 'completed';
      const planningPending = result.planning_status === 'pending' && !!planningTaskId;
      localStorage.removeItem('lazilynovel.marketDraft');
      // 与一句话向导同一冷启动：优先交由后端 TaskManager 后台连写；无 batch_write_task_id 时兜底对话助手
      if (planAutoWriteCount > 0 && result.batch_write_task_id) {
        lsSetJSON(LS_KEYS.pendingBatchWrite, {
          storyId: story_id,
          taskId: result.batch_write_task_id,
          count: planAutoWriteCount,
        });
      } else if (planAutoWriteCount > 0 && (planningReady || planningPending)) {
        // 拍板页已经生成过完整规划（planOutline 里有第 1 章章纲）时，首章写作
        // 不依赖后台的「补全后续卷章纲」——那任务是给第 13 章以后铺路的。
        // 挂着 planningTaskId 会让写作页干等一个和本章无关的长任务。
        const needWaitPlanning = planningPending && !planOutline;
        lsSetJSON(LS_KEYS.pendingChatGen, {
          storyId: story_id,
          message: planAutoWriteCount > 1
            ? `请连续写${planAutoWriteCount}章正文`
            : '请写第1章正文',
          ...(needWaitPlanning ? { planningTaskId } : {}),
        });
      } else if (planAutoWriteCount === 0 && planningPending) {
        lsSetJSON(LS_KEYS.pendingPlanning, { storyId: story_id, planningTaskId });
      }
      toast.dismiss(loadingId);
      if (!planningReady && !planningPending) {
        toast.warning('作品已创建，但后台规划未启动；请在作品内检查规划后再写第 1 章');
      }
      onBuilt(story_id);
    } catch (err) {
      toast.dismiss(loadingId);
      toast.error('建书失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setEntering(false);
    }
  }, [planOutline, planParams, planMats, planAutoWriteCount, draftId, onBuilt]);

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
        {loading && (
          <>
            {/* 清样是单次 LLM 调用，没有真实百分比 —— 只报「在做什么 + 真实已用时长」，
                骨架屏在有计时的情况下就不再被误读成「已经出结果了」。 */}
            <HonestProgress
              compact
              text="正在生成清样候选（书名 · 一句话钩子 · 主角反差 · 金手指 · 前 3 章钩子）…"
            />
            <SkeletonCandidates />
          </>
        )}

        {!loading && candidates && candidates.length === 0 && (
          <div className="mk2-empty">生成失败，请返回拆解页重试</div>
        )}

        {!loading && candidates && candidates.length > 0 && (
          <>
            {planPhase === 'idle' && (
            <div className={`mk2-cands ${candidates.length === 2 ? 'two' : ''}`}>
              {candidates.map((cand, i) => (
                <button
                  key={cand.title}
                  onClick={() => {
                    if (i === selected) return;
                    const nextParams = rerollOnCandidateChange(planParams, candidates[i], benchVol);
                    setSelected(i);
                    // 切候选：手动改过的参数保留，自动参数跟随新候选重算（per-field）
                    setPlanParams(nextParams);
                    invalidatePlan(i, nextParams);
                  }}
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
                  {cand.similarity != null && Number.isFinite(cand.similarity) && (
                    <span
                      style={{
                        display: 'inline-flex',
                        alignSelf: 'flex-start',
                        alignItems: 'center',
                        gap: 4,
                        marginTop: 6,
                        padding: '2px 8px',
                        borderRadius: 999,
                        fontSize: 11,
                        lineHeight: 1.4,
                        border: `1px solid ${cand.similarity >= 0.6 ? '#e0883a' : 'rgba(0,0,0,0.12)'}`,
                        color: cand.similarity >= 0.6 ? '#b45309' : 'var(--c-text-soft, #6b7280)',
                        background: cand.similarity >= 0.6 ? 'rgba(224,136,58,0.12)' : 'rgba(0,0,0,0.03)',
                      }}
                    >
                      {cand.similarity >= 0.6
                        ? `相似度 ${cand.similarity.toFixed(2)} · 与标杆过近，建议检查差异化`
                        : `相似度 ${cand.similarity.toFixed(2)}`}
                    </span>
                  )}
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
            )}

            <div className={`mk2-foot-create${planPhase !== 'idle' ? ' plan-stage' : ''}`}>
              {planPhase !== 'idle' && planPhase !== 'done' && candidates[selected] && (
                <div className="mk-plan-stage-head">
                  <b>《{candidates[selected].title}》</b>
                  <span>
                    {planParams.type} · {planParams.chapterPlan.chapters} 章 × {planParams.chapterPlan.wordsPerChapter} 字
                    {' · '}{planParams.genre}{' · '}{planParams.platform}
                    {planParams.style ? ` · ${planParams.style}` : ''}
                  </span>
                </div>
              )}
              {candidates[selected] && planPhase === 'idle' && (
                <div className="mk2-confirm">
                  <div className="mk2-confirm-head">
                    <span className="mk2-confirm-t">清样确认单 · {candidates[selected].title}</span>
                    <div className="flex items-center gap-2">
                      <span className="mk2-confirm-sub">看一眼完整设定，确认后直接生成全书规划</span>
                      {!editingCandidate && (
                        <button
                          type="button"
                          className="hwz-inline-edit-btn"
                          onClick={() => {
                            setCandDraft({ ...candidates[selected], chapters: [...candidates[selected].chapters] });
                            setEditingCandidate(true);
                          }}
                        >
                          <Pencil size={11} /> 微调清样
                        </button>
                      )}
                    </div>
                  </div>
                  {editingCandidate && candDraft ? (
                    <div className="hwz-inline-editor mt-2 mb-3">
                      <input
                        type="text"
                        value={candDraft.title}
                        onChange={(e) => setCandDraft({ ...candDraft, title: e.target.value })}
                        aria-label="清样书名"
                        placeholder="书名"
                      />
                      <input
                        type="text"
                        value={candDraft.hook}
                        onChange={(e) => setCandDraft({ ...candDraft, hook: e.target.value })}
                        aria-label="一句话钩子"
                        placeholder="一句话钩子"
                      />
                      <input
                        type="text"
                        value={candDraft.hero}
                        onChange={(e) => setCandDraft({ ...candDraft, hero: e.target.value })}
                        aria-label="主角反差"
                        placeholder="主角反差"
                      />
                      <input
                        type="text"
                        value={candDraft.golden_finger}
                        onChange={(e) => setCandDraft({ ...candDraft, golden_finger: e.target.value })}
                        aria-label="金手指设定"
                        placeholder="金手指·机制/限制/代价"
                      />
                      <input
                        type="text"
                        value={candDraft.supporting}
                        onChange={(e) => setCandDraft({ ...candDraft, supporting: e.target.value })}
                        aria-label="关键人物"
                        placeholder="关键人物"
                      />
                      {candDraft.chapters.map((ch, idx) => (
                        <input
                          key={idx}
                          type="text"
                          value={ch}
                          onChange={(e) => {
                            const nextChs = [...candDraft.chapters];
                            nextChs[idx] = e.target.value;
                            setCandDraft({ ...candDraft, chapters: nextChs });
                          }}
                          aria-label={`清样第${idx + 1}章钩子`}
                          placeholder={`第${idx + 1}章钩子`}
                        />
                      ))}
                      <div className="hwz-inline-actions">
                        <button
                          type="button"
                          className="save"
                          onClick={() => {
                            if (!candidates) return;
                            const nextList = candidates.map((item, i) => (i === selected ? candDraft : item));
                            setCandidates(nextList);
                            setEditingCandidate(false);
                            setCandDraft(null);
                            try {
                              localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
                                status: 'candidates',
                                title: book.title,
                                book,
                                dissection,
                                candidates: nextList,
                                draftId,
                                selected,
                                planParams,
                              }));
                            } catch { /* ignore */ }
                            toast.success('清样设定已更新，生成全书规划时将严格按修改后设定执行');
                          }}
                        >
                          <Check size={11} /> 保存清样修改
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setEditingCandidate(false);
                            setCandDraft(null);
                          }}
                        >
                          <X size={11} /> 取消
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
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
                    </>
                  )}
                  {/* 方案B：规划参数条（推荐制，Popover 微调）——改参数不影响已拍板的设定 */}
                  <PlanParamsBar
                    params={planParams}
                    benchmark={benchVol}
                    stylePacks={stylePacks}
                    onChange={(next) => {
                      setPlanParams(next);
                      invalidatePlan(selected, next);
                    }}
                  />
                </div>
              )}
              {planPhase === 'idle' ? (
                <>
                  <button
                    onClick={handleGeneratePlan}
                    className="hv2-cta mk2-sm"
                    disabled={!candidates?.[selected]}
                    title={candidates?.[selected] ? undefined : '还没有清样：先点「生成新书候选」'}
                  >
                    {candidates?.[selected]
                      ? `确认清样 ${['A', 'B', 'C'][selected] ?? ''} · 生成全书规划`
                      : '先出清样候选，再确认'}
                  </button>
                  <span className="hint">
                    点击后按「清样设定 + 规划参数」直接生成概要、圣经、大纲 —— 中间没有其他步骤。
                  </span>
                </>
              ) : (
                <PlanGenPanel
                  phase={planPhase}
                  chars={activePlanRun?.chars ?? 0}
                  outline={planOutline}
                  entering={entering}
                  startedAt={activePlanRun?.startedAt}
                  meta={{
                    length: planParams.type,
                    genre: planParams.genre,
                    audience: planParams.audience,
                    viewpoint: planParams.viewpoint,
                    platform: planParams.platform,
                    wordsPerChapter: planParams.chapterPlan.wordsPerChapter,
                  }}
                  errorMessage={activePlanRun?.error}
                  materials={planMats}
                  autoWriteCount={planAutoWriteCount}
                  onAutoWriteChange={setPlanAutoWriteCount}
                  onUpdateOutline={(next) => {
                    patchPlanOutline(next);
                    try {
                      localStorage.setItem('lazilynovel.marketDraft', JSON.stringify({
                        status: 'candidates',
                        title: book.title,
                        book,
                        dissection,
                        candidates,
                        draftId,
                        selected,
                        planParams,
                        planOutline: next,
                      }));
                    } catch { /* ignore */ }
                  }}
                  onEnter={handleEnterStory}
                  onCancel={() => resetPlanRun()}
                  onRetry={() => void handleGeneratePlan()}
                  onBackground={onBackground}
                  onBackToEdit={() => invalidatePlan(selected, planParams)}
                />
              )}
            </div>
          </>
        )}
      </div>
    </>
  );
}
