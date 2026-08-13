/**
 * 图谱构建状态条 — 放在设定 Tab 顶部。
 *
 * 产品设计（E2）：
 * - 知识图谱是"设定"的来源，所以构建入口放这里因果关系最清晰
 * - 用户看到「暂无设定」→ 上面就是「构建图谱」，直觉顺
 * - 状态条 3 态：未构建 / 构建中（带进度）/ 已构建（带实体数）
 * - 「构建 ▾」下拉 3 选项：当前章节 / 当前卷 / 全量（全量带确认弹窗）
 *
 * 替代了原来埋在「走向预测」里的构建按钮（E3 清理）。
 */
import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  ChevronDown,
  CheckCircle2,
  FileText,
  Layers,
  Loader2,
  Network,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  buildChapterGraph,
  buildStoryGraph,
  buildVolumeGraph,
  cancelGraphBuild,
  getActiveBuildTask,
  getGraphStatus,
  getTaskStatus,
  type GraphBuildTaskStarted,
  type GraphStatus,
} from '../../lib/api/stories';
import type { Volume } from '../../lib/api/stories';

interface Props {
  storyId: number;
  /** 当前章节 id（用于"构建当前章节"）；为 null 时该选项禁用 */
  currentChapterId?: number | null;
  /** 当前卷 id（用于"构建当前卷"）；为 null 时该选项禁用 */
  currentVolumeId?: number | null;
  /** 作品全部卷，供用户选择要同步的卷 */
  volumes?: Volume[];
  /** 当前章节总数（用于全量构建的风险提示估算） */
  chaptersCount?: number;
  /** 图谱构建完成后回调（让设定面板刷新实体） */
  onGraphBuilt?: () => void;
  /** 打开已同步作品记忆的关系网络 */
  onOpenGraph?: () => void;
}

type BuildKind = 'chapter' | 'volume' | 'full';

