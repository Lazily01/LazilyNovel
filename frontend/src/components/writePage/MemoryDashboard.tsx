/**
 * 记忆仪表盘：扁平信息流，所有关键状态直接展示。
 *
 * 不再是「卡片网格 -> 点进去看子面板」的导航模式。
 * 而是一屏滚动看完：
 * 1. 记忆同步状态
 * 2. 待回收伏笔（直接列出，带年龄色标）
 * 3. 本章在场角色
 * 4. 底部：复杂分析工具入口（大纲/时间线/脑图）
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowRight,
  Loader2,
  Pencil,
  RotateCcw,
  Sparkles,
  UserX,
  Users,
  Wrench,
  Zap,
  AlertTriangle,
} from 'lucide-react';
import { toast } from 'sonner';
import CharacterSnapshotPopover from './CharacterSnapshotPopover';
import RecallPanel from './RecallPanel';
import type { RecallResult } from './useWritingRecall';
import {
  buildChapterGraph,
  deleteMemoryCorrection,
  getTaskStatus,
  listMemoryFacts,
  saveMemoryCorrection,
  type MemoryFact,
  getMemoryChain,
  backfillMemoryChain,
} from '../../lib/api/graph';
import {
  getCharacterPresence,
  getGraphStatus,
  getWritingContext,
  listForeshadowing,
  type GraphStatus,
  type WritingContext,
  type ForeshadowingItem,
  type CharacterPresence,
} from '../../lib/api/stories';

interface Props {
  storyId: number;
  chapterId: number | null;
  chapterNumber?: number | null;
  onOpenAnalysis?: (key: string) => void;
  onGoSettings?: () => void;
  recall?: RecallResult | null;
  recallLoading?: boolean;
  onRecallCharacter?: (name: string) => void;
  /** 写完章后递增：轮询图谱状态直到新章同步完成，自动刷新记忆 */
  refreshKey?: number;
}

function formatAge(age: number | null | undefined): string {
  if (age === null || age === undefined || age <= 0) return '本章';
  if (age === 1) return '1 章前';
  return `${age} 章前`;
}

