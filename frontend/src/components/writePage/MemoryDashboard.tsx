/**
 * 本章记忆：人物身份、有效伏笔、时空环境三张卡，维护入口置于底部。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowRight,
  Database,
  Globe2,
  Loader2,
  Pencil,
  RotateCcw,
  Wrench,
  AlertTriangle,
} from 'lucide-react';
import { toast } from 'sonner';
import CharacterSnapshotPopover from './CharacterSnapshotPopover';
import ChapterAffectTags from './ChapterAffectTags';
import ChapterSceneSettings from './ChapterSceneSettings';
import MemoryCorrectionEditor from './MemoryCorrectionEditor';
import MemoryUpgradePanel from './MemoryUpgradePanel';
import RecallPanel from './RecallPanel';
import type { RecallResult } from './useWritingRecall';
import {
  buildChapterGraph,
  deleteMemoryCorrection,
  getTaskStatus,
  listMemoryFacts,
  type MemoryFact,
  getMemoryChain,
  backfillMemoryChain,
  type MemoryFactCorrection,
} from '../../lib/api/graph';
import {
  getGraphStatus,
  getWritingContext,
  listForeshadowing,
  type GraphStatus,
  type WritingContext,
  type ForeshadowingItem,
} from '../../lib/api/stories';

interface Props {
  storyId: number;
  chapterId: number | null;
  chapterNumber?: number | null;
  onOpenAnalysis?: (key: string) => void;
  onGoSettings?: () => void;
  onOpenWorld?: (tab?: string) => void;
  recall?: RecallResult | null;
  recallLoading?: boolean;
  onRecallCharacter?: (name: string) => void;
  /** 写完章后递增：轮询图谱状态直到新章同步完成，自动刷新记忆 */
  refreshKey?: number;
}

function formatAge(age: number | null | undefined): string {
  if (age === null || age === undefined) return '章次未记录';
  if (age <= 0) return '本章';
  if (age === 1) return '1 章前';
  return `${age} 章前`;
}