export default function GraphStatusBar({
  storyId,
  currentChapterId,
  currentVolumeId,
  volumes = [],
  chaptersCount,
  onGraphBuilt,
  onOpenGraph,
}: Props) {
  const [status, setStatus] = useState<GraphStatus | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(true);
  const [building, setBuilding] = useState(false);
  const [buildProgress, setBuildProgress] = useState<number>(0);
  const [buildMessage, setBuildMessage] = useState<string>('');
  const [confirmFull, setConfirmFull] = useState(false);
  const [infoOpen, setInfoOpen] = useState(false);
  const [parallelBatch, setParallelBatch] = useState(1);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  // 全量构建确认弹窗打开期间暂存的并行度（弹窗确认后传给 startBuild）
  const pendingParallel = useRef<number | undefined>(undefined);

  // 拉图谱状态
  const refreshStatus = async () => {
    setLoadingStatus(true);
    try {
      const s = await getGraphStatus(storyId);
      setStatus(s);
    } catch {
      setStatus(null);
    } finally {
      setLoadingStatus(false);
    }
  };

  useEffect(() => {
    refreshStatus();
  }, [storyId]);

  // 挂载时恢复进行中任务：刷新/切页回来仍能看到同步进度
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const active = await getActiveBuildTask(storyId);
        if (cancelled || !active?.task_id) return;
        setBuilding(true);
        setBuildProgress(active.progress ?? 0);
        setBuildMessage(active.message ?? '');
        pollTask(active.task_id);
      } catch {
        // 接口失败不致命
      }
    })();
    return () => {
      cancelled = true;
      stopPoll();  // M27：清掉旧故事的轮询 interval，避免切故事后旧轮询触发错误故事的状态更新
    };
  }, [storyId]);

  // 轮询 task 进度
  const pollTask = (taskId: string) => {
    if (pollRef.current) clearInterval(pollRef.current);
    pollRef.current = setInterval(async () => {
      try {
        const task = await getTaskStatus(taskId);
        setBuildProgress(task.progress ?? 0);
        setBuildMessage(task.message ?? '');
        if (task.status === 'completed') {
          stopPoll();
          setBuilding(false);
          const result = task.result as {
            cancelled?: boolean;
            failed_chunks?: number;
            failed_details?: Array<{ name?: string; error?: string }>;
          } | undefined;
          if (result?.cancelled) {
            // 中断 ≠ 成功：告知已中断，保留已灌入的章节
            toast.info('已中断，保留已灌入的章节');
          } else {
            const failed = result?.failed_details ?? [];
            const failedCount = result?.failed_chunks ?? failed.length;
            if (failedCount > 0) {
              const names = failed.map((f) => f.name).filter(Boolean).join('、');
              const firstError = failed[0]?.error;
              toast.warning(
                `同步完成，但 ${failedCount} 段灌入失败`,
                { description: firstError ? `原因：${firstError.slice(0, 120)}` : (names ? `失败章节：${names.slice(0, 100)}` : undefined) },
              );
            } else {
              toast.success('作品记忆同步完成');
            }
          }
          refreshStatus();
          onGraphBuilt?.();
        } else if (task.status === 'failed') {
          stopPoll();
          setBuilding(false);
          toast.error('作品记忆同步失败', { description: task.error || '未知错误' });
        }
      } catch {
        // 单次轮询失败不致命，继续
      }
    }, 1500);
  };

  const stopPoll = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  useEffect(() => () => stopPoll(), []);

  const startBuild = async (kind: BuildKind, parallelBatch?: number, selectedVolumeId?: number | null) => {
    if (building) return;
    if (kind === 'chapter' && !currentChapterId) {
      toast.info('请先打开一个章节');
      return;
    }
    const volumeId = selectedVolumeId ?? currentVolumeId;
    if (kind === 'volume' && !volumeId) {
      toast.info('请先选择要同步的卷');
      return;
    }
    setBuilding(true);
    setBuildProgress(0);
    setBuildMessage('正在提交…');
    try {
      let result: GraphBuildTaskStarted | undefined;
      if (kind === 'chapter' && currentChapterId) {
        result = await buildChapterGraph(storyId, currentChapterId, parallelBatch);
      } else if (kind === 'volume' && volumeId) {
        result = await buildVolumeGraph(storyId, volumeId, parallelBatch);
      } else {
        result = await buildStoryGraph(storyId, parallelBatch);
      }
      if (result?.task_id) {
        pollTask(result.task_id);
      } else if (result?.status === 'conflict') {
        // 防双跑：同作品已有同步任务——接管其进度（后端返回进行中任务 id）
        toast.info(result.message || '该作品已有同步任务正在进行中');
        if (result.task_id) {
          setBuildProgress(0);
          setBuildMessage('正在同步…');
          pollTask(result.task_id);
        } else {
          setBuilding(false);
        }
      } else {
        // 没有 task_id（理论上不会发生，但兜底）
        setBuilding(false);
        toast.success('作品记忆同步已提交');
        setTimeout(refreshStatus, 2000);
        onGraphBuilt?.();
      }
    } catch (err: unknown) {
      setBuilding(false);
      const msg = err instanceof Error ? err.message : String(err);
      toast.error('提交同步失败', { description: msg });
    }
  };

  const handleCancel = async () => {
    try {
      await cancelGraphBuild(storyId);
      toast.info('已请求中断');
    } catch {
      /* ignore */
    }
  };

  // ─── 构建中态 ─────────────────
  if (building) {
    return (
      <div className="rounded-xl border border-emerald-200 bg-emerald-50/60 px-3 py-2.5 mb-3">
        <div className="flex items-center gap-2 mb-1.5">
          <Loader2 size={13} className="animate-spin text-emerald-600" />
          <span className="text-xs font-semibold text-emerald-900">正在同步作品记忆</span>
          <span className="text-[10px] text-emerald-700/70 tabular-nums ml-auto">
            {buildProgress}%
          </span>
          <button
            onClick={handleCancel}
            className="text-[10px] text-emerald-700/70 hover:text-rose-600 transition"
            title="中断同步（已完成的章节会保留）"
          >
            中断
          </button>
        </div>
        <div className="h-1 rounded-full bg-emerald-100 overflow-hidden">
          <div
            className="h-full bg-emerald-500 transition-all"
            style={{ width: `${Math.max(2, buildProgress)}%` }}
          />
        </div>
        {buildMessage && (
          <div className="mt-1 text-[10px] text-emerald-800/70 truncate">{buildMessage}</div>
        )}
      </div>
    );
  }

  // ─── 已构建态 ─────────────────
  const built = status?.built && (status.total_entities ?? 0) > 0;
  if (built) {
    return (
      <div className="rounded-xl border border-stone-200 bg-stone-50/60 px-3 py-2.5 mb-3">
        <div className="flex items-start gap-2">
          <CheckCircle2 size={13} className="text-emerald-600 shrink-0" />
          <div className="min-w-0">
            <div className="text-xs font-medium text-stone-700">作品记忆已同步</div>
            <div className="mt-0.5 text-[10px] text-stone-500">
              {status!.character_count} 角色 / {status!.foreshadowing_count} 伏笔
              {(status!.edge_count ?? 0) > 0 && (
                <span> / {status!.edge_count} 关系</span>
              )}
            </div>
          </div>
        </div>
        <div className="mt-2 flex items-center justify-end gap-1 border-t border-stone-200/70 pt-2">
          {onOpenGraph && (
            <button
              onClick={onOpenGraph}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-stone-600 transition hover:bg-stone-100"
            >
              <Network size={11} /> 关系网络
            </button>
          )}
          <div className="relative">
            <button
              onClick={() => setInfoOpen(true)}
              className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-1 rounded-md text-stone-600 hover:bg-stone-100 transition"
            >
              <RefreshCw size={11} /> 更新 <ChevronDown size={10} />
            </button>
            {infoOpen && (
              <SyncExplainDialog
                currentChapterId={currentChapterId}
                currentVolumeId={currentVolumeId}
                volumes={volumes}
                chaptersCount={chaptersCount}
                parallelBatch={parallelBatch}
                onParallelBatchChange={setParallelBatch}
                onClose={() => setInfoOpen(false)}
                onPick={(kind, pickedParallel, pickedVolumeId) => {
                  setInfoOpen(false);
                  if (kind === 'full') {
                    setConfirmFull(true);
                    pendingParallel.current = pickedParallel;
                  } else {
                    startBuild(kind, pickedParallel, pickedVolumeId);
                  }
                }}
              />
            )}
          </div>
        </div>
        {confirmFull && (
          <ConfirmFullDialog
            chaptersCount={chaptersCount ?? 0}
            onCancel={() => setConfirmFull(false)}
            onConfirm={() => {
              setConfirmFull(false);
              startBuild('full', pendingParallel.current);
            }}
          />
        )}
      </div>
    );
  }

  // ─── 未构建态 ─────────────────
  return (
    <div className="rounded-xl border border-amber-200 bg-amber-50/60 px-3 py-2.5 mb-3">
      <div className="flex items-center gap-2">
        <ShieldCheck size={13} className="text-amber-600 shrink-0" />
        <span className="text-xs font-medium text-amber-900">
          {loadingStatus ? '检查作品记忆…' : '作品记忆待同步'}
        </span>
        <div className="ml-auto relative">
          <button
            onClick={() => setInfoOpen(true)}
            className="inline-flex items-center gap-1 text-[11px] font-medium px-2.5 py-1 rounded-md bg-amber-500 text-white hover:bg-amber-600 transition"
          >
            同步记忆 <ChevronDown size={10} />
          </button>
          {infoOpen && (
            <SyncExplainDialog
              currentChapterId={currentChapterId}
              currentVolumeId={currentVolumeId}
              volumes={volumes}
              chaptersCount={chaptersCount}
              parallelBatch={parallelBatch}
              onParallelBatchChange={setParallelBatch}
              onClose={() => setInfoOpen(false)}
              onPick={(kind, pickedParallel, pickedVolumeId) => {
                setInfoOpen(false);
                if (kind === 'full') {
                  setConfirmFull(true);
                  pendingParallel.current = pickedParallel;
                } else {
                  startBuild(kind, pickedParallel, pickedVolumeId);
                }
              }}
            />
          )}
        </div>
      </div>
      {!loadingStatus && (
        <div className="mt-1 text-[10px] text-amber-800/70 leading-relaxed">
          同步后将整理角色、伏笔、关系与关键事件。
        </div>
      )}
      {confirmFull && (
        <ConfirmFullDialog
          chaptersCount={chaptersCount ?? 0}
          onCancel={() => setConfirmFull(false)}
          onConfirm={() => {
            setConfirmFull(false);
            startBuild('full', pendingParallel.current);
          }}
        />
      )}
    </div>
  );
}

