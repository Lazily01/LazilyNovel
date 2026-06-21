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
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  buildChapterGraph,
  buildStoryGraph,
  buildVolumeGraph,
  cancelGraphBuild,
  getGraphStatus,
  getTaskStatus,
  type GraphStatus,
} from '../../lib/api/stories';

interface Props {
  storyId: number;
  /** 当前章节 id（用于"构建当前章节"）；为 null 时该选项禁用 */
  currentChapterId?: number | null;
  /** 当前卷 id（用于"构建当前卷"）；为 null 时该选项禁用 */
  currentVolumeId?: number | null;
  /** 当前章节总数（用于全量构建的风险提示估算） */
  chaptersCount?: number;
  /** 图谱构建完成后回调（让设定面板刷新实体） */
  onGraphBuilt?: () => void;
}

type BuildKind = 'chapter' | 'volume' | 'full';

export default function GraphStatusBar({
  storyId,
  currentChapterId,
  currentVolumeId,
  chaptersCount,
  onGraphBuilt,
}: Props) {
  const [status, setStatus] = useState<GraphStatus | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(true);
  const [building, setBuilding] = useState(false);
  const [buildProgress, setBuildProgress] = useState<number>(0);
  const [buildMessage, setBuildMessage] = useState<string>('');
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmFull, setConfirmFull] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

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
  }, [storyId]); // eslint-disable-line react-hooks/exhaustive-deps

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
          toast.success('图谱构建完成');
          refreshStatus();
          onGraphBuilt?.();
        } else if (task.status === 'failed') {
          stopPoll();
          setBuilding(false);
          toast.error('图谱构建失败', { description: task.error || '未知错误' });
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

  const startBuild = async (kind: BuildKind) => {
    if (building) return;
    setMenuOpen(false);
    if (kind === 'chapter' && !currentChapterId) {
      toast.info('请先打开一个章节');
      return;
    }
    if (kind === 'volume' && !currentVolumeId) {
      toast.info('当前章节不属于任何卷');
      return;
    }
    setBuilding(true);
    setBuildProgress(0);
    setBuildMessage('正在提交…');
    try {
      let result: { task_id?: string } | undefined;
      if (kind === 'chapter' && currentChapterId) {
        result = await buildChapterGraph(storyId, currentChapterId);
      } else if (kind === 'volume' && currentVolumeId) {
        result = await buildVolumeGraph(storyId, currentVolumeId);
      } else {
        result = await buildStoryGraph(storyId);
      }
      if (result?.task_id) {
        pollTask(result.task_id);
      } else {
        // 没有 task_id（理论上不会发生，但兜底）
        setBuilding(false);
        toast.success('图谱构建已提交');
        setTimeout(refreshStatus, 2000);
        onGraphBuilt?.();
      }
    } catch (err: unknown) {
      setBuilding(false);
      const msg = err instanceof Error ? err.message : String(err);
      toast.error('提交构建失败', { description: msg });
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
          <span className="text-xs font-semibold text-emerald-900">正在构建图谱</span>
          <span className="text-[10px] text-emerald-700/70 tabular-nums ml-auto">
            {buildProgress}%
          </span>
          <button
            onClick={handleCancel}
            className="text-[10px] text-emerald-700/70 hover:text-rose-600 transition"
            title="中断构建（已灌入的章节会保留）"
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
        <div className="flex items-center gap-2">
          <CheckCircle2 size={13} className="text-emerald-600 shrink-0" />
          <span className="text-xs font-medium text-stone-700">
            图谱已构建
          </span>
          <span className="text-[10px] text-stone-500">
            · {status!.character_count} 角色 / {status!.foreshadowing_count} 伏笔
          </span>
          <div className="ml-auto relative">
            <button
              onClick={() => setMenuOpen((v) => !v)}
              className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-1 rounded-md text-stone-600 hover:bg-stone-100 transition"
            >
              <RefreshCw size={11} /> 更新 <ChevronDown size={10} />
            </button>
            {menuOpen && (
              <BuildMenu
                currentChapterId={currentChapterId}
                currentVolumeId={currentVolumeId}
                onClose={() => setMenuOpen(false)}
                onPick={startBuild}
              />
            )}
          </div>
        </div>
      </div>
    );
  }

  // ─── 未构建态 ─────────────────
  return (
    <div className="rounded-xl border border-amber-200 bg-amber-50/60 px-3 py-2.5 mb-3">
      <div className="flex items-center gap-2">
        <ShieldCheck size={13} className="text-amber-600 shrink-0" />
        <span className="text-xs font-medium text-amber-900">
          {loadingStatus ? '检查图谱状态…' : '图谱未构建'}
        </span>
        <div className="ml-auto relative">
          <button
            onClick={() => setMenuOpen((v) => !v)}
            className="inline-flex items-center gap-1 text-[11px] font-medium px-2.5 py-1 rounded-md bg-amber-500 text-white hover:bg-amber-600 transition"
          >
            构建图谱 <ChevronDown size={10} />
          </button>
          {menuOpen && (
            <BuildMenu
              currentChapterId={currentChapterId}
              currentVolumeId={currentVolumeId}
              onClose={() => setMenuOpen(false)}
              onPick={(kind) => {
                if (kind === 'full') {
                  setMenuOpen(false);
                  setConfirmFull(true);
                } else {
                  startBuild(kind);
                }
              }}
            />
          )}
        </div>
      </div>
      {!loadingStatus && (
        <div className="mt-1 text-[10px] text-amber-800/70 leading-relaxed">
          AI 会从你的正文里识别角色、伏笔、关系，让一致性检查 / 走向预测能工作。
        </div>
      )}
      {confirmFull && (
        <ConfirmFullDialog
          chaptersCount={chaptersCount ?? 0}
          onCancel={() => setConfirmFull(false)}
          onConfirm={() => {
            setConfirmFull(false);
            startBuild('full');
          }}
        />
      )}
    </div>
  );
}

