/**
 * 首页顶栏：问候语 + 字数统计 + 导入入口。
 */
import { useMemo } from 'react';
import { ArchiveRestore, Loader2, Plus, Upload } from 'lucide-react';

interface Props {
  totalChars: number;
  todayChars: number;
  onCreateStory?: () => void;
  onImportNovel: () => void;
  onRestoreBackup: () => void;
  restoringBackup: boolean;
}

export function HomeTopBar({
  totalChars,
  todayChars,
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

  return (
    <header className="min-h-[72px] border-b border-stone-100 px-4 sm:px-7 py-3.5 flex items-center justify-between gap-4 shrink-0">
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className="w-2 h-2 rounded-full bg-emerald-500 shadow-[0_0_0_4px_rgba(16,185,129,0.12)]" />
          <h1 className="text-sm sm:text-base font-bold text-stone-900 truncate">{greeting}，作者</h1>
        </div>
        <div className="text-[11px] sm:text-xs text-stone-500 mt-1 truncate">
          今天写了 <span className="text-stone-900 font-bold tabular-nums">{todayChars.toLocaleString()}</span> 字
          <span className="mx-1.5 text-stone-300">·</span>
          累计 <span className="text-stone-700 font-medium tabular-nums">{totalChars.toLocaleString()}</span> 字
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