function SyncExplainDialog({
  currentChapterId,
  currentVolumeId,
  volumes,
  chaptersCount,
  parallelBatch,
  onParallelBatchChange,
  onClose,
  onPick,
}: {
  currentChapterId?: number | null;
  currentVolumeId?: number | null;
  volumes: Volume[];
  chaptersCount?: number;
  parallelBatch: number;
  onParallelBatchChange: (value: number) => void;
  onClose: () => void;
  onPick: (kind: BuildKind, parallelBatch?: number, volumeId?: number | null) => void;
}) {
  const [selectedVolumeId, setSelectedVolumeId] = useState<number | null>(
    currentVolumeId ?? volumes[0]?.id ?? null,
  );

  useEffect(() => {
    if (selectedVolumeId && volumes.some((volume) => volume.id === selectedVolumeId)) return;
    setSelectedVolumeId(currentVolumeId ?? volumes[0]?.id ?? null);
  }, [currentVolumeId, volumes, selectedVolumeId]);

  const selectedVolume = volumes.find((volume) => volume.id === selectedVolumeId);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30" onClick={onClose}>
      <div
        className="bg-white rounded-2xl shadow-xl max-w-sm w-full mx-4 p-5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-2 mb-2">
          <ShieldCheck size={18} className="text-amber-500 shrink-0 mt-0.5" />
          <div>
            <div className="text-sm font-bold text-stone-900">同步作品记忆</div>
            <p className="mt-1 text-xs text-stone-600 leading-relaxed">
              同步后，AI 会<b>记住你的角色、伏笔、事件与关系</b>——
              之后在 AI 对话里问"某某角色现在是什么处境"、预测剧情走向时，
              AI 都能基于你的作品作答，而不是泛泛而谈。
            </p>
          </div>
        </div>
        <div className="mt-3 space-y-1.5">
          <ExplainOption
            icon={FileText}
            label="同步当前章节"
            hint="推荐 · 约 3-8 分钟，只同步正在写的这一章"
            disabled={!currentChapterId}
            onClick={() => onPick('chapter', parallelBatch)}
          />
          <ExplainOption
            icon={Layers}
            label="同步选择的卷"
            hint={selectedVolume ? `同步「${selectedVolume.title}」· 按章节数量计算，可能需要较长时间` : '请先选择一个卷'}
            disabled={!selectedVolumeId}
            onClick={() => onPick('volume', parallelBatch, selectedVolumeId)}
          />
          {volumes.length > 0 && (
            <label className="flex items-center justify-between gap-3 rounded-xl border border-stone-100 px-3 py-2">
              <span className="text-xs font-semibold text-stone-700">同步卷</span>
              <select
                value={selectedVolumeId ?? ''}
                onChange={(event) => setSelectedVolumeId(Number(event.target.value) || null)}
                className="h-8 min-w-0 max-w-[190px] rounded-lg border border-stone-200 bg-white px-2 text-xs text-stone-600 outline-none transition focus:border-emerald-500"
                aria-label="选择同步卷"
              >
                {volumes.map((volume) => (
                  <option key={volume.id} value={volume.id}>
                    第{volume.volume_number}卷 · {volume.title}
                  </option>
                ))}
              </select>
            </label>
          )}
          <div className="my-1 h-px bg-stone-100" />
          <ExplainOption
            icon={BookOpen}
            label="同步整部作品"
            hint="首次使用选这个 · 章节多会比较慢"
            danger
            onClick={() => onPick('full', parallelBatch)}
          />
          <div className="flex items-center justify-between gap-3 rounded-xl border border-stone-100 px-3 py-2">
            <div className="min-w-0">
              <div className="text-xs font-semibold text-stone-700">并行章节数</div>
              <div className="text-[10px] text-stone-400 leading-snug">
                1 最能保持前后章节上下文；越高越快，但更易触发限流（429）。
              </div>
            </div>
            <select
              value={parallelBatch}
              onChange={(e) => onParallelBatchChange(Number(e.target.value))}
              className="h-8 shrink-0 rounded-lg border border-stone-200 bg-white px-2 text-xs text-stone-600 outline-none transition focus:border-emerald-500"
              aria-label="并行章节数"
            >
              <option value={1}>1（默认/最稳）</option>
              <option value={2}>2</option>
              <option value={3}>3（较快）</option>
              <option value={5}>5（较快）</option>
              <option value={8}>8（最快）</option>
            </select>
          </div>
          {chaptersCount ? (
            <div className="flex items-center gap-1.5 rounded-xl bg-stone-50 px-3 py-2 text-[10px] text-stone-500">
              <span className="font-medium text-stone-600">
                共 {chaptersCount} 章，整部正文都会参与同步
              </span>
              <span>· 长章节会按句子边界分段</span>
            </div>
          ) : null}
        </div>
        <div className="mt-4 flex justify-end">
          <button
            onClick={onClose}
            className="px-3 py-1.5 rounded-lg text-xs font-medium text-stone-500 hover:bg-stone-100 transition"
          >
            取消
          </button>
        </div>
      </div>
    </div>
  );
}

