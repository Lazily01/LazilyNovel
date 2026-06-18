/**
 * 首页顶栏：问候语 + 字数统计 + 导入入口。
 */
import { useMemo } from 'react';
import { Loader2, Upload } from 'lucide-react';

interface Props {
  totalChars: number;
  todayChars: number;
  onImport: () => void;
  importing: boolean;
}

export function HomeTopBar({ totalChars, todayChars, onImport, importing }: Props) {
  const greeting = useMemo(() => {
    const h = new Date().getHours();
    if (h < 6) return '夜深了';
    if (h < 12) return '早上好';
    if (h < 18) return '下午好';
    return '晚上好';
  }, []);

  return (
    <header className="h-16 border-b border-stone-100 px-6 flex items-center justify-between shrink-0">
      <div>
        <h1 className="text-base font-bold text-stone-900">
          {greeting}，作者 <span className="text-emerald-600">·</span>{' '}
          <span className="text-sm font-normal text-stone-500">
            今日已写 <span className="text-stone-900 font-bold tabular-nums">{todayChars.toLocaleString()}</span> 字
          </span>
        </h1>
        <div className="text-[11px] text-stone-400 mt-0.5">
          累计 {totalChars.toLocaleString()} 字 · 继续保持
        </div>
      </div>
      <div className="flex items-center gap-2">
        <button
          onClick={onImport}
          disabled={importing}
          className="ghost-button inline-flex items-center gap-1.5 px-3 py-2 text-xs disabled:opacity-40"
        >
          {importing ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />}
          导入作品
        </button>
      </div>
    </header>
  );
}
