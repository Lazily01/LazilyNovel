/**
 * AI 工具页：独立工具市场。
 *
 * V2（G5）：
 * - 工具卡片点开真的能用
 * - 复用 writePage/ 下的 PredictionPanel / SimulationPanel / InterviewPanel
 * - 这些 Panel 都强耦合 storyId，所以 AI 工具页打开时先弹「选择故事」
 *   - 用户选定后渲染对应 Panel 在全屏 overlay
 *   - 顶栏「返回工具列表」可取消
 *
 * 后续 V3 可加：
 * - 拆书工具：贴一段文本，复用 novel_split_service 拆出大纲
 * - 灵感种子：关键词 → 剧情雏形（自由对话，无需 storyId）
 * - 名字工坊：纯 prompt 工程
 */
import { useEffect, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Clapperboard,
  Compass,
  Drama,
  Film,
  Headphones,
  Lightbulb,
  MessageCircle,
  Scissors,
  Sparkles,
  Wand2,
} from 'lucide-react';
import { listStories, type Story } from '../api';
import Sidebar, { type SidebarKey } from './Sidebar';
import PredictionPanel from './writePage/PredictionPanel';
import SimulationPanel from './writePage/SimulationPanel';
import InterviewPanel from './writePage/InterviewPanel';
import NameForge from './aiTools/NameForge';
import InspirationSeed from './aiTools/InspirationSeed';
import NovelSplitter from './aiTools/NovelSplitter';
import ScriptConverter from './aiTools/ScriptConverter';
import StoryboardExporter from './aiTools/StoryboardExporter';
import AudiobookStudio from './aiTools/AudiobookStudio';

interface Props {
  active: SidebarKey;
  onNavigate: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
}

type ToolKey = 'prediction' | 'simulation' | 'interview' | 'split' | 'inspiration' | 'name-forge' | 'script' | 'storyboard' | 'audiobook';

interface ToolCard {
  key: ToolKey;
  title: string;
  description: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  cardClass: string;
  iconClass: string;
  badge?: string;
  /** 是否绑定 story（绑定的会先弹选故事） */
  needsStory: boolean;
  /** 是否已实际接入 */
  available: boolean;
}

const AI_TOOLS: ToolCard[] = [
  {
    key: 'prediction',
    title: '走向预测',
    description: '结合整部作品记忆，推演剧情可能的下一步走向。',
    icon: Compass,
    cardClass: 'bg-violet-50/70 hover:bg-violet-50',
    iconClass: 'text-violet-600',
    badge: 'NEW',
    needsStory: true,
    available: true,
  },
  {
    key: 'simulation',
    title: '角色推演',
    description: '让多个角色根据各自动机自主决策，碰撞产生情节。',
    icon: Drama,
    cardClass: 'bg-rose-50/70 hover:bg-rose-50',
    iconClass: 'text-rose-600',
    badge: 'NEW',
    needsStory: true,
    available: true,
  },
  {
    key: 'interview',
    title: '角色访谈',
    description: '向角色提问，AI 用角色第一人称回答。',
    icon: MessageCircle,
    cardClass: 'bg-sky-50/70 hover:bg-sky-50',
    iconClass: 'text-sky-600',
    badge: 'NEW',
    needsStory: true,
    available: true,
  },
  {
    key: 'split',
    title: '小说拆书',
    description: '贴入一段文本，AI 拆出大纲、人物关系与剧情结构。',
    icon: Scissors,
    cardClass: 'bg-amber-50/70 hover:bg-amber-50',
    iconClass: 'text-amber-700',
    needsStory: false,
    available: true,
  },
  {
    key: 'inspiration',
    title: '灵感种子',
    description: '关键词 → 剧情雏形 → 完整大纲。',
    icon: Lightbulb,
    cardClass: 'bg-emerald-50/70 hover:bg-emerald-50',
    iconClass: 'text-emerald-600',
    badge: 'NEW',
    needsStory: false,
    available: true,
  },
  {
    key: 'name-forge',
    title: '名字工坊',
    description: '角色名 / 书名 / 招式名 / 地名批量生成。',
    icon: Wand2,
    cardClass: 'bg-fuchsia-50/70 hover:bg-fuchsia-50',
    iconClass: 'text-fuchsia-600',
    badge: 'NEW',
    needsStory: false,
    available: true,
  },
  {
    key: 'script',
    title: '短剧改编',
    description: '章节一键改编为标准短剧剧本：场景头、角色动作、对白、镜头指示。',
    icon: Clapperboard,
    cardClass: 'bg-orange-50/70 hover:bg-orange-50',
    iconClass: 'text-orange-600',
    badge: 'NEW',
    needsStory: true,
    available: true,
  },
  {
    key: 'storyboard',
    title: '分镜脚本',
    description: '章节 → 结构化分镜脚本，含 AI 绘图/视频 prompt，可直接导入视频工具。',
    icon: Film,
    cardClass: 'bg-indigo-50/70 hover:bg-indigo-50',
    iconClass: 'text-indigo-600',
    badge: 'NEW',
    needsStory: true,
    available: true,
  },
  {
    key: 'audiobook',
    title: '有声书',
    description: '多角色配音有声书：自动拆分对白、分配音色、合成完整音频。',
    icon: Headphones,
    cardClass: 'bg-teal-50/70 hover:bg-teal-50',
    iconClass: 'text-teal-600',
    badge: 'NEW',
    needsStory: true,
    available: true,
  },
];

