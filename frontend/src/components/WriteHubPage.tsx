import { useState } from 'react';
import { ArrowLeft, BookOpen, Feather, Sparkles, type LucideIcon } from 'lucide-react';
import Sidebar, { type SidebarKey } from './Sidebar';
import NovelWritePage from './NovelWritePage';
import ShortWritePage from './ShortWritePage';
import type { Story } from '../api';

interface Props {
  onSelectStory: (story: Story) => void;
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenWorkflow?: (story: Story) => void;
  onOpenGenWrite?: (params: { prompt: string; genre: string; audience: string; length: string }) => void;
}

type WriteMode = 'long' | 'short' | null;

const ENTRIES: Array<{
  mode: 'long' | 'short' | 'ai';
  title: string;
  desc: string;
  icon: LucideIcon;
  tone: { iconBg: string; iconColor: string };
}> = [
  {
    mode: 'long',
    title: '长篇写作',
    desc: '带卷章结构与作品记忆，适合连载长篇',
    icon: BookOpen,
    tone: { iconBg: 'bg-emerald-50', iconColor: 'text-emerald-600' },
  },
  {
    mode: 'short',
    title: '短篇写作',
    desc: '轻量写作，一次成稿，适合短篇与随笔',
    icon: Feather,
    tone: { iconBg: 'bg-sky-50', iconColor: 'text-sky-600' },
  },
  {
    mode: 'ai',
    title: 'AI 写作',
    desc: '一句话需求，AI 直接成稿，改到你满意后存为作品',
    icon: Sparkles,
    tone: { iconBg: 'bg-amber-50', iconColor: 'text-amber-600' },
  },
];

export default function WriteHubPage({ onSelectStory, onOpenApiKey, onNavigate, onOpenWorkflow, onOpenGenWrite }: Props) {
  const [mode, setMode] = useState<WriteMode>(null);

  const shell = (children: React.ReactNode) => (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
      <Sidebar active="write" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
      <div className="flex-1 flex flex-col min-w-0 rounded-xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
        {children}
      </div>
    </div>
  );

  if (mode === null) {
    return shell(
      <>
        <header className="h-16 px-6 flex items-center shrink-0 border-b border-stone-200">
          <h1 className="text-xl font-black text-stone-900">写作</h1>
          <span className="ml-3 text-xs text-stone-400">选一种方式开始</span>
        </header>
        <main className="flex-1 overflow-y-auto px-6 py-6">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 max-w-3xl">
            {ENTRIES.map(({ mode: m, title, desc, icon: Icon, tone }) => (
              <button
                key={m}
                onClick={() => {
                  if (m === 'ai') {
                    onOpenGenWrite?.({ prompt: '', genre: '', audience: '', length: '' });
                  } else {
                    setMode(m);
                  }
                }}
                className="group surface px-5 py-5 text-left transition-all ring-1 ring-transparent hover:-translate-y-0.5 hover:ring-emerald-200"
              >
                <div className="flex items-start gap-3">
                  <div className={`w-11 h-11 rounded-lg ${tone.iconBg} flex items-center justify-center shrink-0`}>
                    <Icon size={20} className={tone.iconColor} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <h3 className="text-base font-bold text-stone-900">{title}</h3>
                    <p className="mt-1 text-xs text-stone-500 leading-relaxed">{desc}</p>
                  </div>
                </div>
              </button>
            ))}
          </div>
        </main>
      </>,
    );
  }

  return shell(
    <>
      <div className="h-14 px-4 flex items-center gap-3 shrink-0 border-b border-stone-200">
        <button
          onClick={() => setMode(null)}
          className="inline-flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs text-stone-500 hover:bg-stone-100 hover:text-stone-900 transition"
        >
          <ArrowLeft size={13} /> 返回
        </button>
        <span className="text-sm font-bold text-stone-900">
          {mode === 'long' ? '长篇写作' : '短篇写作'}
        </span>
      </div>
      <div className="flex-1 min-h-0">
        {mode === 'long' ? (
          <NovelWritePage onSelectStory={onSelectStory} onOpenWorkflow={onOpenWorkflow} />
        ) : (
          <ShortWritePage />
        )}
      </div>
    </>,
  );
}
