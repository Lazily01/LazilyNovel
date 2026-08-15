import { toast } from 'sonner';
import { BookImage, Clapperboard, FlaskConical, Headphones, type LucideIcon } from 'lucide-react';
import Sidebar, { type SidebarKey } from './Sidebar';

interface Props {
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
}

interface LabItem {
  key: string;
  name: string;
  desc: string;
  icon: LucideIcon;
  tone: { iconBg: string; iconColor: string };
}

const LAB_ITEMS: LabItem[] = [
  {
    key: 'manga',
    name: '漫画工坊',
    desc: '把小说章节生成漫画分镜图，保持角色外貌一致性',
    icon: BookImage,
    tone: { iconBg: 'bg-rose-50', iconColor: 'text-rose-600' },
  },
  {
    key: 'audio',
    name: '有声书 / TTS',
    desc: '把正文转成朗读音频，试听或整本生成',
    icon: Headphones,
    tone: { iconBg: 'bg-sky-50', iconColor: 'text-sky-600' },
  },
  {
    key: 'script',
    name: '短剧改编',
    desc: '把小说改编成短剧剧本与分镜脚本',
    icon: Clapperboard,
    tone: { iconBg: 'bg-violet-50', iconColor: 'text-violet-600' },
  },
];

export default function LabPage({ onOpenApiKey, onNavigate }: Props) {
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
      <Sidebar active="lab" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <div className="flex-1 flex flex-col min-w-0 rounded-xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
        <header className="h-16 px-6 flex items-center shrink-0 border-b border-stone-200">
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-black text-stone-900">实验室</h1>
            <span className="text-xs text-stone-400">实验性功能，随时可能调整</span>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto px-6 py-6">
          <div className="max-w-3xl space-y-3">
            {LAB_ITEMS.map(({ key, name, desc, icon: Icon, tone }) => (
              <button
                key={key}
                onClick={() => toast.info(`${name}：实验功能，界面待恢复`)}
                className="group flex w-full items-start gap-3 rounded-xl border border-stone-200/80 bg-white px-4 py-4 text-left transition hover:border-stone-300 hover:shadow-sm"
              >
                <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg ${tone.iconBg}`}>
                  <Icon size={19} className={tone.iconColor} />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-bold text-stone-900">{name}</span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-stone-100 text-stone-500 font-medium">
                      实验性
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-stone-500 leading-relaxed">{desc}</p>
                </div>
              </button>
            ))}

            <div className="rounded-xl border border-dashed border-stone-200 px-4 py-6 text-center">
              <FlaskConical size={20} className="mx-auto text-stone-300" />
              <p className="mt-2 text-xs text-stone-400 leading-relaxed">
                这里收纳还在探索中的创作能力
                <br />
                后端能力已就绪，前端界面逐步恢复
              </p>
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}
