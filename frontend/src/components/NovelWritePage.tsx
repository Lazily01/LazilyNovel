import { useEffect, useMemo, useState } from 'react';
import {
  Plus,
  BookOpen,
  Loader2,
  ArrowRight,
  Upload,
  ListTree,
} from 'lucide-react';
import {
  listStories,
  createStory,
  mangaImageUrl,
  type Story,
  type CreateStoryPayload,
} from '../api';
import Sidebar, { type SidebarKey } from './Sidebar';
import NewStoryDialog from './NewStoryDialog';
import ImportNovelDialog from './ImportNovelDialog';

interface Props {
  onSelectStory: (story: Story) => void;
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  active: SidebarKey;
  onOpenWorkflow?: (story: Story) => void;
}

type CreationKind = 'long' | 'import';

interface CreationOption {
  kind: CreationKind;
  title: string;
  desc: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  tone: { iconBg: string; iconColor: string; ring: string };
  available: boolean;
}

const CREATION_OPTIONS: CreationOption[] = [
  {
    kind: 'long',
    title: '新建长篇',
    desc: '从第一章开始一部新作品',
    icon: BookOpen,
    tone: {
      iconBg: 'bg-emerald-50',
      iconColor: 'text-emerald-600',
      ring: 'group-hover:ring-emerald-200',
    },
    available: true,
  },
  {
    kind: 'import',
    title: '导入长篇',
    desc: '从 TXT 正文恢复章节与作品记忆',
    icon: Upload,
    tone: {
      iconBg: 'bg-rose-50',
      iconColor: 'text-rose-600',
      ring: 'group-hover:ring-rose-200',
    },
    available: true,
  },
];

// ─── Toast (轻量提示) ────────────────────────────────────

function Toast({ message, onDone }: { message: string; onDone: () => void }) {
  useEffect(() => {
    const timer = setTimeout(onDone, 2200);
    return () => clearTimeout(timer);
  }, [onDone]);
  return (
    <div className="fixed top-6 left-1/2 -translate-x-1/2 z-[80] surface px-4 py-2.5 text-sm text-stone-700 animate-fade-in-up">
      {message}
    </div>
  );
}

// (NewStoryModal 已被 NewStoryDialog 替代)

// ─── 创作类型卡片 ────────────────────────────────────────