export default function AIToolsPage({ active, onNavigate, onOpenApiKey }: Props) {
  const [activeTool, setActiveTool] = useState<ToolKey | null>(null);
  // pickStoryFor 不是 null = 进入「选择故事」步骤；选完后 → activeStory 有值开始渲染 Panel
  const [pickStoryFor, setPickStoryFor] = useState<ToolKey | null>(null);
  const [stories, setStories] = useState<Story[] | null>(null);
  const [loadingStories, setLoadingStories] = useState(false);
  const [activeStory, setActiveStory] = useState<Story | null>(null);

  // 进入「选择故事」步骤时拉一次 stories
  useEffect(() => {
    if (!pickStoryFor) return;
    setLoadingStories(true);
    listStories()
      .then((s) => setStories(s))
      .catch(() => setStories([]))
      .finally(() => setLoadingStories(false));
  }, [pickStoryFor]);

  const handleCardClick = (tool: ToolCard) => {
    if (!tool.available) return;
    if (tool.needsStory) {
      setPickStoryFor(tool.key);
      setActiveStory(null);
    } else {
      setActiveTool(tool.key);
    }
  };

  const goBackToList = () => {
    setActiveTool(null);
    setActiveStory(null);
    setPickStoryFor(null);
  };

  // ─── 渲染：无故事依赖的工具运行态（split / inspiration / name-forge） ─────────────────
  if (activeTool && !activeStory) {
    const tool = AI_TOOLS.find((t) => t.key === activeTool);
    // 这分支只在 needsStory=false 的工具被选时进入；needsStory=true 的工具会先进 pickStoryFor 流程
    if (tool && !tool.needsStory) {
      return (
        <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] p-3 gap-3 text-stone-800">
          <Sidebar active={active} onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
          <main className="flex-1 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
            <div className="h-14 px-5 border-b border-stone-200/70 flex items-center justify-between shrink-0">
              <button
                onClick={goBackToList}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-stone-600 hover:bg-stone-100 hover:text-stone-900 transition"
              >
                <ArrowLeft size={14} />
                返回工具列表
              </button>
              <div className="flex items-center gap-2 text-sm">
                <span className="text-stone-400">工具</span>
                <span className="font-semibold text-stone-700">{tool.title}</span>
              </div>
              <span />
            </div>
            <div className="flex-1 min-h-0 overflow-y-auto px-6 py-4">
              {activeTool === 'name-forge' && <NameForge />}
              {activeTool === 'inspiration' && <InspirationSeed />}
              {activeTool === 'split' && <NovelSplitter />}
            </div>
          </main>
        </div>
      );
    }
  }

  // ─── 渲染：绑定故事的工具运行态 ─────────────────
  if (activeTool && activeStory) {
    const tool = AI_TOOLS.find((t) => t.key === activeTool);
    return (
      <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] p-3 gap-3 text-stone-800">
        <Sidebar active={active} onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
        <main className="flex-1 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
          <div className="h-14 px-5 border-b border-stone-200/70 flex items-center justify-between shrink-0">
            <button
              onClick={goBackToList}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-stone-600 hover:bg-stone-100 hover:text-stone-900 transition"
            >
              <ArrowLeft size={14} />
              返回工具列表
            </button>
            <div className="flex items-center gap-2 text-sm">
              <span className="text-stone-400">工具</span>
              <span className="font-semibold text-stone-700">{tool?.title}</span>
              <span className="text-stone-300">·</span>
              <span className="text-xs text-stone-500">{activeStory.title}</span>
            </div>
            <button
              onClick={() => setActiveStory(null)}
              className="text-xs text-stone-500 hover:text-stone-900 transition"
              title="换一个故事"
            >
              换故事 ↺
            </button>
          </div>
          <div className="flex-1 min-h-0 overflow-y-auto px-6 py-4">
            {activeTool === 'prediction' && (
              <PredictionPanel storyId={activeStory.id} />
            )}
            {activeTool === 'simulation' && (
              <SimulationPanel storyId={activeStory.id} />
            )}
            {activeTool === 'interview' && (
              <InterviewPanel storyId={activeStory.id} />
            )}
            {activeTool === 'script' && (
              <ScriptConverter storyId={activeStory.id} />
            )}
            {activeTool === 'storyboard' && (
              <StoryboardExporter storyId={activeStory.id} />
            )}
            {activeTool === 'audiobook' && (
              <AudiobookStudio storyId={activeStory.id} />
            )}
          </div>
        </main>
      </div>
    );
  }

  // ─── 渲染：选择故事 ─────────────────
  if (pickStoryFor) {
    const tool = AI_TOOLS.find((t) => t.key === pickStoryFor);
    return (
      <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] p-3 gap-3 text-stone-800">
        <Sidebar active={active} onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
        <main className="flex-1 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
          <div className="h-14 px-5 border-b border-stone-200/70 flex items-center justify-between shrink-0">
            <button
              onClick={goBackToList}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-stone-600 hover:bg-stone-100 hover:text-stone-900 transition"
            >
              <ArrowLeft size={14} />
              取消
            </button>
            <div className="text-sm font-semibold text-stone-700">{tool?.title} · 选择故事</div>
            <span />
          </div>
          <div className="flex-1 overflow-y-auto px-8 py-6">
            {loadingStories && (
              <div className="text-sm text-stone-400">正在加载故事列表…</div>
            )}
            {!loadingStories && stories && stories.length === 0 && (
              <div className="rounded-2xl border border-stone-200/70 bg-stone-50/60 p-6 text-sm text-stone-600">
                你还没有任何故事。先去「小说写作」页面新建一个，然后回来用这个工具。
              </div>
            )}
            {!loadingStories && stories && stories.length > 0 && (
              <>
                <div className="text-xs text-stone-500 mb-3">选择一部作品</div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {stories.map((s) => (
                    <button
                      key={s.id}
                      onClick={() => {
                        setActiveStory(s);
                        setActiveTool(pickStoryFor);
                        setPickStoryFor(null);
                      }}
                      className="group text-left rounded-xl border border-stone-200 bg-white px-4 py-3 hover:border-emerald-300 hover:shadow-sm transition"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <div className="text-sm font-bold text-stone-900 truncate">{s.title}</div>
                          {s.description && (
                            <div className="mt-0.5 text-xs text-stone-500 line-clamp-2">{s.description}</div>
                          )}
                        </div>
                        <ArrowRight size={14} className="text-stone-300 group-hover:text-emerald-500 transition mt-0.5 shrink-0" />
                      </div>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        </main>
      </div>
    );
  }

  // ─── 渲染：工具列表（默认） ─────────────────
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] p-3 gap-3 text-stone-800">
      <Sidebar active={active} onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <main className="flex-1 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
        <div className="px-8 pt-8 pb-4 border-b border-stone-100">
          <div className="flex items-center gap-2 text-stone-500 text-xs">
            <Sparkles size={14} className="text-emerald-500" />
            <span>独立工具集，不绑定具体作品</span>
          </div>
          <h1 className="mt-1 text-2xl font-bold text-stone-900">AI 工具</h1>
          <p className="mt-1.5 text-sm text-stone-500 max-w-2xl">
            把通用的创作辅助能力做成独立工具：贴文本、出结果、拿走用。
            适合在没打开任何作品时使用。绑定章节的分析能力（伏笔/大纲/时间线/脑图）仍在小说写作页右侧。
          </p>
        </div>

        <div className="flex-1 overflow-y-auto px-8 py-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {AI_TOOLS.map((tool) => {
              const Icon = tool.icon;
              return (
                <button
                  key={tool.key}
                  onClick={() => handleCardClick(tool)}
                  disabled={!tool.available}
                  className={`group relative text-left rounded-2xl border border-stone-200/60 px-5 py-5 transition-all ${tool.cardClass} ${
                    tool.available
                      ? 'hover:shadow-md hover:-translate-y-0.5 cursor-pointer'
                      : 'opacity-80 cursor-not-allowed'
                  }`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div
                      className={`w-10 h-10 rounded-xl bg-white flex items-center justify-center shadow-sm ${tool.iconClass}`}
                    >
                      <Icon size={20} />
                    </div>
                    {tool.badge && (
                      <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-white/80 text-stone-600 border border-stone-200">
                        {tool.badge}
                      </span>
                    )}
                  </div>
                  <div className="mt-4 text-sm font-bold text-stone-900">{tool.title}</div>
                  <p className="mt-1 text-xs text-stone-600 leading-relaxed line-clamp-3">{tool.description}</p>

                  {tool.available ? (
                    <div className="mt-4 flex items-center gap-1 text-xs font-medium text-stone-500 group-hover:text-stone-900">
                      {tool.needsStory ? (
                        <>选择故事并打开 <BookOpen size={11} /></>
                      ) : (
                        <>打开工具 <ArrowRight size={11} className="transition-transform group-hover:translate-x-0.5" /></>
                      )}
                    </div>
                  ) : (
                    <div className="mt-4 text-[11px] text-stone-400">敬请期待</div>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      </main>
    </div>
  );
}
