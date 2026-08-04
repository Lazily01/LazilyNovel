/**
 * 首页顶栏：问候语 + 字数统计 + 导入入口。
 */
import { useMemo } from 'react';
import { ArchiveRestore, Loader2, Upload } from 'lucide-react';

interface Props {
  totalChars: number;
  todayChars: number;
  onImportNovel: () => void;
  onRestoreBackup: () => void;
  restoringBackup: boolean;
}

export function HomeTopBar({
  totalChars,
  todayChars,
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
    <header className="min-h-16 border-b border-stone-100 px-4 sm:px-6 py-3 flex items-center justify-between gap-3 shrink-0">
      <div className="min-w-0">
        <h1 className="text-sm sm:text-base font-bold text-stone-900 truncate">
          {greeting}，作者 <span className="text-emerald-600">·</span>{' '}
          <span className="text-sm font-normal text-stone-500">
            今日已写 <span className="text-stone-900 font-bold tabular-nums">{todayChars.toLocaleString()}</span> 字
          </span>
        </h1>
        <div className="text-[11px] text-stone-400 mt-0.5">
          累计 {totalChars.toLocaleString()} 字 · 继续保持
        </div>
      </div>
      <div className="flex items-center gap-1.5 shrink-0">
        <button
          onClick={onImportNovel}
          className="brand-button inline-flex items-center gap-1.5 px-3 py-2 text-xs"
        >
          <Upload size={13} />
          导入长篇
        </button>
        <button
          onClick={onRestoreBackup}
          disabled={restoringBackup}
          className="ghost-button w-8 h-8 inline-flex items-center justify-center text-stone-500 disabled:opacity-40"
          title="恢复备份包"
        >
          {restoringBackup ? <Loader2 size={13} className="animate-spin" /> : <ArchiveRestore size={14} />}
        </button>
      </div>
    </header>
  );
}