function ExplainOption({
  icon: Icon,
  label,
  hint,
  disabled,
  danger,
  onClick,
}: {
  icon: React.ComponentType<{ size?: number; className?: string }>;
  label: string;
  hint?: string;
  disabled?: boolean;
  danger?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`w-full text-left px-3 py-2 flex items-start gap-2 rounded-xl border transition ${
        disabled
          ? 'opacity-40 cursor-not-allowed border-stone-100'
          : danger
            ? 'border-amber-100 hover:border-amber-300 hover:bg-amber-50/60'
            : 'border-stone-100 hover:border-emerald-300 hover:bg-emerald-50/60'
      }`}
    >
      <Icon size={14} className={`mt-0.5 ${danger ? 'text-amber-500' : 'text-emerald-500'}`} />
      <div className="flex-1 min-w-0">
        <div className={`text-xs font-semibold ${danger ? 'text-amber-700' : 'text-stone-700'}`}>
          {label}
        </div>
        {hint && <div className="text-[10px] text-stone-400 mt-0.5 leading-relaxed">{hint}</div>}
      </div>
    </button>
  );
}

function ConfirmFullDialog({
  chaptersCount,
  onCancel,
  onConfirm,
}: {
  chaptersCount: number;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
      <div className="bg-white rounded-2xl shadow-xl max-w-sm w-full mx-4 p-5">
        <div className="flex items-start gap-2 mb-3">
          <AlertTriangle size={18} className="text-amber-500 shrink-0 mt-0.5" />
          <div>
            <div className="text-sm font-bold text-stone-900">确认同步整部作品？</div>
            <p className="mt-1 text-xs text-stone-600 leading-relaxed">
              这部作品有 <b>{chaptersCount}</b> 章。完整同步会按全部正文分段处理，并占用模型额度。
            </p>
            <p className="mt-1.5 text-xs text-stone-500 leading-relaxed">
              建议先用「同步当前章节」确认效果，再决定是否同步整部作品。
              <br />
              每个章节会在句子边界切成约 4,000 字的小段；不会跳过中间章节。
            </p>
          </div>
        </div>
        <div className="flex gap-2 justify-end">
          <button
            onClick={onCancel}
            className="px-3 py-1.5 rounded-lg text-xs font-medium text-stone-600 hover:bg-stone-100 transition"
          >
            取消
          </button>
          <button
            onClick={onConfirm}
            className="px-3 py-1.5 rounded-lg text-xs font-medium bg-amber-500 text-white hover:bg-amber-600 transition"
          >
            确认同步
          </button>
        </div>
      </div>
    </div>
  );
}
