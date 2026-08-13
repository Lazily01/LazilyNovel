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
import { useEffect, useState } from 'react';
import {
  BookOpen,
  Clock,
  GitBranch,
  ListTree,
  Loader2,
  Network,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Users,
  Zap,
} from 'lucide-react';
import { toast } from 'sonner';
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
  onOpenAnalysis?: (key: string) => void;
  onOpenGraph?: () => void;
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

export default function MemoryDashboard({ storyId, chapterId, onOpenAnalysis, onOpenGraph, onGoSettings }: Props) {
  const [graphStatus, setGraphStatus] = useState<GraphStatus | null>(null);
  const [writingContext, setWritingContext] = useState<WritingContext | null>(null);
  const [foreshadowing, setForeshadowing] = useState<ForeshadowingItem[]>([]);
  const [characterPresence, setCharacterPresence] = useState<CharacterPresence[]>([]);
  const [lastConsistency, setLastConsistency] = useState<AnalysisResult | null>(null);
  const [checking, setChecking] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [status, fsResult, analysisResult, presenceResult] = await Promise.all([
          getGraphStatus(storyId).catch(() => null),
          listForeshadowing(storyId).catch(() => ({ foreshadowing: [] as GraphCharacter[] })),
          listAnalysisResults(storyId, 10).catch(() => ({ results: [] as AnalysisResult[] })),
          getCharacterPresence(storyId).catch(() => ({ characters: [] as CharacterPresence[], current_chapter: null })),
        ]);
        if (cancelled) return;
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
          if (!cancelled) setWritingContext(ctx);
        }
      } catch { /* 静默 */ }

    })();
    return () => { cancelled = true; };
  }, [storyId, chapterId]);

  const memoryReady = Boolean(graphStatus?.built && (graphStatus?.total_entities ?? 0) > 0);
  const syncedChapter = graphStatus?.synced_chapter_numbers?.length
    ? Math.max(...graphStatus.synced_chapter_numbers)
    : 0;
  const charCount = graphStatus?.character_count ?? 0;
  const fsCount = graphStatus?.foreshadowing_count ?? 0;

  const pendingFs = foreshadowing.filter((f) => f.latest_status === 'pending');
  const paidOffFs = foreshadowing.filter((f) => f.latest_status === 'paid_off');
  const droppedFs = foreshadowing.filter((f) => f.latest_status === 'dropped');
  const totalFs = foreshadowing.length;
  const recoveryRate = totalFs > 0 ? Math.round((paidOffFs.length / totalFs) * 100) : 0;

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
          {memoryReady ? (
            <span className="text-[10px] text-stone-400 ml-auto">
              第{syncedChapter}章 · {charCount}角色 · {fsCount}伏笔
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
      </Section>

      {/* ── 伏笔回收率 ── */}
      {totalFs > 0 && (
        <Section title="伏笔回收率" icon={Zap}>
          <div className="flex items-center gap-2 text-[10px]">
            <span className="text-emerald-600 font-semibold">{recoveryRate}%</span>
            <span className="text-stone-400">已回收 {paidOffFs.length}</span>
            <span className="text-stone-300">·</span>
            <span className="text-amber-500">待回收 {pendingFs.length}</span>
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

      {/* ── 最近章节 ── */}
      {writingContext && writingContext.recent_chapters.length > 0 && (
        <Section title="最近章节" icon={BookOpen} count={writingContext.recent_chapters.length}>
          <div className="space-y-2">
            {writingContext.recent_chapters.map((c) => (
              <div key={c.chapter_number}>
                <div className="flex items-center gap-1.5">
                  <span className="text-[11px] font-semibold text-stone-700 truncate flex-1">{c.title}</span>
                  {c.word_count > 0 && (
                    <span className="text-[9px] text-stone-400 shrink-0">{(c.word_count / 1000).toFixed(1)}k</span>
                  )}
                </div>
                {c.summary ? (
                  <p className="text-[10px] text-stone-500 leading-snug line-clamp-2">{c.summary}</p>
                ) : (
                  <p className="text-[10px] text-stone-300">无摘要</p>
                )}
              </div>
            ))}
          </div>
        </Section>
      )}

      {/* ── 本章在场角色 ── */}
      {writingContext && writingContext.current_characters.length > 0 && (
        <Section title="本章在场" icon={Users} count={writingContext.current_characters.length}>
          <div className="flex flex-wrap gap-1">
            {writingContext.current_characters.map((c) => (
              <span
                key={c.name}
                className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700 border border-emerald-100/60"
              >
                {c.name}
              </span>
            ))}
          </div>
        </Section>
      )}

      {/* ── 角色消失预警 ── */}
      {absentCharacters.length > 0 && (
        <Section title="角色消失预警" icon={Users} count={absentCharacters.length}>
          <div className="space-y-1.5">
            {absentCharacters.map((c) => {
              const ago = c.chapters_ago ?? 0;
              const isUrgent = ago >= 10;
              return (
                <div key={c.name} className={`flex items-center gap-2 rounded-lg px-2 py-1.5 ${isUrgent ? 'bg-rose-50' : 'bg-stone-50'}`}>
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${isUrgent ? 'bg-rose-400' : 'bg-stone-300'}`} />
                  <span className="text-[11px] text-stone-700 truncate flex-1">{c.name}</span>
                  <span className={`text-[9px] font-medium shrink-0 ${isUrgent ? 'text-rose-500' : 'text-stone-400'}`}>
                    {ago} 章未出场
                  </span>
                </div>
              );
            })}
          </div>
        </Section>
      )}

      {/* ── 更多分析工具 ── */}
      <div className="pt-2 border-t border-stone-100">
        <div className="text-[9px] font-semibold uppercase tracking-wider text-stone-300 mb-2">更多分析</div>
        <div className="grid grid-cols-2 gap-1.5">
          <ToolBtn icon={ListTree} label="大纲偏离" color="text-amber-700" bg="bg-amber-50/80 hover:bg-amber-100/80" onClick={() => onOpenAnalysis?.('outline_deviation')} />
          <ToolBtn icon={Clock} label="时间线" color="text-sky-600" bg="bg-sky-50/80 hover:bg-sky-100/80" onClick={() => onOpenAnalysis?.('timeline')} />
          <ToolBtn icon={GitBranch} label="情节脑图" color="text-fuchsia-600" bg="bg-fuchsia-50/80 hover:bg-fuchsia-100/80" onClick={() => onOpenAnalysis?.('mindmap')} />
          <ToolBtn icon={Network} label="关系网络" color="text-indigo-600" bg="bg-indigo-50/80 hover:bg-indigo-100/80" onClick={onOpenGraph} />
        </div>
      </div>

      {/* 无数据提示 */}
      {!memoryReady && !writingContext && (
        <div className="text-center py-6">
          <Sparkles size={24} className="mx-auto text-stone-300 mb-2" />
          <p className="text-[11px] text-stone-400 leading-relaxed">
            同步作品记忆后<br />这里会显示伏笔、一致性、章节摘要等
          </p>
        </div>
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

function ToolBtn({
  icon: Icon,
  label,
  color,
  bg,
  onClick,
}: {
  icon: typeof BookOpen;
  label: string;
  color: string;
  bg: string;
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex items-center gap-1.5 rounded-lg ${bg} border border-stone-100/80 px-2.5 py-1.5 transition hover:shadow-sm`}
    >
      <Icon size={12} className={color} />
      <span className="text-[10px] font-medium text-stone-600">{label}</span>
    </button>
  );
}