function CreationCard({ option, onClick }: { option: CreationOption; onClick: () => void }) {
  const Icon = option.icon;
  return (
    <button
      onClick={onClick}
      disabled={!option.available}
      className={`group surface px-5 py-5 text-left transition-all ring-1 ring-transparent ${
        option.available ? 'hover:-translate-y-0.5' : 'opacity-50 cursor-not-allowed'
      } ${option.tone.ring}`}
    >
      <div className="flex items-start gap-3">
        <div className={`w-11 h-11 rounded-lg ${option.tone.iconBg} flex items-center justify-center shrink-0`}>
          <Icon size={20} className={option.tone.iconColor} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="text-base font-bold text-stone-900">{option.title}</h3>
            {!option.available && (
              <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-stone-100 text-stone-500 font-medium">
                即将开放
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-stone-500 leading-relaxed">{option.desc}</p>
        </div>
      </div>
    </button>
  );
}

// ─── 近期作品行 ──────────────────────────────────────────

function RecentWorkRow({ story, onWrite, onWorkflow }: { story: Story; onWrite: () => void; onWorkflow?: (story: Story) => void }) {
  const tags = useMemo(() => {
    // 简单从描述里挑标签，没描述就给个默认
    const desc = (story.description || '').trim();
    if (!desc) return ['长篇'];
    return ['长篇'];
  }, [story]);
  const updatedText = new Date(story.created_at).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
  return (
    <div className="surface flex items-stretch gap-4 px-4 py-4">
      <div className="w-20 h-28 shrink-0 rounded-md bg-emerald-50 border border-emerald-100 flex items-center justify-center text-emerald-600 overflow-hidden">
        {story.cover_image ? (
          <img
            src={mangaImageUrl(story.cover_image)}
            alt=""
            className="w-full h-full object-cover"
            loading="lazy"
            decoding="async"
          />
        ) : (
          <BookOpen size={26} strokeWidth={1.5} />
        )}
      </div>
      <div className="flex-1 min-w-0 flex flex-col">
        <div className="text-sm font-bold text-stone-900 truncate">{story.title}</div>
        <div className="mt-1.5 flex items-center gap-1 flex-wrap">
          {tags.map((t) => (
            <span key={t} className="text-[10px] px-2 py-0.5 rounded-md bg-stone-100 text-stone-600 font-medium">
              {t}
            </span>
          ))}
        </div>
        <div className="mt-1.5 text-xs text-stone-500 line-clamp-1">
          {story.description || '暂无简介'}
        </div>
        <div className="mt-auto pt-2 flex items-center justify-between gap-2 text-xs text-stone-400">
          <span>更新时间：{updatedText}</span>
          <div className="flex items-center gap-2">
            {onWorkflow && (
              <button
                onClick={() => onWorkflow(story)}
                className="ghost-button inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
              >
                <ListTree size={12} />
                创作工作流
              </button>
            )}
            <button
              onClick={onWrite}
              className="brand-button inline-flex items-center gap-1.5 px-4 py-1.5 text-xs"
            >
              开始写作
              <ArrowRight size={12} />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

// ─── 主页面 ──────────────────────────────────────────────

export default function NovelWritePage({ onSelectStory, onOpenApiKey, onNavigate, active, onOpenWorkflow }: Props) {
  const [stories, setStories] = useState<Story[]>([]);
  const [loading, setLoading] = useState(true);
  const [showNew, setShowNew] = useState(false);
  const [showImportNovel, setShowImportNovel] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const list = await listStories();
        setStories(list);
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const handleCreate = async (payload: CreateStoryPayload) => {
    const s = await createStory(payload);
    setStories((prev) => [s, ...prev]);
    onSelectStory(s);
  };

  const handleOption = (kind: CreationKind) => {
    if (kind === 'long') {
      setShowNew(true);
      return;
    }
    if (kind === 'import') {
      setShowImportNovel(true);
      return;
    }
  };

  const recentStories = stories.slice(0, 5);

  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
      {toast && <Toast message={toast} onDone={() => setToast(null)} />}

      <Sidebar
        active={active}
        onChange={(key) => onNavigate(key)}
        onOpenApiKey={onOpenApiKey}
      />

      <div className="flex-1 flex flex-col min-w-0 rounded-xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
        <header className="h-16 px-6 flex items-center shrink-0 border-b border-stone-200">
          <h1 className="text-xl font-black text-stone-900">长篇写作</h1>
          <span className="ml-3 text-xs text-stone-400">新建、导入或继续作品</span>
        </header>

        <main className="flex-1 overflow-y-auto px-6 py-6 space-y-6">
          {/* 新的创作 */}
          <section>
            <div className="flex items-center justify-between mb-3 px-1">
              <h2 className="text-sm font-bold text-stone-700">新的创作</h2>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 max-w-3xl">
              {CREATION_OPTIONS.map((opt) => (
                <CreationCard key={opt.kind} option={opt} onClick={() => handleOption(opt.kind)} />
              ))}
            </div>
          </section>

          {/* 近期作品 */}
          <section>
            <div className="flex items-center justify-between mb-3 px-1">
              <h2 className="text-sm font-bold text-stone-700">近期作品</h2>
              <span className="text-[11px] text-stone-400">最近 5 部</span>
            </div>

            {loading ? (
              <div className="surface px-4 py-12 flex items-center justify-center text-stone-400 text-sm">
                <Loader2 size={16} className="animate-spin mr-2" />
                加载中…
              </div>
            ) : recentStories.length === 0 ? (
              <div className="surface px-4 py-12 flex flex-col items-center justify-center text-stone-400">
                <BookOpen size={36} strokeWidth={1.5} className="mb-2 text-stone-300" />
                <p className="text-sm">还没有长篇作品</p>
                <button
                  onClick={() => setShowNew(true)}
                  className="brand-button inline-flex items-center gap-1.5 px-4 py-2 text-xs mt-4"
                >
                  <Plus size={13} />
                  新建长篇
                </button>
              </div>
            ) : (
              <div className="space-y-3">
                {recentStories.map((s) => (
                  <RecentWorkRow
                    key={s.id}
                    story={s}
                    onWrite={() => onSelectStory(s)}
                    onWorkflow={onOpenWorkflow}
                  />
                ))}
              </div>
            )}
          </section>

          <div className="text-center text-xs text-stone-400 py-6">
            作品记忆会在写作过程中持续更新
          </div>
        </main>
      </div>

      <NewStoryDialog open={showNew} onClose={() => setShowNew(false)} onCreate={handleCreate} />
      <ImportNovelDialog
        open={showImportNovel}
        onClose={() => setShowImportNovel(false)}
        onImported={(story) => {
          // 刷新列表并跳转
          setStories((prev) => [story, ...prev]);
          onSelectStory(story);
        }}
      />
    </div>
  );
}