export default function MemoryDashboard({ storyId, chapterId, chapterNumber, onOpenAnalysis, onGoSettings, recall, recallLoading, onRecallCharacter, refreshKey }: Props) {
  const [graphStatus, setGraphStatus] = useState<GraphStatus | null>(null);
  const [writingContext, setWritingContext] = useState<WritingContext | null>(null);
  const [foreshadowing, setForeshadowing] = useState<ForeshadowingItem[]>([]);
  const [characterPresence, setCharacterPresence] = useState<CharacterPresence[]>([]);
  // 点击角色 → 弹出角色现状快照（全屏大弹窗）
  const [snapName, setSnapName] = useState<string | null>(null);
  // 本章增量同步：idle=空闲 / syncing=构建中
  const [syncState, setSyncState] = useState<'idle' | 'syncing'>('idle');
  const [syncProgress, setSyncProgress] = useState(0);
  // 记忆链缺口（2026-09-22）：写了几章 vs 抽取到几章。此前这个缺口用户完全
  // 看不见 —— 实测某书写了 23 章、记忆只到第 5 章，后面每章锚点都是过期状态。
  const [chain, setChain] = useState<Awaited<ReturnType<typeof getMemoryChain>> | null>(null);
  const [chainBusy, setChainBusy] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const loadTokenRef = useRef(0);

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
    try {
      const [status, fsResult, presenceResult] = await Promise.all([
        getGraphStatus(storyId).catch(() => null),
        listForeshadowing(storyId).catch(() => ({ foreshadowing: [] as ForeshadowingItem[] })),
        getCharacterPresence(storyId).catch(() => ({ characters: [] as CharacterPresence[], current_chapter: null })),
      ]);
      if (token !== loadTokenRef.current) return;
      setGraphStatus(status);
      setCharacterPresence(presenceResult.characters || []);
      const fsItems = (fsResult.foreshadowing || []).map((f) => ({
        uuid: f.uuid || f.name,
        name: f.name,
        summary: f.summary || '',
        // M14：直接用后端 latest_status，不要回退到 labels[0]（那是实体类型标签如 'Foreshadowing'，
        // 会让 pendingFs 过滤为空、待回收伏笔和回收率显示错误）。与 ForeshadowingPanel 一致。
        latest_status: f.latest_status || 'pending',
        age_chapters: f.age_chapters ?? null,
      })) as ForeshadowingItem[];
      setForeshadowing(fsItems);
      if (chapterId) {
        const ctx = await getWritingContext(chapterId).catch(() => null);
        if (token !== loadTokenRef.current) return;
        setWritingContext(ctx);
      }
    } catch { /* 静默 */ }
  }, [storyId, chapterId]);

  useEffect(() => {
    void load();
  }, [load]);

  // 写完章后自动刷新：后端抽取是异步的，轮询图谱状态直到实体数/同步章数增长，
  // 然后重拉记忆数据。有上限（20 次 × 2.5s ≈ 50s），超时静默放弃。
  const baselineRef = useRef<{ entities: number; synced: number } | null>(null);
  useEffect(() => {
    if (!refreshKey) return;
    let polls = 0;
    const timer = setInterval(async () => {
      polls += 1;
      if (polls > 20) {
        clearInterval(timer);
        return;
      }
      try {
        const status = await getGraphStatus(storyId).catch(() => null);
        if (!status) return;
        const syncedCount = status.synced_chapter_numbers?.length ?? 0;
        const entities = status.total_entities ?? 0;
        const base = baselineRef.current;
        if (base === null) {
          baselineRef.current = { entities, synced: syncedCount };
          return;
        }
        if (entities !== base.entities || syncedCount !== base.synced) {
          baselineRef.current = null;
          clearInterval(timer);
          void load();
        }
      } catch {
        // 忽略单次失败
      }
    }, 2500);
    return () => {
      clearInterval(timer);
      baselineRef.current = null;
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
  const currentSynced = chapterNumber != null && Boolean(
    graphStatus?.synced_chapter_numbers?.includes(chapterNumber),
  );
  const syncedChapter = graphStatus?.synced_chapter_numbers?.length
    ? Math.max(...graphStatus.synced_chapter_numbers)
    : 0;

  // 回收率小字（状态条内展示：已回收/总数）
  const paidOffFs = foreshadowing.filter((f) => f.latest_status === 'paid_off');
  const totalFs = foreshadowing.length;

  // 待回收伏笔：实时年龄来自开写状态卡（后端按当前章号实时计算 age_chapters，零 LLM 成本）
  const pendingFs = writingContext?.pending_foreshadowing ?? [];

  // 角色消失预警：以「当前查看章」为基准，按距上次出场章数排序，消失久的排前面。
  // 已在当前章出场的角色不算消失（避免「本章在场」和「消失预警」同时出现同一个人）。
  const currentCh = chapterNumber != null
    ? chapterNumber
    : (graphStatus?.synced_chapter_numbers?.length
        ? Math.max(...graphStatus.synced_chapter_numbers)
        : null);
  const presentNames = new Set((writingContext?.current_characters ?? []).map((c) => c.name));
  const absentCharacters = characterPresence
    .filter((c) => !presentNames.has(c.name))
    .map((c) => ({
      name: c.name,
      last_chapter: c.last_chapter,
      chapters_ago: c.last_chapter != null && currentCh != null ? currentCh - c.last_chapter : null,
    }))
    .filter((c) => c.chapters_ago !== null && c.chapters_ago > 0)
    .sort((a, b) => (b.chapters_ago ?? 0) - (a.chapters_ago ?? 0))
    .slice(0, 6);
  const hasMemoryDetails = pendingFs.length > 0
    || (writingContext?.current_characters.length ?? 0) > 0
    || absentCharacters.length > 0;

  return (
    <div className="h-full overflow-y-auto px-4 py-5">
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
            缺口期间的写作锚点会用到过期的人物状态。
          </p>
          <button
            type="button"
            onClick={() => void handleBackfill()}
            disabled={chainBusy || chain.active_task?.status === 'running'}
            className="mt-2 rounded-md border border-amber-400 bg-white/70 px-2 py-1 font-semibold text-amber-800 transition hover:bg-white disabled:opacity-60"
          >
            {chain.active_task?.status === 'running'
              ? '正在补抽…'
              : chainBusy ? '启动中…' : `补抽缺失的 ${chain.missing_count} 章`}
          </button>
        </div>
      )}

      <div className="flex items-start gap-3 border-b border-[var(--c-border)] pb-5">
        <div className="min-w-0 flex-1">
          <p className="mb-1 text-[10px] font-bold text-[var(--c-brand)]">作品记忆</p>
          <h2 className="m-0 font-display text-[17px] font-bold leading-6 text-[var(--c-text)]">
            {chapterNumber != null ? `第 ${chapterNumber} 章` : '全书记忆'}
          </h2>
          <p className="mt-1 text-[10px] leading-4 text-[var(--c-text-mute)]">
            {syncState === 'syncing'
              ? `正在同步本章，当前 ${syncProgress}%`
              : memoryReady
                ? `已同步至第 ${syncedChapter} 章，伏笔与角色状态可用`
                : '同步作品后，这里会持续更新写作线索'}
          </p>
        </div>
        {memoryReady ? (
          totalFs > 0 ? (
            <span className="shrink-0 text-right text-[10px] leading-4 text-[var(--c-text-mute)]" title="伏笔回收进度">
              伏笔回收<br />
              <span className="font-bold text-[var(--c-text)]">{paidOffFs.length}/{totalFs}</span>
            </span>
          ) : null
        ) : (
          <button onClick={onGoSettings} className="shrink-0 rounded-md px-2 py-1 text-[10px] font-semibold text-[var(--c-brand)] transition hover:bg-[var(--c-brand-faint)]">
            去同步
          </button>
        )}
      </div>

      {/* 本章未同步只作状态提示：同步消耗 AI 额度，保持手动触发，不抢视觉 */}
      {memoryReady && !currentSynced && chapterId && (
        <p className="mt-2 flex items-center gap-1.5 text-[10px] leading-4 text-[var(--c-text-mute)]">
          {syncState === 'syncing'
            ? <><Loader2 size={10} className="animate-spin" /> 本章记忆同步中 {syncProgress}%</>
            : <>本章记忆尚未同步
                <button onClick={handleSyncChapter} className="font-semibold text-[var(--c-brand)] hover:underline">
                  同步
                </button>
              </>}
        </p>
      )}

      {pendingFs.length > 0 && (
        <section className="border-b border-[var(--c-border)] py-5">
          <div className="mb-2 flex items-center gap-2">
            <Zap size={14} className="shrink-0 text-amber-600" />
            <h3 className="m-0 text-[11px] font-bold text-[var(--c-text)]">待回收伏笔</h3>
            <span className="ml-auto text-[10px] tabular-nums text-[var(--c-text-mute)]">{pendingFs.length} 条</span>
          </div>
          <div>
            {pendingFs.slice(0, 3).map((f) => {
              const age = f.age_chapters ?? 0;
              const ageClass = age >= 20
                ? 'bg-[color-mix(in_srgb,var(--c-danger)_8%,var(--c-surface))] text-[var(--c-danger)]'
                : age >= 10
                  ? 'bg-[color-mix(in_srgb,var(--c-warning)_8%,var(--c-surface))] text-[color-mix(in_srgb,var(--c-warning)_70%,var(--c-text))]'
                  : 'bg-[var(--c-brand-faint)] text-[var(--c-brand)]';
              return (
                <div key={f.uuid} className="grid min-h-12 grid-cols-[minmax(0,1fr)_auto] items-center gap-3 border-t border-[var(--c-border)] py-2 first:border-t-0">
                  <span className="min-w-0">
                    <span className="block truncate text-[11px] font-semibold text-[var(--c-text)]">{f.name}</span>
                    {f.summary && <span className="mt-0.5 block truncate text-[9px] text-[var(--c-text-mute)]">{f.summary}</span>}
                  </span>
                  <span className={`shrink-0 rounded-full px-2 py-1 text-[9px] font-bold ${ageClass}`}>{formatAge(age)}</span>
                </div>
              );
            })}
          </div>
          <TextAction onClick={() => onOpenAnalysis?.('foreshadowing')}>查看全部伏笔</TextAction>
        </section>
      )}

      {writingContext && writingContext.current_characters.length > 0 && (
        <section className="border-b border-[var(--c-border)] py-5">
          <div className="mb-3 flex items-center gap-2">
            <Users size={14} className="shrink-0 text-sky-600" />
            <h3 className="m-0 text-[11px] font-bold text-[var(--c-text)]">本章在场</h3>
            <span className="ml-auto text-[10px] tabular-nums text-[var(--c-text-mute)]">{writingContext.current_characters.length} 人</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {writingContext.current_characters.map((c, i) => (
              <button
                key={`${c.name}-${i}`}
                type="button"
                onClick={() => setSnapName(c.name)}
                className="inline-flex h-7 items-center gap-1.5 rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] py-0.5 pl-1 pr-2 text-[10px] font-semibold text-[var(--c-text-soft)] transition hover:border-[var(--c-brand-soft)] hover:text-[var(--c-brand)]"
                title={`查看「${c.name}」现状`}
              >
                <span className="flex h-5 w-5 items-center justify-center rounded-full font-display text-[9px] text-white" style={{ background: AVATAR_COLORS[i % AVATAR_COLORS.length] }}>
                  {c.name.slice(0, 1)}
                </span>
                {c.name}
              </button>
            ))}
          </div>
        </section>
      )}

      {absentCharacters.length > 0 && (
        <section className="border-b border-[var(--c-border)] py-5">
          <div className="mb-2 flex items-center gap-2">
            <UserX size={14} className="shrink-0 text-[var(--c-danger)]" />
            <h3 className="m-0 text-[11px] font-bold text-[var(--c-text)]">角色消失预警</h3>
            <span className="ml-auto text-[10px] tabular-nums text-[var(--c-text-mute)]">{absentCharacters.length} 人</span>
          </div>
          <div>
            {absentCharacters.slice(0, 3).map((c, i) => {
              const ago = c.chapters_ago ?? 0;
              const isUrgent = ago >= 10;
              return (
                <button
                  key={`${c.name}-${i}`}
                  type="button"
                  onClick={() => setSnapName(c.name)}
                  className="flex min-h-11 w-full items-center gap-2 border-t border-[var(--c-border)] py-2 text-left transition-colors first:border-t-0 hover:bg-[var(--c-surface-soft)]"
                >
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${isUrgent ? 'bg-[var(--c-danger)]' : 'bg-stone-300'}`} />
                  <span className="text-[11px] font-semibold text-[var(--c-text)] truncate flex-1">{c.name}</span>
                  <span className={`shrink-0 rounded-full px-2 py-1 text-[9px] font-bold ${isUrgent ? 'bg-[color-mix(in_srgb,var(--c-danger)_8%,var(--c-surface))] text-[var(--c-danger)]' : 'bg-[var(--c-surface-soft)] text-[var(--c-text-soft)]'}`}>
                    {ago} 章未出场
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      )}

      {!memoryReady && !hasMemoryDetails && (
        <div className="py-10 text-center">
          <span className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--c-surface-soft)] text-[var(--c-text-mute)]">
            <Sparkles size={18} />
          </span>
          <p className="text-[10px] leading-5 text-[var(--c-text-mute)]">
            同步作品记忆后，这里会显示<br />伏笔、在场角色和消失预警
          </p>
          <button onClick={onGoSettings} className="mt-3 inline-flex h-8 items-center rounded-md bg-[var(--c-brand-faint)] px-3 text-[10px] font-semibold text-[var(--c-brand)] transition hover:bg-[var(--c-brand-soft)]">
            去同步作品记忆
          </button>
        </div>
      )}

      {(memoryReady || totalFs > 0) && (
        <div className="pt-4">
          <TextAction onClick={() => onOpenAnalysis?.('foreshadowing')}>打开伏笔追踪</TextAction>
        </div>
      )}

      {(memoryReady || foreshadowing.length > 0 || characterPresence.length > 0) && (
        <MemoryCorrectionSection storyId={storyId} />
      )}

      {snapName && (
        <CharacterSnapshotPopover storyId={storyId} name={snapName} onClose={() => setSnapName(null)} />
      )}
    </div>
  );
}

/** 记忆勘误：作者查看并纠正 AI 抽取错的事实，勘误立即影响后续写作注入 */
function MemoryCorrectionSection({ storyId }: { storyId: number }) {
  const [facts, setFacts] = useState<{
    characters: MemoryFact[];
    foreshadowing: (MemoryFact & { uuid: string })[];
  } | null>(null);
  const [collapsed, setCollapsed] = useState(true);
  const [editing, setEditing] = useState<{ kind: 'character' | 'foreshadowing'; key: string; label: string; text: string; correctionId?: number | null } | null>(null);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await listMemoryFacts(storyId);
      setFacts({ characters: res.characters, foreshadowing: res.foreshadowing });
    } catch { /* 静默 */ }
  }, [storyId]);

  useEffect(() => {
    if (!collapsed) void load();
  }, [collapsed, load]);

  const total = (facts?.characters.length ?? 0) + (facts?.foreshadowing.length ?? 0);

  const handleSave = async () => {
    if (!editing || saving) return;
    setSaving(true);
    try {
      await saveMemoryCorrection(storyId, editing.kind, editing.key, draft);
      toast.success('已勘误', { description: '后续写作将按修正后的记忆执行' });
      setEditing(null);
      void load();
    } catch (err: unknown) {
      toast.error('勘误失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    } finally {
      setSaving(false);
    }
  };

  const handleRestore = async (item: { correctionId?: number | null }) => {
    if (item.correctionId == null) return;
    try {
      await deleteMemoryCorrection(storyId, item.correctionId);
      toast.success('已恢复自动记忆');
      void load();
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
              <span className="shrink-0 rounded-full bg-[var(--c-brand-faint)] px-1.5 py-px text-[9px] font-bold text-[var(--c-brand-hover)]">已勘误</span>
            )}
          </span>
          {item.summary && <span className="mt-0.5 block line-clamp-2 text-[9px] leading-4 text-[var(--c-text-mute)]">{item.summary}</span>}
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
              setDraft(item.summary || '');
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
    <section className="border-b border-[var(--c-border)] py-5">
      <button
        type="button"
        onClick={() => setCollapsed((v) => !v)}
        className="flex w-full items-center gap-2 text-left"
      >
        <Wrench size={14} className="shrink-0 text-[var(--c-text-mute)]" />
        <h3 className="m-0 text-[11px] font-bold text-[var(--c-text)]">记忆勘误</h3>
        <span className="ml-auto text-[10px] tabular-nums text-[var(--c-text-mute)]">{total} 条</span>
        <ArrowRight size={12} className={`shrink-0 text-[var(--c-text-mute)] transition-transform ${collapsed ? '' : 'rotate-90'}`} />
      </button>
      <p className="mt-1 text-[9px] leading-4 text-[var(--c-text-mute)]">
        AI 抽取的记忆可能出错，纠正后立即影响后续写作
      </p>
      {!collapsed && (
        <div className="mt-2">
          {facts === null ? (
            <div className="flex items-center justify-center py-4 text-[var(--c-text-mute)]">
              <Loader2 size={14} className="animate-spin" />
            </div>
          ) : total === 0 ? (
            <p className="py-3 text-center text-[10px] text-[var(--c-text-mute)]">还没有记忆事实，先同步作品</p>
          ) : (
            <>
              {facts.foreshadowing.map((f) => row('foreshadowing', f))}
              {facts.characters.map((c) => row('character', c))}
            </>
          )}
        </div>
      )}

      {editing && (
        <div className="fixed inset-0 z-[90] flex items-center justify-center bg-black/30 backdrop-blur-[2px]" onMouseDown={(e) => { if (e.target === e.currentTarget) setEditing(null); }}>
          <div className="animate-message-in w-full max-w-md rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-4 shadow-2xl">
            <div className="text-xs font-bold text-[var(--c-text)]">纠正记忆 · {editing.label}</div>
            <textarea
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              rows={4}
              autoFocus
              placeholder="写下正确的事实，例如：林墨左手受伤，三周未愈"
              className="mt-3 w-full resize-none rounded-lg border border-[var(--c-border)] px-3 py-2 text-[12px] leading-5 text-[var(--c-text-soft)] focus:outline-none focus:ring-2 focus:ring-emerald-200"
            />
            <div className="mt-3 flex justify-end gap-2">
              <button onClick={() => setEditing(null)} className="ghost-button px-3 py-1.5 text-xs">取消</button>
              <button
                onClick={() => void handleSave()}
                disabled={saving || !draft.trim()}
                className="brand-button px-3.5 py-1.5 text-xs disabled:opacity-50"
              >
                {saving ? '保存中…' : '保存勘误'}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

function TextAction({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <button onClick={onClick} className="mt-2 inline-flex h-7 items-center gap-1 text-[10px] font-semibold text-[var(--c-brand)] transition hover:text-[var(--c-brand-hover)]">
      {children}
      <ArrowRight size={12} />
    </button>
  );
}

const AVATAR_COLORS = [
  '#0f9b78',
  '#c87908',
  '#4777d2',
  '#7755c7',
  '#168ca8',
  '#d65d45',
];
