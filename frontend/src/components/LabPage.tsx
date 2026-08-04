import { ArrowRight, FileText, FlaskConical, Sparkles, Wand2 } from 'lucide-react';
import Sidebar, { type SidebarKey } from './Sidebar';

interface Props {
  onNavigate: (key: SidebarKey) => void;
  onOpenMangaWorkshop: () => void;
  onOpenApiKey: () => void;
}

const LAB_ITEMS = [
  { key: 'general' as const, label: '通用写作', icon: FileText },
  { key: 'ai' as const, label: '创作工具', icon: Wand2 },
  { key: 'manga' as const, label: '漫画工坊', icon: Sparkles },
];

export default function LabPage({ onNavigate, onOpenMangaWorkshop, onOpenApiKey }: Props) {
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] text-stone-800 gap-3 p-3">
      <Sidebar active="lab" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <main className="flex-1 min-h-0 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
        <header className="h-16 px-6 border-b border-stone-100 flex items-center gap-3 shrink-0">
          <FlaskConical size={18} className="text-emerald-600" />
          <div>
            <h1 className="text-base font-bold text-stone-900">实验室</h1>
            <p className="text-[11px] text-stone-400 mt-0.5">实验功能可能调整，不影响长篇作品数据</p>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto px-6 py-6">
          <div className="max-w-3xl divide-y divide-stone-100 border-y border-stone-100">
            {LAB_ITEMS.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.key}
                  onClick={() => item.key === 'manga' ? onOpenMangaWorkshop() : onNavigate(item.key)}
                  className="w-full min-h-20 flex items-center gap-4 px-2 py-4 text-left hover:bg-stone-50 transition"
                >
                  <span className="w-10 h-10 rounded-lg bg-stone-100 text-stone-600 flex items-center justify-center shrink-0">
                    <Icon size={18} />
                  </span>
                  <span className="text-sm font-semibold text-stone-800 flex-1">{item.label}</span>
                  <span className="text-[10px] px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200">
                    实验
                  </span>
                  <ArrowRight size={15} className="text-stone-300" />
                </button>
              );
            })}
          </div>
        </div>
      </main>
    </div>
  );
}
