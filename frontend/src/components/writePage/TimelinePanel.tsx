/**
 * 时间线面板。
 * 从章节内容中提取时间线事件，展示为垂直时间轴。
 */
import { useCallback, useState } from 'react';
import {
  AlertCircle,
  Clock,
  Loader2,
  MapPin,
  RefreshCw,
  Users,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  analyzeTimeline,
  type TimelineEvent,
  type TimelineResponse,
} from '../../api';

interface Props {
  storyId: number;
}

export default function TimelinePanel({ storyId }: Props) {
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<TimelineResponse | null>(null);

  const handleAnalyze = useCallback(async () => {
    setLoading(true);
    try {
      const result = await analyzeTimeline(storyId);
      setData(result);
      if (result.events.length === 0) {
        toast.info('未识别到时间线事件，可能章节内容较少或缺乏时间线索');
      } else {
        toast.success(`已提取 ${result.events.length} 个时间线事件`);
      }
    } catch (err: unknown) {
      toast.error('时间线分析失败', {
        description: err instanceof Error ? err.message : '未知错误',
      });
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  if (!data && !loading) {
    return (
      <div className="flex flex-col h-full">
        <div className="px-4 pt-1 pb-3 border-b border-stone-100 shrink-0">
          <span className="text-xs font-semibold text-stone-500 uppercase tracking-wider">
            时间线分析
          </span>
        </div>
        <div className="flex-1 flex flex-col items-center justify-center px-6 text-center">
          <Clock size={32} className="text-emerald-300 mb-4" />
          <p className="text-xs text-stone-500 leading-relaxed mb-4">
            从章节内容中自动提取时间节点<br />
            按故事时间顺序排列，梳理剧情脉络
          </p>
          <button
            onClick={handleAnalyze}
            className="h-9 px-5 rounded-lg bg-emerald-600 text-white text-xs font-medium hover:bg-emerald-700 transition flex items-center gap-1.5"
          >
            <RefreshCw size={12} />
            开始分析
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full">
      <div className="px-4 pt-1 pb-3 border-b border-stone-100 shrink-0 flex items-center justify-between">
        <span className="text-xs font-semibold text-stone-500 uppercase tracking-wider">
          时间线分析
        </span>
        <button
          onClick={handleAnalyze}
          disabled={loading}
          className="text-[10px] text-emerald-600 hover:text-emerald-800 font-medium transition disabled:opacity-50"
        >
          {loading ? '分析中...' : '重新分析'}
        </button>
      </div>

      <div className="flex-1 overflow-y-auto px-4 py-3">
        {loading && !data ? (
          <div className="flex flex-col items-center justify-center py-12 text-stone-400">
            <Loader2 size={24} className="animate-spin mb-3" />
            <span className="text-xs">正在分析章节内容...</span>
          </div>
        ) : data ? (
          <>
            {/* 时间跨度概览 */}
            {data.time_span && (
              <div className="mb-4 px-3 py-2 rounded-lg bg-emerald-50 flex items-center gap-2">
                <MapPin size={13} className="text-emerald-600 shrink-0" />
                <span className="text-[11px] text-emerald-800">
                  时间跨度：{data.time_span}
                </span>
              </div>
            )}

            {/* 时间轴 */}
            {data.events.length > 0 ? (
              <div className="relative pl-6">
                {/* 垂直线 */}
                <div className="absolute left-[7px] top-2 bottom-2 w-px bg-emerald-200" />

                {data.events.map((event, i) => (
                  <TimelineEventCard key={event.id} event={event} isLast={i === data.events.length - 1} />
                ))}
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center py-8 text-center">
                <AlertCircle size={20} className="text-stone-300 mb-2" />
                <p className="text-xs text-stone-400">未识别到时间线事件</p>
              </div>
            )}
          </>
        ) : null}
      </div>
    </div>
  );
}

function TimelineEventCard({ event, isLast }: { event: TimelineEvent; isLast: boolean }) {
  return (
    <div className={`relative pb-4 ${isLast ? '' : ''}`}>
      {/* 节点圆点 */}
      <div className="absolute -left-6 top-1 w-[14px] h-[14px] rounded-full border-2 border-emerald-400 bg-white z-10 flex items-center justify-center">
        <div className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
      </div>

      <div className="rounded-xl border border-stone-200 p-3 bg-white">
        {/* 时间标签 + 章节标记 */}
        <div className="flex items-center gap-2 mb-1.5">
          <span className="text-[11px] font-semibold text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded-full">
            {event.time_label}
          </span>
          <span className="text-[9px] text-stone-400">
            第{event.chapter_index + 1}章
          </span>
        </div>

        {/* 事件描述 */}
        <p className="text-xs text-stone-700 leading-relaxed">{event.description}</p>

        {/* 涉及角色 */}
        {event.characters.length > 0 && (
          <div className="mt-2 flex items-center gap-1 flex-wrap">
            <Users size={10} className="text-stone-400 shrink-0" />
            {event.characters.map((name) => (
              <span key={name} className="text-[9px] text-stone-500 bg-stone-100 px-1.5 py-0.5 rounded">
                {name}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