export default function MemoryDashboard({ storyId, chapterId, chapterNumber, onOpenAnalysis, onGoSettings, onOpenWorld, recall, recallLoading, onRecallCharacter, refreshKey }: Props) {
  const [graphStatus, setGraphStatus] = useState<GraphStatus | null>(null);
  const [writingContext, setWritingContext] = useState<WritingContext | null>(null);
  const [foreshadowing, setForeshadowing] = useState<ForeshadowingItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  // 点击角色 → 弹出角色现状快照（全屏大弹窗）
  const [snapName, setSnapName] = useState<string | null>(null);
  const [correctingCharacter, setCorrectingCharacter] = useState<{ name: string; text: string } | null>(null);
  useEffect(() => { setCorrectingCharacter(null); setSnapName(null); }, [storyId, chapterId]);
  // 本章增量同步：idle=空闲 / syncing=构建中
  const [syncState, setSyncState] = useState<'idle' | 'syncing'>('idle');
  const [syncProgress, setSyncProgress] = useState(0);
  // 记忆链缺口（2026-09-22）：写了几章 vs 抽取到几章。此前这个缺口用户完全
  // 看不见 —— 实测某书写了 23 章、记忆只到第 5 章，后面每章锚点都是过期状态。
  const [chain, setChain] = useState<Awaited<ReturnType<typeof getMemoryChain>> | null>(null);
  const [chainBusy, setChainBusy] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const loadTokenRef = useRef(0);
  const observedStatusRef = useRef<GraphStatus | null>(null);

  const loadChain = useCallback(async () => {
    if (!storyId) return;
    try {
      setChain(await getMemoryChain(storyId));
    } catch {
      setChain(null);
    }
  }, [storyId]);

  useEffect(() => {
    void loadChain();
    const t = setInterval(() => void loadChain(), 15000);
    return () => clearInterval(t);
  }, [loadChain, refreshKey]);

  const handleBackfill = useCallback(async () => {
    if (!storyId || chainBusy) return;
    setChainBusy(true);
    try {
      const r = await backfillMemoryChain(storyId);
      toast(r.started ? `已开始补抽（缺 ${r.missing} 章），几分钟内追平` : (r.message || '无需补抽'));
      void loadChain();
    } catch {
      toast('补抽启动失败，请稍后重试');
    } finally {
      setChainBusy(false);
    }
  }, [storyId, chainBusy, loadChain]);

  const load = useCallback(async () => {
    // token 守卫：切章/手动刷新后旧请求回来直接丢弃，避免污染新数据
    const token = ++loadTokenRef.current;
    setLoading(true);
    setLoadError(false);
    try {
      const [status, fsResult, contextResult] = await Promise.allSettled([
        getGraphStatus(storyId),
        listForeshadowing(storyId),
        chapterId ? getWritingContext(chapterId) : Promise.resolve(null),
      ]);
      if (token !== loadTokenRef.current) return;
      setLoadError([status, fsResult, contextResult].some((result) => result.status === 'rejected'));
      setGraphStatus(status.status === 'fulfilled' ? status.value : null);
      observedStatusRef.current = status.status === 'fulfilled' ? status.value : null;
      setWritingContext(contextResult.status === 'fulfilled' ? contextResult.value : null);
      const fsItems = (fsResult.status === 'fulfilled' ? fsResult.value.foreshadowing || [] : []).map((f) => ({
        uuid: f.uuid || f.name,
        name: f.name,
        summary: f.summary || '',
        // M14：直接用后端 latest_status，不要回退到 labels[0]（那是实体类型标签如 'Foreshadowing'，
        // 会让 pendingFs 过滤为空、待回收伏笔和回收率显示错误）。与 ForeshadowingPanel 一致。
        latest_status: f.latest_status || 'pending',
        age_chapters: f.age_chapters ?? null,
      })) as ForeshadowingItem[];
      setForeshadowing(fsItems);
    } finally {
      if (token === loadTokenRef.current) setLoading(false);
    }
  }, [storyId, chapterId]);

  useEffect(() => {
    setWritingContext(null);
    setForeshadowing([]);
    setGraphStatus(null);
    observedStatusRef.current = null;
    setSnapName(null);
    void load();
    return () => { loadTokenRef.current += 1; };
  }, [load]);

  // Re-extraction may change tags without changing counts. Observe the actual
  // fact revision while mounted, including tasks started from another panel.
  useEffect(() => {
    let disposed = false;
    let busy = false;
    const check = async () => {
      if (busy || disposed) return;
      busy = true;
      try {
        const status = await getGraphStatus(storyId).catch(() => null);
        if (!status || disposed) return;
        const base = observedStatusRef.current;
        if (base === null) {
          observedStatusRef.current = status;
          return;
        }
        if (status.memory_revision !== base.memory_revision
          || status.total_entities !== base.total_entities
          || JSON.stringify(status.synced_chapter_numbers) !== JSON.stringify(base.synced_chapter_numbers)) {
          observedStatusRef.current = status;
          await load();
        }
      } catch {
        // 忽略单次失败
      } finally {
        busy = false;
      }
    };
    if (refreshKey) void check();
    const timer = setInterval(() => void check(), 15000);
    return () => {
      disposed = true;
      clearInterval(timer);
    };
  }, [refreshKey, storyId, load]);

  // 卸载时清轮询
  useEffect(() => {
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  const stopPoll = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  /** 同步本章：增量构建当前章节图谱，轮询到完成后全量刷新记忆数据。 */
  const handleSyncChapter = useCallback(async () => {
    if (!chapterId || syncState === 'syncing') return;
    setSyncState('syncing');
    setSyncProgress(0);
    try {
      const started = await buildChapterGraph(storyId, chapterId);
      const taskId = started.task_id;
      if (!taskId) throw new Error('同步任务启动失败');
      stopPoll();
      pollRef.current = setInterval(async () => {
        try {
          const task = await getTaskStatus(taskId);
          setSyncProgress(task.progress ?? 0);
          if (task.status === 'completed') {
            stopPoll();
            setSyncState('idle');
            setSyncProgress(0);
            toast.success('本章已同步，记忆已更新');
            void load();
          } else if (task.status === 'failed') {
            stopPoll();
            setSyncState('idle');
            setSyncProgress(0);
            toast.error('同步失败', { description: task.error || '未知错误' });
          }
        } catch {
          stopPoll();
          setSyncState('idle');
          setSyncProgress(0);
          toast.error('同步状态查询失败');
        }
      }, 2500);
    } catch (err) {
      setSyncState('idle');
      setSyncProgress(0);
      toast.error('同步失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    }
  }, [storyId, chapterId, syncState, stopPoll, load]);

  const memoryReady = Boolean(graphStatus?.built && (graphStatus?.total_entities ?? 0) > 0);
  // 当前章是否已同步（图谱已构建过本章）
  const currentSynced = writingContext?.current_characters_known === true && chapterNumber != null && Boolean(
    graphStatus?.synced_chapter_numbers?.includes(chapterNumber),
  );

  // 回收率小字（状态条内展示：已回收/总数）
  const totalFs = foreshadowing.length;

  // 待回收伏笔：实时年龄来自开写状态卡（后端按当前章号实时计算 age_chapters，零 LLM 成本）
  const pendingFs = writingContext?.pending_foreshadowing ?? [];

  const setting = writingContext?.chapter_setting;
  const hasMemoryDetails = pendingFs.length > 0
    || (writingContext?.current_characters.length ?? 0) > 0
    || Boolean(setting?.time || setting?.location || setting?.environment);

  return (
    <div className="wp2-memory h-full overflow-y-auto px-4 py-5">
      {/* ── 边写边召回：光标上下文 → 相关记忆 ── */}
      <RecallPanel
        recall={recall ?? null}
        loading={recallLoading ?? false}
        onOpenCharacter={(name) => onRecallCharacter?.(name)}
        onOpenForeshadowing={() => onOpenAnalysis?.('foreshadowing')}
      />

      {/* 只有真的缺章才报警：追平后（missing=0）即使后台补抽任务还在收尾，
          也不该继续显示告警 —— 点测发现文案会自相矛盾（「写到第28章，只抽取到第28章」） */}
      {chain && chain.missing_count > 0 && (
        <div className="my-3 rounded-lg border border-amber-300/70 bg-amber-50/60 px-3 py-2.5 text-[11px] text-amber-900">
          <div className="flex items-center gap-2 font-semibold">
            <AlertTriangle size={12} />
            记忆链缺 {chain.missing_count} 章
          </div>
          <p className="mt-1 leading-4 text-amber-800/90">
            正文已写到第 {chain.latest_written} 章，记忆只抽取到第 {chain.latest_extracted} 章。
            缺口期间可能缺少最新的人物状态与剧情线索。
          </p>
          {chain.active_task?.status === 'running' && (
            <p className="mt-1 leading-4 text-amber-800/80">
              后台补抽中：第 {chain.active_task.current_chapter || '—'} 章
              {chain.active_task.stage ? ` · ${chain.active_task.stage}` : ''}（可离开本页，任务会继续）
            </p>
          )}
          <button
            type="button"
            onClick={() => void handleBackfill()}
            disabled={chainBusy || chain.active_task?.status === 'running'}
            className="mt-2 rounded-md border border-amber-400 bg-white/70 px-2 py-1 font-semibold text-amber-800 transition hover:bg-white disabled:opacity-60"
          >
            {chain.active_task?.status === 'running'
              ? `正在补抽${chain.active_task.current_chapter ? ` · 第 ${chain.active_task.current_chapter} 章` : '…'}`
              : chainBusy ? '启动中…' : `补抽缺失的 ${chain.missing_count} 章`}
          </button>
        </div>
      )}

      <div className="wp2-memory-heading">
        <h2>{chapterNumber != null ? `第 ${chapterNumber} 章 · 作品记忆` : '作品记忆'}</h2>
        <span>{loading ? '读取中…' : writingContext?.memory_status === 'legacy' ? '旧版提取'
          : writingContext?.memory_status === 'review_pending' ? '复核待完成'
          : writingContext?.memory_status === 'light' ? '轻量记忆'
          : writingContext?.memory_status === 'source_changed' ? '正文已变化'
          : currentSynced ? '已同步' : '待同步'}</span>
      </div>
      {writingContext?.memory_status && <MemoryUpgradePanel key={`upgrade-${storyId}-${chapterId}`}
        storyId={storyId} chapterId={chapterId} chapterNumber={chapterNumber}
        sourceDigest={writingContext.source_digest} status={writingContext.memory_status} onChanged={() => void load()} />}

      {/* 本章未同步只作状态提示：同步消耗 AI 额度，保持手动触发，不抢视觉 */}
      {memoryReady && !currentSynced && chapterId && (
        <p className="mt-2 flex items-center gap-1.5 text-[11px] leading-4 text-[var(--c-text-mute)]">
          {syncState === 'syncing'
            ? <><Loader2 size={10} className="animate-spin" /> 本章记忆同步中 {syncProgress}%</>
            : <>本章记忆尚未同步
                <button onClick={handleSyncChapter} className="font-semibold text-[var(--c-brand)] hover:underline">
                  同步
                </button>
              </>}
        </p>
      )}

      {loading && <p role="status" className="wp2-memory-empty"><Loader2 size={14} className="inline animate-spin" /> 正在加载本章记忆…</p>}
      {loadError && !loading && <p role="alert" className="wp2-memory-empty">部分记忆加载失败。<button type="button" onClick={() => void load()} className="text-[var(--c-brand)] underline">重试</button></p>}

      {!loading && writingContext && (
        <section className="wp2-memory-card">
          <div className="wp2-memory-card-head">
            <h3>本章出场人物</h3>
            <span>{writingContext.current_characters_known === false ? '待同步' : `${writingContext.current_characters.length} 条人物记录${writingContext.presence_review_needed ? ' · 名单待核对' : ''}`}</span>
          </div>
          {writingContext.current_characters.length === 0 ? <p className="wp2-memory-empty">{writingContext.current_characters_known === false ? '本章人物出场记录尚未同步。' : '本章暂无已抽取的人物记忆。'}</p> : (
            <div>
              {writingContext.current_characters.map((c, i) => (
                <div key={`${c.name}-${i}`}>
                  <button type="button" onClick={() => c.is_local_unresolved ? undefined : setSnapName(c.name)} className="wp2-memory-character" title={c.is_local_unresolved ? '本章未实名参与者' : `查看「${c.name}」现状`} disabled={c.is_local_unresolved}>
                    <span className="wp2-memory-tag character">{c.role_tag || '角色'}</span>
                    <span className="wp2-memory-copy"><strong>{c.display_name || c.name}</strong><span> · {c.display_summary || c.summary || '暂无人物摘要，点击查看已记录的事实。'}</span></span>
                  </button>
                  {c.is_local_unresolved && <details className="wp2-affect-proof">
                    <summary>查看本章原句</summary>
                    {!!c.local_aliases?.length && <small>本章称呼补充：{c.local_aliases.join('、')}</small>}
                    <p>{c.local_evidence}</p>
                    <small>身份尚未确认；同称呼不代表其他章节的同一个人。</small>
                  </details>}
                  <ChapterAffectTags key={`${chapterId}-${c.name}`} character={c} />
                  <button type="button" className="wp2-memory-correct-link" aria-label={`纠正${c.display_name || c.name}的本章记忆`}
                    onClick={() => setCorrectingCharacter({ name: c.name, text: c.display_summary || '' })}>纠正本章记忆</button>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {!loading && writingContext && (
        <section className="wp2-memory-card">
          <div className="wp2-memory-card-head">
            <h3>当前有效伏笔</h3>
            <span>{currentSynced ? `${pendingFs.length} 条活跃` : pendingFs.length > 0 ? `${pendingFs.length} 条记录 · 待更新` : '待同步'}</span>
          </div>
          <div>
            {pendingFs.length === 0 && <p className="wp2-memory-empty">{currentSynced ? '当前提取未识别到待回收伏笔。' : '本章伏笔记录尚未同步。'}</p>}
            {pendingFs.slice(0, 3).map((f, i) => {
              const age = f.age_chapters ?? 0;
              const ageClass = age >= 20
                ? 'bg-[color-mix(in_srgb,var(--c-danger)_8%,var(--c-surface))] text-[var(--c-danger)]'
                : age >= 10
                  ? 'bg-[color-mix(in_srgb,var(--c-warning)_8%,var(--c-surface))] text-[color-mix(in_srgb,var(--c-warning)_70%,var(--c-text))]'
                  : 'bg-[var(--c-brand-faint)] text-[var(--c-brand)]';
              return (
                <div key={f.uuid} className="wp2-memory-row">
                  <span className="wp2-memory-tag clue">伏笔 #{i + 1}</span>
                  <span className="wp2-memory-copy"><strong>{f.name}</strong>{f.summary && <span> · {f.summary}</span>}<span className={`wp2-memory-age ${ageClass}`}>{formatAge(f.age_chapters)}</span></span>
                </div>
              );
            })}
          </div>
          {pendingFs.length > 0 && <TextAction onClick={() => onOpenAnalysis?.('foreshadowing')}>查看全部伏笔</TextAction>}
        </section>
      )}

      {!loading && writingContext && (
        <section className="wp2-memory-card">
          <div className="wp2-memory-card-head">
            <h3>时空与环境设定</h3>
          </div>
          <ChapterSceneSettings key={`${chapterId}-${refreshKey ?? 0}`} setting={setting} />
        </section>
      )}

      {!loading && !loadError && !memoryReady && !hasMemoryDetails && (
        <div className="py-10 text-center">
          <span className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--c-surface-soft)] text-[var(--c-text-mute)]">
            <Database size={18} />
          </span>
          <p className="text-[11px] leading-5 text-[var(--c-text-mute)]">
            同步作品记忆后，这里会显示<br />本章人物、有效伏笔与时空环境
          </p>
          <button onClick={onGoSettings} className="mt-3 inline-flex h-8 items-center rounded-md bg-[var(--c-brand-faint)] px-3 text-[11px] font-semibold text-[var(--c-brand)] transition hover:bg-[var(--c-brand-soft)]">
            去同步作品记忆
          </button>
        </div>
      )}

      {(memoryReady || totalFs > 0) && (
      <MemoryCorrectionSection key={`${storyId}-${chapterId}`} storyId={storyId} chapterId={chapterId} chapterNumber={chapterNumber}
        sourceDigest={writingContext?.source_digest} onChanged={() => void load()} />
      )}
      {correctingCharacter && <MemoryCorrectionEditor key={`${chapterId}-${correctingCharacter.name}`} storyId={storyId} name={correctingCharacter.name}
        initialText={correctingCharacter.text} chapterId={chapterId} chapterNumber={chapterNumber}
        sourceDigest={writingContext?.source_digest} onClose={() => setCorrectingCharacter(null)} onSaved={() => void load()} />}

      {snapName && (
        <CharacterSnapshotPopover storyId={storyId} name={snapName} chapterNumber={chapterNumber} onClose={() => setSnapName(null)} />
      )}

      {onOpenWorld && (
        <section className="mt-4 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-3">
          <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold text-[var(--c-text-soft)]">
            <Globe2 size={13} className="text-[var(--c-brand)]" />
            <span>前往世界观设定集</span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <button
              type="button"
              onClick={() => onOpenWorld('overview')}
              className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-left text-[11px] font-medium text-[var(--c-text)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
            >
              设定集总概
            </button>
            <button
              type="button"
              onClick={() => onOpenWorld('persons')}
              className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-left text-[11px] font-medium text-[var(--c-text)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
            >
              人物档案
            </button>
            <button
              type="button"
              onClick={() => onOpenWorld('foreshadowing')}
              className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-left text-[11px] font-medium text-[var(--c-text)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
            >
              伏笔与时间线
            </button>
            <button
              type="button"
              onClick={() => onOpenWorld('analysis')}
              className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-left text-[11px] font-medium text-[var(--c-text)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
            >
              全书记忆同步
            </button>
          </div>
        </section>
      )}
    </div>
  );
}

/** 记忆勘误：作者查看并纠正 AI 抽取错的事实，勘误立即影响后续写作注入 */
function MemoryCorrectionSection({ storyId, chapterId, chapterNumber, sourceDigest, onChanged }: {
  storyId: number; chapterId: number | null; chapterNumber?: number | null; sourceDigest?: string; onChanged: () => void;
}) {
  const [facts, setFacts] = useState<{
    characters: MemoryFact[];
    foreshadowing: (MemoryFact & { uuid: string })[];
  } | null>(null);
  const [corrections, setCorrections] = useState<MemoryFactCorrection[]>([]);
  const [collapsed, setCollapsed] = useState(true);
  const [editing, setEditing] = useState<{ kind: 'character' | 'foreshadowing'; key: string; label: string; text: string; correctionId?: number | null } | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await listMemoryFacts(storyId, chapterNumber);
      setFacts({ characters: res.characters, foreshadowing: res.foreshadowing });
      setCorrections(res.corrections || []);
    } catch { /* 静默 */ }
  }, [storyId, chapterNumber]);

  useEffect(() => {
    if (!collapsed) void load();
  }, [collapsed, load]);

  const total = (facts?.characters.length ?? 0) + (facts?.foreshadowing.length ?? 0);

  const handleRestore = async (item: { correctionId?: number | null }) => {
    if (item.correctionId == null) return;
    try {
      await deleteMemoryCorrection(storyId, item.correctionId);
      toast.success('已恢复自动记忆');
      void load();
      onChanged();
    } catch (err: unknown) {
      toast.error('恢复失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    }
  };

  const row = (
    kind: 'character' | 'foreshadowing',
    item: MemoryFact & { uuid?: string; correctionId?: number | null },
  ) => {
    const key = kind === 'character' ? item.name : (item.uuid ?? item.name);
    return (
      <div key={`${kind}-${key}`} className="group flex min-h-11 items-start gap-2 border-t border-[var(--c-border)] py-2 first:border-t-0">
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-1.5">
            <span className="truncate text-[11px] font-semibold text-[var(--c-text)]">{item.name}</span>
            {item.corrected && (
              <span className="shrink-0 rounded-full bg-[var(--c-brand-faint)] px-1.5 py-px text-[11px] font-bold text-[var(--c-brand-hover)]">已勘误</span>
            )}
          </span>
          {item.summary && <span className="mt-0.5 block line-clamp-2 text-[11px] leading-4 text-[var(--c-text-mute)]">{item.summary}</span>}
        </span>
        <span className="flex shrink-0 items-center gap-0.5 opacity-100 transition sm:opacity-0 sm:group-hover:opacity-100">
          {item.corrected && (
            <button
              type="button"
              onClick={() => void handleRestore(item)}
              title="恢复自动抽取的记忆"
              className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--c-text-mute)] transition hover:bg-[var(--c-surface-soft)] hover:text-[var(--c-text-soft)]"
            >
              <RotateCcw size={11} />
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setEditing({ kind, key, label: item.name, text: item.summary, correctionId: item.correctionId });
            }}
            title="纠正这条记忆"
            className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--c-text-mute)] transition hover:bg-[var(--c-surface-soft)] hover:text-[var(--c-text-soft)]"
          >
            <Pencil size={11} />
          </button>
        </span>
      </div>
    );
  };

  return (
    <section className="wp2-memory-card">
      <button
        type="button"
        onClick={() => setCollapsed((v) => !v)}
        className="flex w-full items-center gap-2 text-left"
      >
        <Wrench size={14} className="shrink-0 text-[var(--c-text-mute)]" />
        <h3 className="m-0 text-[11px] font-bold text-[var(--c-text)]">记忆勘误</h3>
        <span className="ml-auto text-[11px] tabular-nums text-[var(--c-text-mute)]">{total} 条</span>
        <ArrowRight size={12} className={`shrink-0 text-[var(--c-text-mute)] transition-transform ${collapsed ? '' : 'rotate-90'}`} />
      </button>
      <p className="mt-1 text-[11px] leading-4 text-[var(--c-text-mute)]">
        AI 抽取的记忆可能出错，纠正后立即影响后续写作
      </p>
      {!collapsed && (
        <div className="mt-2">
          {facts === null ? (
            <div className="flex items-center justify-center py-4 text-[var(--c-text-mute)]">
              <Loader2 size={14} className="animate-spin" />
            </div>
          ) : total === 0 ? (
            <p className="py-3 text-center text-[11px] text-[var(--c-text-mute)]">还没有记忆事实，先同步作品</p>
          ) : (
            <>
              {facts.foreshadowing.map((f) => row('foreshadowing', f))}
              {facts.characters.map((c) => row('character', c))}
              {corrections.filter((correction) => correction.scope === 'chapter' || correction.scope === 'story').map((correction) => (
                <div key={`correction-${correction.id}`} className="border-t border-[var(--c-border)] py-2 text-[11px]">
                  <strong>{correction.key}</strong> · {correction.scope === 'chapter' ? `第 ${correction.chapter_number} 章纠正` : '作者固定设定'}
                  <p className="text-[var(--c-text-mute)]">{correction.operation === 'clear' ? '不采用自动标签' : correction.corrected_text}</p>
                  {correction.status === 'source_changed' && <p className="text-[var(--c-text-mute)]">正文已变化，当前不应用此纠正；请重新确认。</p>}
                  <button type="button" className="mr-3 text-[var(--c-brand)] underline" onClick={() => setEditing({
                    kind: correction.kind as 'character' | 'foreshadowing', key: correction.key, label: correction.key,
                    text: correction.corrected_text, correctionId: correction.id,
                  })}>调整范围或内容</button>
                  <button type="button" className="text-[var(--c-text-mute)] underline" onClick={() => void handleRestore({ correctionId: correction.id })}>撤销纠正</button>
                </div>
              ))}
            </>
          )}
        </div>
      )}

      {editing && <MemoryCorrectionEditor key={`${editing.kind}-${editing.key}-${editing.correctionId ?? 'new'}`}
        storyId={storyId} name={editing.label} kind={editing.kind} entityKey={editing.key} initialText={editing.text}
        initialCorrection={corrections.find((correction) => correction.id === editing.correctionId)}
        chapterId={chapterId} chapterNumber={chapterNumber} sourceDigest={sourceDigest}
        onClose={() => setEditing(null)} onSaved={() => { void load(); onChanged(); }} />}
    </section>
  );
}

function TextAction({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <button onClick={onClick} className="mt-2 inline-flex h-7 items-center gap-1 text-[11px] font-semibold text-[var(--c-brand)] transition hover:text-[var(--c-brand-hover)]">
      {children}
      <ArrowRight size={12} />
    </button>
  );
}