function BuildMenu({
  currentChapterId,
  currentVolumeId,
  onClose,
  onPick,
}: {
  currentChapterId?: number | null;
  currentVolumeId?: number | null;
  onClose: () => void;
  onPick: (kind: BuildKind) => void;
}) {
  return (
    <>
      {/* 点外部关闭 */}
      <div className="fixed inset-0 z-30" onClick={onClose} />
      <div className="absolute right-0 top-full mt-1 z-40 w-44 rounded-lg border border-stone-200 bg-white shadow-lg py-1">
        <MenuItem
          icon={FileText}
          label="构建当前章节"
          hint="推荐 · 约 10-30 秒"
          disabled={!currentChapterId}
          onClick={() => onPick('chapter')}
        />
        <MenuItem
          icon={Layers}
          label="构建当前卷"
          hint="复盘一卷时用"
          disabled={!currentVolumeId}
          onClick={() => onPick('volume')}
        />
        <div className="my-1 h-px bg-stone-100" />
        <MenuItem
          icon={BookOpen}
          label="全量构建"
          hint="⚠️ 章节多会很慢"
          danger
          onClick={() => onPick('full')}
        />
      </div>
    </>
  );
}

function MenuItem({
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
      className={`w-full text-left px-3 py-1.5 flex items-start gap-2 transition ${
        disabled
          ? 'opacity-40 cursor-not-allowed'
          : danger
            ? 'hover:bg-rose-50'
            : 'hover:bg-stone-50'
      }`}
    >
      <Icon size={13} className={`mt-0.5 ${danger ? 'text-rose-500' : 'text-stone-500'}`} />
      <div className="flex-1 min-w-0">
        <div className={`text-xs font-medium ${danger ? 'text-rose-700' : 'text-stone-700'}`}>
          {label}
        </div>
        {hint && <div className="text-[10px] text-stone-400 mt-0.5">{hint}</div>}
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
  // 粗略估算：每章约 20-40 秒，每章约 2-4k token
  const estMinutes = Math.max(1, Math.round((chaptersCount * 30) / 60));
  const estTokens = chaptersCount * 3000;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
      <div className="bg-white rounded-2xl shadow-xl max-w-sm w-full mx-4 p-5">
        <div className="flex items-start gap-2 mb-3">
          <AlertTriangle size={18} className="text-amber-500 shrink-0 mt-0.5" />
          <div>
            <div className="text-sm font-bold text-stone-900">确认全量构建？</div>
            <p className="mt-1 text-xs text-stone-600 leading-relaxed">
              你这个故事有 <b>{chaptersCount}</b> 章。全量构建预计需要约{' '}
              <b>{estMinutes} 分钟</b>，消耗约 <b>{(estTokens / 1000).toFixed(0)}k token</b>。
            </p>
            <p className="mt-1.5 text-xs text-stone-500 leading-relaxed">
              建议先用「构建当前章节」试一小段，确认效果再决定要不要全量。
              <br />
              超过 200k 字的章节会被自动截断（前面的优先）。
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
            确认全量构建
          </button>
        </div>
      </div>
    </div>
  );
}
