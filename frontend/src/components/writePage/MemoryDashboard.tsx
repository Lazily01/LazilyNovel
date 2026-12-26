/** 本章记忆与作品记忆管理。 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowRight,
  Bookmark,
  ChevronRight,
  MapPin,
  NotebookPen,
  Settings2,
  Users,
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
import { MemoryClue, MemoryGroup, MemoryPerson } from './MemorySections';
import './memory-dashboard.css';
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
} from '../../lib/api/stories';

interface Props {
  storyId: number;
  chapterId: number | null;
  chapterNumber?: number | null;
  onLocateQuote?: (text: string) => void;
  onGoChapter?: (number: number) => void;
  onOpenAnalysis?: (key: string) => void;
  onGoSettings?: () => void;
  onOpenWorld?: (tab?: string) => void;
  recall?: RecallResult | null;
  recallLoading?: boolean;
  onRecallCharacter?: (name: string) => void;
  /** 写完章后递增：轮询图谱状态直到新章同步完成，自动刷新记忆 */
  refreshKey?: number;
}

export default function MemoryDashboard({ storyId, chapterId, chapterNumber, onLocateQuote, onGoChapter, onOpenAnalysis, onGoSettings, onOpenWorld, recall, recallLoading, onRecallCharacter, refreshKey }: Props) {
  const [graphStatus, setGraphStatus] = useState<GraphStatus | null>(null);
  const [writingContext, setWritingContext] = useState<WritingContext | null>(null);
  const [hasForeshadowing, setHasForeshadowing] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [correctionsOpen, setCorrectionsOpen] = useState(false);
  const [worldOpen, setWorldOpen] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const manager = useRef<HTMLButtonElement>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  // 点击角色 → 弹出角色现状快照（全屏大弹窗）
  const [snapName, setSnapName] = useState<string | null>(null);
  const [correction, setCorrection] = useState<{
    kind: 'character' | 'foreshadowing'; name: string; key: string; text: string;
  } | null>(null);
  // 本章增量同步：idle=空闲 / syncing=构建中
  const [syncState, setSyncState] = useState<'idle' | 'syncing'>('idle');
  const [syncProgress, setSyncProgress] = useState(0);
  // 记忆链缺口（2026-09-22）：写了几章 vs 抽取到几章。此前这个缺口用户完全
  // 看不见 —— 实测某书写了 23 章、记忆只到第 5 章，后面每章锚点都是过期状态。
  const [chain, setChain] = useState<Awaited<ReturnType<typeof getMemoryChain>> | null>(null);
  const [chainBusy, setChainBusy] = useState(false);
  const syncToken = useRef(0);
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
      setHasForeshadowing(fsResult.status === 'fulfilled' && !!fsResult.value.foreshadowing?.length);
    } finally {
      if (token === loadTokenRef.current) setLoading(false);
    }
  }, [storyId, chapterId]);

  useEffect(() => {
    setWritingContext(null);
    setHasForeshadowing(false);
    setCorrection(null);
    setToolsOpen(false);
    setCorrectionsOpen(false);
    setWorldOpen(false);
    if (panel.current) panel.current.scrollTop = 0;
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

  const stopPoll = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  // 切章后旧的同步请求可能才返回任务号，此时不再建立旧章的轮询。
  useEffect(() => {
    setSyncState('idle');
    return () => {
      syncToken.current += 1;
      stopPoll();
    };
  }, [storyId, chapterId, stopPoll]);

  /** 同步本章：增量构建当前章节图谱，轮询到完成后全量刷新记忆数据。 */
  const handleSyncChapter = useCallback(async () => {
    if (!chapterId || syncState === 'syncing') return;
    const token = ++syncToken.current;
    setSyncState('syncing');
    setSyncProgress(0);
    try {
      const started = await buildChapterGraph(storyId, chapterId);
      if (token !== syncToken.current) return;
      const taskId = started.task_id;
      if (!taskId) throw new Error('同步任务启动失败');
      stopPoll();
      pollRef.current = setInterval(async () => {
        try {
          const task = await getTaskStatus(taskId);
          if (token !== syncToken.current) return;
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
          if (token !== syncToken.current) return;
          stopPoll();
          setSyncState('idle');
          setSyncProgress(0);
          toast.error('同步状态查询失败');
        }
      }, 2500);
    } catch (err) {
      if (token !== syncToken.current) return;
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

  const characters = writingContext?.current_characters ?? [];
  const peopleKnown = writingContext?.current_characters_known !== false;

  // 待回收伏笔：实时年龄来自开写状态卡（后端按当前章号实时计算 age_chapters，零 LLM 成本）
  const pendingFs = writingContext?.pending_foreshadowing ?? [];

  const setting = writingContext?.chapter_setting;
  const hasMemoryDetails = pendingFs.length > 0
    || characters.length > 0 || !!setting?.scenes?.length
    || Boolean(setting?.time || setting?.location || setting?.environment);

  const canCorrect = memoryReady || hasForeshadowing || hasMemoryDetails;
  const status = writingContext?.memory_status;
  const statusLabel = loading ? '读取中…' : status === 'legacy' ? '旧版提取'
    : status === 'review_pending' ? '复核待完成' : status === 'light' ? '轻量记忆'
    : status === 'source_changed' ? '正文已变化' : status === 'unreadable' ? '记忆待核对'
    : currentSynced ? '已同步' : '待同步';
  const canManage = Boolean(status || canCorrect || onOpenWorld);
  const sceneCount = setting?.scenes?.length || (setting?.time || setting?.location || setting?.environment ? 1 : 0);

  return (
    <div className="wp2-memory" ref={panel} aria-label="作品记忆">
      <div className="mem-flex mem-toolbar">
        <span>{chapterNumber != null ? `第 ${chapterNumber} 章` : '作品记忆'}</span>
        <b title={writingContext?.chapter_title}>{writingContext?.chapter_title}</b>
        {canManage ? <button type="button" ref={manager} className="mem-flex mem-push" title="记忆管理"
          aria-label={`记忆管理，${statusLabel}`} aria-expanded={toolsOpen}
          onClick={() => setToolsOpen(!toolsOpen)}>
          <span>{statusLabel}</span><Settings2 size={15} />
        </button> : <span className="mem-push">{statusLabel}</span>}
      </div>
      <div className={toolsOpen ? 'mem-tools' : undefined}>
        {status && <MemoryUpgradePanel key={`upgrade-${storyId}-${chapterId}`} showActions={toolsOpen}
          storyId={storyId} chapterId={chapterId} chapterNumber={chapterNumber}
          sourceDigest={writingContext?.source_digest} status={status} onChanged={() => void load()} />}
        {toolsOpen && canCorrect && <MemoryCorrectionSection
          key={`${storyId}-${chapterId}`} storyId={storyId} chapterId={chapterId} chapterNumber={chapterNumber}
          open={correctionsOpen} onToggle={() => setCorrectionsOpen(!correctionsOpen)}
          sourceDigest={writingContext?.source_digest} onChanged={() => void load()} />}
        {toolsOpen && onOpenWorld && <>
          <button type="button" className="mem-flex mem-tool" aria-expanded={worldOpen}
            onClick={() => setWorldOpen(!worldOpen)}>
            <Globe2 size={14} />世界观设定集<ChevronRight size={14} className="mem-push" />
          </button>
          {worldOpen && <div className="mem-world">
            <button type="button" onClick={() => onOpenWorld('overview')}>全书概览</button>
            <button type="button" onClick={() => onOpenWorld('persons')}>人物档案</button>
            <button type="button" onClick={() => onOpenWorld('foreshadowing')}>剧情与伏笔</button>
            <button type="button" onClick={() => onOpenWorld('analysis')}>全书记忆同步</button>
          </div>}
        </>}
      </div>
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

      {!loading && writingContext && (memoryReady || hasMemoryDetails) && <>
        <MemoryGroup title="出场人物" icon={Users}
          count={!peopleKnown ? '待同步' : characters.length + (writingContext.presence_review_needed ? ' · 名单待核对' : '')}>
          {characters.length === 0 && <p>{peopleKnown ? '本章暂无已抽取的人物记忆。' : '本章人物出场记录尚未同步。'}</p>}
          {characters.map((c, i) => <MemoryPerson key={`${chapterId}-${c.name}-${i}`} character={c}
            onLocate={onLocateQuote} onSnapshot={() => setSnapName(c.name)}
            onCorrect={() => setCorrection({ kind: 'character', name: c.display_name || c.name,
              key: c.name, text: c.display_summary || c.summary || '' })} />)}
        </MemoryGroup>
        <MemoryGroup title="待回收伏笔" icon={Bookmark}
          count={currentSynced ? pendingFs.length : pendingFs.length ? pendingFs.length + ' · 待更新' : '待同步'}>
          {pendingFs.length === 0 && <p>{currentSynced ? '当前提取未识别到待回收伏笔。' : '本章伏笔记录尚未同步。'}</p>}
          {pendingFs.map((item, i) => <MemoryClue key={item.uuid || i} item={item} chapterNumber={chapterNumber}
            onGoChapter={onGoChapter} onCorrect={() => setCorrection({
              kind: 'foreshadowing', key: item.uuid, name: item.name, text: item.summary || '',
            })} />)}
        </MemoryGroup>
        <MemoryGroup title="场景记录" icon={MapPin} count={setting?.source === 'unsynced' ? '待同步' : sceneCount}>
          <ChapterSceneSettings key={`${chapterId}-${refreshKey ?? 0}`} setting={setting} onLocate={onLocateQuote} />
        </MemoryGroup>
      </>}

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

      {canManage && <button type="button" className="mem-flex mem-bottom" onClick={() => {
        setToolsOpen(true);
        setCorrectionsOpen(canCorrect);
        manager.current?.focus({ preventScroll: true });
        if (panel.current) panel.current.scrollTop = 0;
      }}>
        <NotebookPen size={14} />记忆勘误与管理<ChevronRight className="mem-push" size={14} />
      </button>}
      {onOpenAnalysis && (hasForeshadowing || pendingFs.length > 0) && (
        <button type="button" className="mem-flex mem-bottom" onClick={() => onOpenAnalysis('foreshadowing')}>
          <Bookmark size={14} />查看全部伏笔<ArrowRight className="mem-push" size={14} />
        </button>
      )}
      {correction && <MemoryCorrectionEditor key={`${chapterId}-${correction.kind}-${correction.key}`}
        storyId={storyId} name={correction.name} kind={correction.kind} entityKey={correction.key}
        initialText={correction.text} chapterId={chapterId} chapterNumber={chapterNumber}
        sourceDigest={writingContext?.source_digest} onClose={() => setCorrection(null)} onSaved={() => void load()} />}
      {snapName && (
        <CharacterSnapshotPopover storyId={storyId} name={snapName} chapterNumber={chapterNumber} onClose={() => setSnapName(null)} />
      )}
    </div>
  );
}

/** 记忆勘误：作者查看并纠正 AI 抽取错的事实，勘误立即影响后续写作注入 */
function MemoryCorrectionSection({ storyId, chapterId, chapterNumber, sourceDigest, onChanged, open, onToggle }: {
  open: boolean; onToggle: () => void;
  storyId: number; chapterId: number | null; chapterNumber?: number | null; sourceDigest?: string; onChanged: () => void;
}) {
  const [facts, setFacts] = useState<{
    characters: MemoryFact[];
    foreshadowing: (MemoryFact & { uuid: string })[];
  } | null>(null);
  const [corrections, setCorrections] = useState<MemoryFactCorrection[]>([]);
  const [loadFailed, setLoadFailed] = useState(false);
  const [editing, setEditing] = useState<{ kind: 'character' | 'foreshadowing'; key: string; label: string; text: string; correctionId?: number | null } | null>(null);

  const load = useCallback(async () => {
    try {
      setLoadFailed(false);
      const res = await listMemoryFacts(storyId, chapterNumber);
      setFacts({ characters: res.characters, foreshadowing: res.foreshadowing });
      setCorrections(res.corrections || []);
    } catch { setLoadFailed(true); }
  }, [storyId, chapterNumber]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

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
        <span className="flex shrink-0 items-center gap-0.5 opacity-100 transition sm:opacity-0 sm:group-hover:opacity-100 focus-within:opacity-100">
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
    <section>
      <button type="button" aria-expanded={open} onClick={onToggle} className="mem-flex mem-tool">
        <Wrench size={14} />记忆勘误
        {facts && <small>{total} 条</small>}
        <ChevronRight size={14} className="mem-push" />
      </button>
      {open && (
        <div className="mt-2">
          <p className="text-xs">纠正记忆会影响后续写作，不会改动正文。</p>
          {loadFailed ? <p role="alert">读取勘误失败。<button type="button" onClick={() => void load()}>重试</button></p> : facts === null ? (
            <div className="flex items-center justify-center py-4 text-[var(--c-text-mute)]">
              <Loader2 size={14} className="animate-spin" />
            </div>
          ) : total === 0 && corrections.length === 0 ? (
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
