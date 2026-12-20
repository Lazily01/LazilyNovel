import { FlaskConical, Globe, KeyRound, LayoutDashboard, Palette, PenLine, TrendingUp } from 'lucide-react';
import { SKIN_OPTIONS, type Skin } from '../useSkin';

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
  skin?: Skin;
  onSkinChange?: (skin: Skin) => void;
}

export default function Sidebar({ active, onChange, onOpenApiKey, skin, onSkinChange }: SidebarProps) {
  const visibleActive = active;

  return (
    <>
      <aside className="flex w-52 shrink-0 rounded-xl bg-[var(--c-sidebar)] border border-[var(--c-sidebar-border)] shadow-sm flex-col overflow-hidden select-none">
        {/* 顶部官方 Logo */}
        <button
          onClick={() => onChange('home')}
          title="回到工作台"
          className="px-4 pt-5 pb-3 flex items-center shrink-0 w-full text-left hover:opacity-85 transition-opacity"
        >
          <img
            src="/assets/wordmark.png"
            alt="懒人写作"
            className="sidebar-wordmark w-38 h-auto object-contain"
          />
        </button>

        {/* 导航菜单 */}
        <div className="flex-1 px-3 py-2 flex flex-col">
          <p className="px-2 pb-2 text-[11px] text-[var(--c-text-mute)] tracking-wider font-medium">我的创作空间</p>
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
                      ? 'bg-[var(--c-sidebar-active)] text-[var(--c-brand)] font-semibold shadow-xs'
                      : item.disabled
                        ? 'text-[var(--c-text-mute)] cursor-not-allowed'
                        : 'text-[var(--c-text-soft)] hover:bg-[var(--c-surface-soft)] hover:text-[var(--c-text)]'
                  }`}
                >
                  <Icon size={16} className={`shrink-0 ${isActive ? 'stroke-[var(--c-brand)]' : 'stroke-current'}`} />
                  <span className="shrink-0 whitespace-nowrap" translate="no">{item.label}</span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* 底部副笔卡与模型设置 */}
        <div className="mt-auto px-3 pb-3 flex flex-col gap-1">
          <div className="px-2 py-3 text-center border-t border-[var(--c-sidebar-border)]">
            <img
              src="/assets/panda-writing.png"
              alt="趴在电脑前的熊猫懒懒"
              className="w-28 h-auto max-h-14 object-contain mx-auto"
            />
            <p className="text-[11px] text-[var(--c-text-soft)] mt-1.5 font-normal">你管故事，细节我来记。</p>
          </div>

          {onSkinChange && (
            <div className="flex items-center justify-between gap-2 px-3 py-1.5 rounded-lg text-xs text-[var(--c-text-soft)]">
              <span className="flex items-center gap-2.5">
                <Palette size={15} />
                界面皮肤
              </span>
              <span className="flex items-center gap-1.5">
                {SKIN_OPTIONS.map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => onSkinChange(opt.value)}
                    title={opt.label}
                    aria-label={`切换到${opt.label}`}
                    aria-pressed={skin === opt.value}
                    className={`w-4 h-4 rounded-full border transition-transform ${
                      skin === opt.value
                        ? 'border-[var(--c-brand)] ring-2 ring-[var(--c-brand)]/35 scale-110'
                        : 'border-[var(--c-border-strong)] hover:scale-105'
                    }`}
                    style={{ background: opt.preview }}
                  />
                ))}
              </span>
            </div>
          )}

          <button
            onClick={onOpenApiKey}
            className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-xs text-[var(--c-text-soft)] hover:bg-[var(--c-surface-soft)] hover:text-[var(--c-text)] transition-colors"
          >
            <KeyRound size={15} />
            模型设置
          </button>
        </div>
      </aside>
    </>
  );
}
