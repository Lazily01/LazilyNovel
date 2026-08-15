import { Feather, FlaskConical, Globe, KeyRound, LayoutDashboard, PenLine, TrendingUp } from 'lucide-react';

// 全局侧边栏导航：所有页面共用同一份配置。
export type SidebarKey = 'home' | 'novel' | 'short' | 'market' | 'world' | 'lab';

interface SidebarItem {
  key: SidebarKey;
  label: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  badge?: string;
  disabled?: boolean;
}

const SIDEBAR_ITEMS: SidebarItem[] = [
  { key: 'home', label: '工作台', icon: LayoutDashboard },
  { key: 'novel', label: '长篇写作', icon: PenLine },
  { key: 'short', label: '短篇写作', icon: Feather },
  { key: 'market', label: '市场扫榜', icon: TrendingUp, badge: '新' },
  { key: 'world', label: '世界观', icon: Globe },
  { key: 'lab', label: '实验室', icon: FlaskConical },
];

interface SidebarProps {
  active: SidebarKey;
  onChange: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
}

export default function Sidebar({ active, onChange, onOpenApiKey }: SidebarProps) {
  const visibleActive = active;

  return (
    <>
      <aside className="hidden md:flex w-56 shrink-0 rounded-xl bg-white border border-stone-200/80 shadow-sm flex-col overflow-hidden">
        <div className="h-16 px-4 border-b border-stone-100 flex items-center shrink-0">
          <div className="flex items-center gap-2 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-emerald-500 flex items-center justify-center text-white font-black shrink-0">
              L
            </div>
            <div className="min-w-0">
              <div className="font-display text-sm font-bold text-stone-900 truncate">LazilyNovel</div>
              <div className="text-[11px] text-stone-500 truncate">长篇小说记忆助手</div>
            </div>
          </div>
        </div>

        <nav className="flex-1 px-2.5 py-4 space-y-0.5">
          {SIDEBAR_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = item.key === visibleActive;
            return (
              <button
                key={item.key}
                onClick={() => !item.disabled && onChange(item.key)}
                disabled={item.disabled}
                className={`w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg text-sm transition-all ${
                  isActive
                    ? 'bg-emerald-50 text-emerald-700 font-semibold'
                    : item.disabled
                      ? 'text-stone-400 cursor-not-allowed'
                      : 'text-stone-600 hover:bg-stone-50 hover:text-stone-900'
                }`}
              >
                <span className="flex items-center gap-2.5 min-w-0">
                  <Icon size={16} className="shrink-0" />
                  <span className="truncate">{item.label}</span>
                </span>
                {item.badge && (
                  <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-stone-100 text-stone-500 font-medium shrink-0">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="px-3 py-3 border-t border-stone-100">
          <button
            onClick={onOpenApiKey}
            className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-xs text-stone-500 hover:bg-stone-50 hover:text-stone-900 transition"
          >
            <KeyRound size={14} />
            模型设置
          </button>
        </div>
      </aside>

      <nav className="md:hidden h-14 shrink-0 rounded-xl bg-white border border-stone-200/80 shadow-sm grid grid-cols-7 overflow-hidden">
        {SIDEBAR_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = item.key === visibleActive;
          return (
            <button
              key={item.key}
              onClick={() => onChange(item.key)}
              className={`flex flex-col items-center justify-center gap-0.5 text-[10px] transition ${
                isActive ? 'text-emerald-700 bg-emerald-50' : 'text-stone-500'
              }`}
            >
              <Icon size={16} />
              {item.label}
            </button>
          );
        })}
        <button
          onClick={onOpenApiKey}
          className="flex flex-col items-center justify-center gap-0.5 text-[10px] text-stone-500 transition"
        >
          <KeyRound size={16} />
          设置
        </button>
      </nav>
    </>
  );
}
