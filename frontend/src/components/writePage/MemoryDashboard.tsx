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
  Loader2,
  RefreshCw,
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

  return (
    <div className="flex flex-col h-full overflow-y-auto px-3.5 py-3 space-y-2.5">
      {/* ── 记忆状态条（含回收率小字） ── */}
      <div className="rounded-2xl border border-stone-200/80 bg-gradient-to-br from-[#fdfbf5] to-[#faf6ec] px-3.5 py-2.5">
        <div className="flex items-center gap-2">
          <span className={`w-2 h-2 rounded-full shadow-[0_0_0_4px_rgba(16,185,129,0.12)] ${memoryReady ? 'bg-emerald-500' : 'bg-stone-300'}`} />
          <span className="font-display text-[13px] font-bold text-stone-900">作品记忆</span>
          {syncState === 'syncing' ? (
            <span className="ml-auto flex items-center gap-1.5 text-[10px] text-emerald-600">
              <Loader2 size={10} className="animate-spin" />
              同步本章中 {syncProgress}%
            </span>
          ) : memoryReady ? (
            <span className="ml-auto text-[10px] text-stone-400">
              第{syncedChapter}章 · {charCount}角色{totalFs > 0 ? ` · 伏笔${paidOffFs.length}/${totalFs}已回收` : ''}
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
            className="mt-2 w-full inline-flex items-center justify-center gap-1.5 rounded-full bg-emerald-50 border border-emerald-200/70 px-2 py-1.5 text-[11px] font-medium text-emerald-700 transition hover:bg-emerald-100"
          >
            <RefreshCw size={11} />
            同步本章（伏笔、角色实时更新）
          </button>
        )}
      </div>

      {/* ── 待回收伏笔：只显示最紧急 2 条 ── */}
      {pendingFs.length > 0 && (
        <div className="rounded-2xl border border-stone-200/80 bg-white px-3.5 py-3">
          <div className="flex items-center gap-1.5 mb-2">
            <Zap size={11} className="text-amber-500 shrink-0" />
            <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400">待回收伏笔</span>
            <span className="ml-auto text-[10px] text-stone-400 tabular-nums">{pendingFs.length} 条</span>
          </div>
          <div className="space-y-1">
            {pendingFs.slice(0, 2).map((f) => {
              const age = f.age_chapters ?? 0;
              const ageColor = age >= 20 ? 'text-rose-500' : age >= 10 ? 'text-amber-600' : 'text-emerald-600';
              const ageBg = age >= 20 ? 'bg-rose-50' : age >= 10 ? 'bg-amber-50' : 'bg-emerald-50';
              const dotColor = age >= 20 ? 'bg-rose-400' : age >= 10 ? 'bg-amber-400' : 'bg-emerald-400';
              return (
                <div key={f.uuid} className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-stone-50 transition-colors">
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${dotColor}`} />
                  <span className="text-[11px] font-semibold text-stone-800 truncate flex-1">{f.name}</span>
                  {f.summary && <span className="text-[10px] text-stone-400 truncate flex-1 hidden sm:block">{f.summary}</span>}
                  <span className={`text-[9px] font-bold ${ageColor} shrink-0 rounded-full px-1.5 py-0.5 ${ageBg}`}>{formatAge(age)}</span>
                </div>
              );
            })}
          </div>
          {pendingFs.length > 2 && (
            <button
              onClick={() => onOpenAnalysis?.('foreshadowing')}
              className="mt-2 w-full rounded-lg border border-dashed border-stone-200 py-1.5 text-[10px] text-stone-400 hover:border-emerald-300 hover:text-emerald-600 transition-colors"
            >
              查看全部 {pendingFs.length} 个 →
            </button>
          )}
        </div>
      )}

      {/* ── 本章在场角色（渐变头像胶囊） ── */}
      {writingContext && writingContext.current_characters.length > 0 && (
        <div className="rounded-2xl border border-stone-200/80 bg-white px-3.5 py-3">
          <div className="flex items-center gap-1.5 mb-2">
            <Users size={11} className="text-sky-500 shrink-0" />
            <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400">本章在场</span>
            <span className="ml-auto text-[10px] text-stone-400 tabular-nums">{writingContext.current_characters.length} 人</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {writingContext.current_characters.map((c, i) => (
              <button
                key={`${c.name}-${i}`}
                type="button"
                onClick={() => setSnapName(c.name)}
                className="inline-flex items-center gap-1.5 rounded-full border border-stone-200/80 bg-white px-2 py-0.5 text-[10px] font-semibold text-stone-700 transition hover:-translate-y-0.5 hover:border-emerald-300 hover:text-emerald-700 hover:shadow-sm"
                title={`查看「${c.name}」现状`}
              >
                <span className="flex h-4 w-4 items-center justify-center rounded-full font-display text-[9px] text-white" style={{ background: AVATAR_GRADIENTS[i % AVATAR_GRADIENTS.length] }}>
                  {c.name.slice(0, 1)}
                </span>
                {c.name}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* ── 角色消失预警：只显示最紧急 2 人 ── */}
      {absentCharacters.length > 0 && (
        <div className="rounded-2xl border border-stone-200/80 bg-white px-3.5 py-3">
          <div className="flex items-center gap-1.5 mb-2">
            <Users size={11} className="text-rose-400 shrink-0" />
            <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400">角色消失预警</span>
            <span className="ml-auto text-[10px] text-stone-400 tabular-nums">{absentCharacters.length} 人</span>
          </div>
          <div className="space-y-1">
            {absentCharacters.slice(0, 2).map((c, i) => {
              const ago = c.chapters_ago ?? 0;
              const isUrgent = ago >= 10;
              return (
                <button
                  key={`${c.name}-${i}`}
                  type="button"
                  onClick={() => setSnapName(c.name)}
                  className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-stone-50"
                >
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${isUrgent ? 'bg-rose-400' : 'bg-stone-300'}`} />
                  <span className="text-[11px] font-semibold text-stone-800 truncate flex-1">{c.name}</span>
                  <span className={`text-[9px] font-bold shrink-0 rounded-full px-1.5 py-0.5 ${isUrgent ? 'text-rose-500 bg-rose-50' : 'text-stone-500 bg-stone-50'}`}>
                    {ago} 章未出场
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* 无数据提示 */}
      {!memoryReady && !writingContext && (
        <div className="text-center py-6">
          <Sparkles size={24} className="mx-auto text-stone-300 mb-2" />
          <p className="text-[11px] text-stone-400 leading-relaxed">
            同步作品记忆后<br />这里会显示伏笔、在场角色、消失预警等
          </p>
        </div>
      )}

      {/* ── 底部入口行（详情弹窗化） ── */}
      <button
        onClick={() => onOpenAnalysis?.('foreshadowing')}
        className="w-full rounded-xl border border-dashed border-stone-200 py-2 text-[11px] text-stone-400 hover:border-emerald-300 hover:text-emerald-600 transition-colors"
      >
        更多分析 · 伏笔追踪 →
      </button>

      {/* 角色现状快照弹窗（全屏大卡片） */}
      {snapName && (
        <CharacterSnapshotPopover storyId={storyId} name={snapName} onClose={() => setSnapName(null)} />
      )}
    </div>
  );
}

/** 在场角色头像渐变（与设定模块人物页一致） */
const AVATAR_GRADIENTS = [
  'linear-gradient(135deg,#14b8a6,#0d9488)',
  'linear-gradient(135deg,#d97706,#b45309)',
  'linear-gradient(135deg,#8b5cf6,#6d28d9)',
  'linear-gradient(135deg,#3b82f6,#2563eb)',
  'linear-gradient(135deg,#06b6d4,#0891b2)',
  'linear-gradient(135deg,#f59e0b,#d97706)',
];
