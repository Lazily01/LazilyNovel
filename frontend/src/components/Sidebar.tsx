import { FlaskConical, Globe, KeyRound, LayoutDashboard, PenLine, TrendingUp } from 'lucide-react';

// 全局侧边栏导航：所有页面共用同一份配置。
export type SidebarKey = 'home' | 'write' | 'market' | 'world' | 'lab';

interface SidebarItem {
  key: SidebarKey;
  label: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  disabled?: boolean;
}

const SIDEBAR_ITEMS: SidebarItem[] = [
  { key: 'home', label: '工作台', icon: LayoutDashboard },
  { key: 'write', label: '写作', icon: PenLine },
  { key: 'market', label: '市场扫榜', icon: TrendingUp },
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
      <aside className="hidden md:flex w-52 shrink-0 rounded-xl bg-[#f8f6f1] border border-[#e4dfd5] shadow-sm flex-col overflow-hidden select-none">
        {/* 顶部官方 Logo */}
        <button
          onClick={() => onChange('home')}
          title="回到工作台"
          className="px-4 pt-5 pb-3 flex items-center shrink-0 w-full text-left hover:opacity-85 transition-opacity"
        >
          <img
            src="/assets/wordmark.png"
            alt="懒人写作"
            className="w-38 h-auto object-contain"
          />
        </button>

        {/* 导航菜单 */}
        <div className="flex-1 px-3 py-2 flex flex-col">
          <p className="px-2 pb-2 text-[11px] text-[#746c63] tracking-wider font-medium">我的创作空间</p>
          <nav className="space-y-1">
            {SIDEBAR_ITEMS.map((item) => {
              const Icon = item.icon;
              const isActive = item.key === visibleActive;
              return (
                <button
                  key={item.key}
                  onClick={() => !item.disabled && onChange(item.key)}
                  disabled={item.disabled}
                  className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-[13px] transition-colors ${
                    isActive
                      ? 'bg-[#eee6db] text-[#725039] font-semibold shadow-xs'
                      : item.disabled
                        ? 'text-[#a49a8b] cursor-not-allowed'
                        : 'text-[#6e665d] hover:bg-[#eee8df] hover:text-[#342f29]'
                  }`}
                >
                  <Icon size={16} className={`shrink-0 ${isActive ? 'stroke-[#725039]' : 'stroke-current'}`} />
                  <span className="shrink-0 whitespace-nowrap" translate="no">{item.label}</span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* 底部副笔卡与模型设置 */}
        <div className="mt-auto px-3 pb-3 flex flex-col gap-1">
          <div className="px-2 py-3 text-center border-t border-[#e4dfd5]">
            <img
              src="/assets/panda-writing.png"
              alt="趴在电脑前的熊猫副笔"
              className="w-28 h-auto max-h-14 object-contain mx-auto"
            />
            <p className="text-[11px] text-[#6e665d] mt-1.5 font-normal">你管故事，细节我来记。</p>
          </div>

          <button
            onClick={onOpenApiKey}
            className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-xs text-[#6e665d] hover:bg-[#eee8df] hover:text-[#342f29] transition"
          >
            <KeyRound size={15} />
            模型设置
          </button>
        </div>
      </aside>

      {/* 移动端底部导航 */}
      <nav className="md:hidden h-14 shrink-0 rounded-xl bg-[#f8f6f1] border border-[#e4dfd5] shadow-sm grid grid-cols-6 overflow-hidden">
        {SIDEBAR_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = item.key === visibleActive;
          return (
            <button
              key={item.key}
              onClick={() => onChange(item.key)}
              className={`flex flex-col items-center justify-center gap-0.5 text-[10px] transition ${
                isActive ? 'text-[#725039] bg-[#eee6db] font-semibold' : 'text-[#6e665d]'
              }`}
            >
              <Icon size={16} />
              {item.label}
            </button>
          );
        })}
        <button
          onClick={onOpenApiKey}
          className="flex flex-col items-center justify-center gap-0.5 text-[10px] text-[#6e665d] hover:text-[#342f29] transition"
        >
          <KeyRound size={16} />
          设置
        </button>
      </nav>
    </>
  );
}
