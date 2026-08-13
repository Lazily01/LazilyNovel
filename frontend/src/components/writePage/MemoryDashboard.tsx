/**
 * 记忆仪表盘：扁平信息流，所有关键状态直接展示。
 *
 * 不再是「卡片网格 -> 点进去看子面板」的导航模式。
 * 而是一屏滚动看完：
 * 1. 记忆同步状态
 * 2. 待回收伏笔（直接列出，带年龄色标）
 * 3. 一致性检查结果（直接列出冲突句）
 * 4. 最近章节摘要
 * 5. 本章在场角色
 * 6. 底部：复杂分析工具入口（大纲/时间线/脑图）
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  BookOpen,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Users,
  Zap,
} from 'lucide-react';
import { toast } from 'sonner';
import CharacterSnapshotPopover from './CharacterSnapshotPopover';
import {
  buildChapterGraph,
  getTaskStatus,
} from '../../lib/api/graph';
import {
  consistencyCheck,
  getCharacterPresence,
  getGraphStatus,
  getWritingContext,
  listAnalysisResults,
  listForeshadowing,
  type GraphStatus,
  type WritingContext,
  type AnalysisResult,
  type GraphCharacter,
  type CharacterPresence,
} from '../../lib/api/stories';

interface Props {
  storyId: number;
  chapterId: number | null;
  chapterNumber?: number | null;
  onOpenAnalysis?: (key: string) => void;
  onGoSettings?: () => void;
}

interface ForeshadowingItem {
  uuid: string;
  name: string;
  summary: string;
  latest_status: string;
  age_chapters?: number | null;
}

function formatAge(age: number | null | undefined): string {
  if (age === null || age === undefined || age <= 0) return '本章';
  if (age === 1) return '1 章前';
  return `${age} 章前`;
}

export default function MemoryDashboard({ storyId, chapterId, chapterNumber, onOpenAnalysis, onGoSettings }: Props) {
  const [graphStatus, setGraphStatus] = useState<GraphStatus | null>(null);
  const [writingContext, setWritingContext] = useState<WritingContext | null>(null);
  const [foreshadowing, setForeshadowing] = useState<ForeshadowingItem[]>([]);
  const [characterPresence, setCharacterPresence] = useState<CharacterPresence[]>([]);
  const [lastConsistency, setLastConsistency] = useState<AnalysisResult | null>(null);
  const [checking, setChecking] = useState(false);
  // 点击角色 → 弹出角色现状快照（全屏大弹窗）
  const [snapName, setSnapName] = useState<string | null>(null);
  // 本章增量同步：idle=空闲 / syncing=构建中
  const [syncState, setSyncState] = useState<'idle' | 'syncing'>('idle');
  const [syncProgress, setSyncProgress] = useState(0);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const loadTokenRef = useRef(0);

  const load = useCallback(async () => {
    // token 守卫：切章/手动刷新后旧请求回来直接丢弃，避免污染新数据
    const token = ++loadTokenRef.current;
    try {
      const [status, fsResult, analysisResult, presenceResult] = await Promise.all([
        getGraphStatus(storyId).catch(() => null),
        listForeshadowing(storyId).catch(() => ({ foreshadowing: [] as GraphCharacter[] })),
        listAnalysisResults(storyId, 10).catch(() => ({ results: [] as AnalysisResult[] })),
        getCharacterPresence(storyId).catch(() => ({ characters: [] as CharacterPresence[], current_chapter: null })),
      ]);
      if (token !== loadTokenRef.current) return;
      setGraphStatus(status);
      setCharacterPresence(presenceResult.characters || []);
      const fsItems = (fsResult.foreshadowing || []).map((f: GraphCharacter) => ({
        uuid: f.uuid || f.name,
        name: f.name,
        summary: f.summary || '',
        // M14：直接用后端 latest_status，不要回退到 labels[0]（那是实体类型标签如 'Foreshadowing'，
        // 会让 pendingFs 过滤为空、待回收伏笔和回收率显示错误）。与 ForeshadowingPanel 一致。
        latest_status: (f as any).latest_status || (f as any).attributes?.status || 'pending',
        age_chapters: (f as any).age_chapters ?? null,
      })) as ForeshadowingItem[];
      setForeshadowing(fsItems);
      const consistency = (analysisResult.results || []).find(
        (r: AnalysisResult) => r.analysis_type === 'consistency',
      );
      setLastConsistency(consistency ?? null);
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
  const charCount = graphStatus?.character_count ?? 0;
  const fsCount = graphStatus?.foreshadowing_count ?? 0;

  // 回收率统计用图谱快照（含 paid_off/dropped 完整状态）
  const paidOffFs = foreshadowing.filter((f) => f.latest_status === 'paid_off');
  const droppedFs = foreshadowing.filter((f) => f.latest_status === 'dropped');
  const graphPendingCount = foreshadowing.filter((f) => f.latest_status === 'pending').length;
  const totalFs = foreshadowing.length;
  const recoveryRate = totalFs > 0 ? Math.round((paidOffFs.length / totalFs) * 100) : 0;

  // 待回收伏笔：实时年龄来自开写状态卡（后端按当前章号实时计算 age_chapters，零 LLM 成本）
  const pendingFs = writingContext?.pending_foreshadowing ?? [];

  // 角色消失预警：按上次出场距离当前章的章数排序，消失久的排前面
  const currentCh = graphStatus?.synced_chapter_numbers?.length
    ? Math.max(...graphStatus.synced_chapter_numbers)
    : null;
  const absentCharacters = characterPresence
    .map((c) => ({
      name: c.name,
      last_chapter: c.last_chapter,
      chapters_ago: c.last_chapter != null && currentCh != null ? currentCh - c.last_chapter : null,
    }))
    .filter((c) => c.chapters_ago !== null && c.chapters_ago > 0)
    .sort((a, b) => (b.chapters_ago ?? 0) - (a.chapters_ago ?? 0))
    .slice(0, 6);

  const handleCheck = async () => {
    if (!chapterId || checking) return;
    setChecking(true);
    try {
      await consistencyCheck(chapterId);
      const results = await listAnalysisResults(storyId, 10).catch(() => ({ results: [] as AnalysisResult[] }));
      const consistency = (results.results || []).find((r: AnalysisResult) => r.analysis_type === 'consistency');
      setLastConsistency(consistency ?? null);
      toast.success('一致性检查完成');
    } catch (err: unknown) {
      toast.error('检查失败', { description: err instanceof Error ? err.message : String(err) });
    } finally {
      setChecking(false);
    }
  };

  return (
    <div className="flex flex-col h-full overflow-y-auto px-3.5 py-3 space-y-3">
      {/* ── 记忆状态 ── */}
      <Section>
        <div className="flex items-center gap-2">
          <span className={`w-2 h-2 rounded-full ${memoryReady ? 'bg-emerald-500' : 'bg-stone-300'}`} />
          <span className="text-xs font-bold text-stone-800">作品记忆</span>
          {syncState === 'syncing' ? (
            <span className="ml-auto flex items-center gap-1.5 text-[10px] text-emerald-600">
              <Loader2 size={10} className="animate-spin" />
              同步本章中 {syncProgress}%
            </span>
          ) : memoryReady ? (
            <span className="text-[10px] text-stone-400 ml-auto">
              第{syncedChapter}章 · {charCount}角色{fsCount > 0 ? ` · ${fsCount}伏笔` : ''}
            </span>
          ) : (
            <button
              onClick={onGoSettings}
              className="ml-auto text-[10px] font-medium text-emerald-600 hover:underline"
            >
              去同步 &rarr;
            </button>
          )}
        </div>
        {/* 当前章未同步：半自动同步入口（写完一章点一下，本章数据全部更新） */}
        {memoryReady && !currentSynced && chapterId && syncState !== 'syncing' && (
          <button
            onClick={handleSyncChapter}
            className="mt-2 w-full inline-flex items-center justify-center gap-1.5 rounded-lg bg-emerald-50 border border-emerald-200/70 px-2 py-1.5 text-[11px] font-medium text-emerald-700 transition hover:bg-emerald-100"
          >
            <RefreshCw size={11} />
            同步本章（伏笔、角色、一致性实时更新）
          </button>
        )}
      </Section>

      {/* ── 伏笔回收率 ── */}
      {totalFs > 0 && (
        <Section title="伏笔回收率" icon={Zap}>
          <div className="flex items-center gap-2 text-[10px]">
            <span className="text-emerald-600 font-semibold">{recoveryRate}%</span>
            <span className="text-stone-400">已回收 {paidOffFs.length}</span>
            <span className="text-stone-300">·</span>
            <span className="text-amber-500">待回收 {graphPendingCount}</span>
            {droppedFs.length > 0 && (
              <>
                <span className="text-stone-300">·</span>
                <span className="text-stone-400">废弃 {droppedFs.length}</span>
              </>
            )}
          </div>
        </Section>
      )}

      {/* ── 待回收伏笔 ── */}
      {pendingFs.length > 0 && (
        <Section title="待回收伏笔" icon={Zap} count={pendingFs.length}>
          <div className="space-y-1.5">
            {pendingFs.slice(0, 6).map((f) => {
              const age = f.age_chapters ?? 0;
              const ageColor = age >= 20 ? 'text-rose-500' : age >= 10 ? 'text-amber-500' : 'text-emerald-500';
              const ageBg = age >= 20 ? 'bg-rose-50' : age >= 10 ? 'bg-amber-50' : 'bg-emerald-50';
              return (
                <div key={f.uuid} className={`flex items-center gap-2 rounded-lg ${ageBg} px-2 py-1.5`}>
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${age >= 20 ? 'bg-rose-400' : age >= 10 ? 'bg-amber-400' : 'bg-emerald-400'}`} />
                  <span className="text-[11px] text-stone-700 truncate flex-1">{f.name}</span>
                  {f.summary && <span className="text-[10px] text-stone-400 truncate flex-1">{f.summary}</span>}
                  <span className={`text-[9px] font-medium ${ageColor} shrink-0`}>{formatAge(age)}</span>
                </div>
              );
            })}
            {pendingFs.length > 6 && (
              <button
                onClick={() => onOpenAnalysis?.('foreshadowing')}
                className="text-[10px] text-stone-400 hover:text-stone-600"
              >
                查看全部 {pendingFs.length} 个
                </button>
            )}
          </div>
        </Section>
      )}

      {/* ── 一致性检查 ── */}
      {chapterId && (
        <Section
          title="一致性检查"
          icon={ShieldCheck}
          count={lastConsistency?.findings_count}
          action={
            <button
              onClick={handleCheck}
              disabled={checking || !memoryReady}
              className="text-[10px] font-medium text-emerald-600 hover:text-emerald-800 disabled:opacity-40 flex items-center gap-1"
            >
              {checking ? <Loader2 size={10} className="animate-spin" /> : <RefreshCw size={10} />}
              {lastConsistency ? '重新检查' : '检查'}
            </button>
          }
        >
          {!memoryReady ? (
            <p className="text-[10px] text-stone-400">同步作品记忆后可检查</p>
          ) : lastConsistency ? (
            <div>
              <p className="text-[10px] text-stone-500 mb-1">{lastConsistency.summary}</p>
              <button
                onClick={() => onOpenAnalysis?.('consistency')}
                className="text-[10px] text-emerald-600 hover:underline"
              >
                查看详情 &rarr;
              </button>
            </div>
          ) : (
            <p className="text-[10px] text-stone-400">尚未检查，点击「检查」</p>
          )}
        </Section>
      )}

      {/* ── 本章在场角色 ── */}
      {writingContext && writingContext.current_characters.length > 0 && (
        <Section title="本章在场" icon={Users} count={writingContext.current_characters.length}>
          <div className="flex flex-wrap gap-1">
            {writingContext.current_characters.map((c, i) => (
              <button
                key={`${c.name}-${i}`}
                type="button"
                onClick={() => setSnapName(c.name)}
                className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700 border border-emerald-100/60 transition hover:bg-emerald-100 hover:border-emerald-200"
                title={`查看「${c.name}」现状`}
              >
                {c.name}
              </button>
            ))}
          </div>
        </Section>
      )}

      {/* ── 角色消失预警 ── */}
      {absentCharacters.length > 0 && (
        <Section title="角色消失预警" icon={Users} count={absentCharacters.length}>
          <div className="space-y-1.5">
            {absentCharacters.map((c, i) => {
              const ago = c.chapters_ago ?? 0;
              const isUrgent = ago >= 10;
              return (
                <button
                  key={`${c.name}-${i}`}
                  type="button"
                  onClick={() => setSnapName(c.name)}
                  className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition ${isUrgent ? 'bg-rose-50 hover:bg-rose-100' : 'bg-stone-50 hover:bg-stone-100'}`}
                >
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${isUrgent ? 'bg-rose-400' : 'bg-stone-300'}`} />
                  <span className="text-[11px] text-stone-700 truncate flex-1">{c.name}</span>
                  <span className={`text-[9px] font-medium shrink-0 ${isUrgent ? 'text-rose-500' : 'text-stone-400'}`}>
                    {ago} 章未出场
                  </span>
                </button>
              );
            })}
          </div>
        </Section>
      )}

      {/* 无数据提示 */}
      {!memoryReady && !writingContext && (
        <div className="text-center py-6">
          <Sparkles size={24} className="mx-auto text-stone-300 mb-2" />
          <p className="text-[11px] text-stone-400 leading-relaxed">
            同步作品记忆后<br />这里会显示伏笔、一致性、章节摘要等
          </p>
        </div>
      )}

      {/* 角色现状快照弹窗（全屏大卡片） */}
      {snapName && (
        <CharacterSnapshotPopover storyId={storyId} name={snapName} onClose={() => setSnapName(null)} />
      )}
    </div>
  );
}

// ─── 区块组件 ──────────────────────────────────
function Section({
  title,
  icon: Icon,
  count,
  action,
  children,
}: {
  title?: string;
  icon?: typeof BookOpen;
  count?: number;
  action?: React.ReactNode;
  children?: React.ReactNode;
}) {
  if (!title) {
    return <div>{children}</div>;
  }
  return (
    <div>
      <div className="flex items-center gap-1.5 mb-1.5">
        {Icon && <Icon size={11} className="text-stone-400 shrink-0" />}
        <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400">{title}</span>
        {count !== undefined && count > 0 && (
          <span className="text-[9px] text-stone-300 tabular-nums">{count}</span>
        )}
        {action && <div className="ml-auto">{action}</div>}
      </div>
      {children}
    </div>
  );
}
