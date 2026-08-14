/**
 * 首页顶栏：问候语 + 今日写作进度 + 快捷动作（新建/导入/恢复备份）。
 *
 * 企业级布局：左侧为问候与今日进度（信息区），右侧为动作区（操作区），
 * 中间用柔和的进度条把「今日目标」可视化，而不是只给一个数字。
 */
import { useMemo } from 'react';
import { ArchiveRestore, Loader2, Plus, Upload } from 'lucide-react';

interface Props {
  totalChars: number;
  todayChars: number;
  dailyGoal: number;
  onCreateStory?: () => void;
  onImportNovel: () => void;
  onRestoreBackup: () => void;
  restoringBackup: boolean;
}

export function HomeTopBar({
  totalChars,
  todayChars,
  dailyGoal,
  onCreateStory,
  onImportNovel,
  onRestoreBackup,
  restoringBackup,
}: Props) {
  const greeting = useMemo(() => {
    const h = new Date().getHours();
    if (h < 6) return '夜深了';
    if (h < 12) return '早上好';
    if (h < 18) return '下午好';
    return '晚上好';
  }, []);

  const progress = dailyGoal > 0 ? Math.min(todayChars / dailyGoal, 1) : 0;

  return (
    <header className="min-h-[76px] border-b border-stone-100 px-4 sm:px-7 py-3.5 flex items-center justify-between gap-4 shrink-0">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2.5">
          <span className="w-2 h-2 rounded-full bg-emerald-500 shadow-[0_0_0_4px_rgba(16,185,129,0.12)]" />
          <h1 className="font-display text-sm sm:text-base font-bold text-stone-900 truncate">{greeting}，作者</h1>
        </div>
        <div className="mt-1.5 flex items-center gap-3 max-w-md">
          <span className="shrink-0 text-[11px] sm:text-xs text-stone-500 truncate">
            今日 <span className="text-stone-900 font-bold tabular-nums">{todayChars.toLocaleString()}</span>
            <span className="text-stone-400"> / {dailyGoal.toLocaleString()} 字</span>
          </span>
          <div className="h-1.5 flex-1 min-w-16 rounded-full bg-stone-100 overflow-hidden">
            <div
              className="h-full rounded-full bg-emerald-500 transition-all duration-500"
              style={{ width: `${Math.round(progress * 100)}%` }}
            />
          </div>
          <span className="shrink-0 hidden sm:inline text-[11px] text-stone-400 tabular-nums">
            累计 {totalChars.toLocaleString()} 字
          </span>
        </div>
      </div>
      <div className="flex items-center gap-1.5 shrink-0">
        {onCreateStory && (
          <button
            onClick={onCreateStory}
            className="brand-button inline-flex items-center gap-1.5 px-3 sm:px-3.5 py-2 text-xs"
          >
            <Plus size={13} />
            <span>新建作品</span>
          </button>
        )}
        <button
          onClick={onImportNovel}
          aria-label="导入长篇"
          className="ghost-button inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-2 text-xs"
        >
          <Upload size={13} />
          <span className="hidden sm:inline">导入长篇</span>
          <span className="sm:hidden">导入</span>
        </button>
        <button
          onClick={onRestoreBackup}
          disabled={restoringBackup}
          className="ghost-button w-8 h-8 inline-flex items-center justify-center text-stone-500 disabled:opacity-40"
          title="恢复备份包"
          aria-label="恢复备份包"
        >
          {restoringBackup ? <Loader2 size={13} className="animate-spin" /> : <ArchiveRestore size={14} />}
        </button>
      </div>
    </header>
  );
}
