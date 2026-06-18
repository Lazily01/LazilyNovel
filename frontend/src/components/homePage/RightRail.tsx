/**
 * 首页右侧栏：聚合公告 / 写作技巧 / 更新日志三个 Section。
 */
import { Activity, ArrowRight, Lightbulb, Megaphone } from 'lucide-react';
import type { AnnouncementsPayload } from '../../api';

interface RightRailProps {
  data: AnnouncementsPayload | null;
  loading: boolean;
}

export function RightRail({ data, loading }: RightRailProps) {
  return (
    <aside className="hidden lg:flex w-72 shrink-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm flex-col overflow-hidden">
      <div className="h-16 px-4 border-b border-stone-100 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-2">
          <Megaphone size={14} className="text-stone-500" />
          <span className="text-sm font-semibold text-stone-900">最新动态</span>
        </div>
        <span className="text-[11px] text-stone-400">每日更新</span>
      </div>
      <div className="flex-1 overflow-y-auto flex flex-col gap-4 p-4">
        <Section icon={Megaphone} title="平台公告" loading={loading}>
          {data?.notices.map((item) => (
            <a
              key={item.id}
              className="block group cursor-pointer"
              onClick={(e) => e.preventDefault()}
              href="#"
            >
              <div className="flex items-start gap-2">
                <span className="mt-1.5 w-1.5 h-1.5 rounded-full bg-emerald-500 shrink-0" />
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-stone-800 group-hover:text-emerald-600 transition line-clamp-1">
                    {item.title}
                  </div>
                  {item.summary && (
                    <div className="mt-0.5 text-xs text-stone-500 line-clamp-2 leading-relaxed">{item.summary}</div>
                  )}
                  <div className="mt-1 text-[10px] text-stone-400">{item.date}</div>
                </div>
              </div>
            </a>
          ))}
        </Section>

        <Section icon={Lightbulb} title="写作技巧" loading={loading}>
          {data?.tips.map((tip) => (
            <a
              key={tip.id}
              className="flex items-center justify-between gap-2 group cursor-pointer"
              onClick={(e) => e.preventDefault()}
              href="#"
            >
              <span className="text-sm text-stone-700 group-hover:text-emerald-600 transition truncate">
                {tip.title}
              </span>
              <ArrowRight size={12} className="text-stone-300 group-hover:text-emerald-500 shrink-0" />
            </a>
          ))}
        </Section>

        <Section icon={Activity} title="更新日志" loading={loading}>
          {data?.changelog.map((log) => (
            <div key={log.id}>
              <div className="text-sm text-stone-700 truncate">{log.title}</div>
              <div className="mt-0.5 text-[10px] text-stone-400">{log.date}</div>
            </div>
          ))}
        </Section>
      </div>
    </aside>
  );
}

function Section({
  icon: Icon,
  title,
  children,
  loading,
}: {
  icon: React.ComponentType<{ size?: number; className?: string }>;
  title: string;
  children?: React.ReactNode;
  loading?: boolean;
}) {
  return (
    <section>
      <div className="flex items-center gap-1.5 mb-2.5 px-1">
        <Icon size={13} className="text-stone-500" />
        <span className="text-xs font-bold text-stone-700">{title}</span>
      </div>
      <div className="rounded-xl bg-stone-50 px-4 py-3 space-y-3">
        {loading ? (
          <div className="text-xs text-stone-400 py-2">加载中…</div>
        ) : (
          children ?? <div className="text-xs text-stone-400 py-2">暂无内容</div>
        )}
      </div>
    </section>
  );
}
