/**
 * AI 工具页：独立工具市场。
 *
 * 这里放的是「独立运行、不绑定具体章节」的工具：
 * - 走向预测、角色推演、角色访谈（从小说写作页右侧栏迁移过来的）
 * - 拆书工具（从 NovelWritePage 的 "小说拆书" 入口收纳过来）
 * - 后续可加：爆款拆解、灵感种子、设定生成器、名字工坊...
 *
 * 单击卡片进入工具详情页（待 V2 完成具体集成）。
 * 当前 V1 版本：只渲染卡片网格，"敬请期待" 占位。
 */
import { useState } from 'react';
import {
  Compass,
  Drama,
  MessageCircle,
  Scissors,
  Lightbulb,
  Wand2,
  ArrowRight,
  Sparkles,
} from 'lucide-react';
import Sidebar, { type SidebarKey } from './Sidebar';

interface Props {
  active: SidebarKey;
  onNavigate: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
}

interface ToolCard {
  /** 内部 key，路由用 */
  key: string;
  title: string;
  description: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  /** 卡片背景色调 */
  cardClass: string;
  /** 图标颜色 */
  iconClass: string;
  /** 标签 */
  badge?: string;
  /** 是否已接入（false → 占位「敬请期待」） */
  available: boolean;
}

/** 独立 AI 工具：第一批从小说写作页迁移 + 已有的拆书 */
const AI_TOOLS: ToolCard[] = [
  {
    key: 'prediction',
    title: '走向预测',
    description: '输入一段剧情，AI 推演故事可能的下一步走向。',
    icon: Compass,
    cardClass: 'bg-violet-50/70 hover:bg-violet-50',
    iconClass: 'text-violet-600',
    badge: 'NEW',
    available: false,
  },
  {
    key: 'simulation',
    title: '角色推演',
    description: '让多个角色根据各自动机自主决策，碰撞产生情节。',
    icon: Drama,
    cardClass: 'bg-rose-50/70 hover:bg-rose-50',
    iconClass: 'text-rose-600',
    badge: 'NEW',
    available: false,
  },
  {
    key: 'interview',
    title: '角色访谈',
    description: '向角色提问，AI 用角色第一人称回答。',
    icon: MessageCircle,
    cardClass: 'bg-sky-50/70 hover:bg-sky-50',
    iconClass: 'text-sky-600',
    badge: 'NEW',
    available: false,
  },
  {
    key: 'split',
    title: '小说拆书',
    description: '贴入一段文本，AI 拆出大纲、人物关系与剧情结构。',
    icon: Scissors,
    cardClass: 'bg-amber-50/70 hover:bg-amber-50',
    iconClass: 'text-amber-700',
    available: false,
  },
  {
    key: 'inspiration',
    title: '灵感种子',
    description: '关键词 → 剧情雏形 → 完整大纲。',
    icon: Lightbulb,
    cardClass: 'bg-emerald-50/70 hover:bg-emerald-50',
    iconClass: 'text-emerald-600',
    badge: '即将开放',
    available: false,
  },
  {
    key: 'name-forge',
    title: '名字工坊',
    description: '角色名 / 书名 / 招式名 / 地名批量生成。',
    icon: Wand2,
    cardClass: 'bg-fuchsia-50/70 hover:bg-fuchsia-50',
    iconClass: 'text-fuchsia-600',
    badge: '即将开放',
    available: false,
  },
];

export default function AIToolsPage({ active, onNavigate, onOpenApiKey }: Props) {
  const [activeTool, setActiveTool] = useState<string | null>(null);

  return (
    <div className="h-screen flex bg-[#f6f4ff] p-3 gap-3 text-stone-800">
      <Sidebar active={active} onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <main className="flex-1 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
        {/* Header */}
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

        {/* Card grid */}
        <div className="flex-1 overflow-y-auto px-8 py-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {AI_TOOLS.map((tool) => {
              const Icon = tool.icon;
              return (
                <button
                  key={tool.key}
                  onClick={() => tool.available && setActiveTool(tool.key)}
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
                      打开工具 <ArrowRight size={12} className="transition-transform group-hover:translate-x-0.5" />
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

      {/* TODO: V2 — activeTool 命中时弹出工具详情面板，复用现有 Panel 组件
          (PredictionPanel / SimulationPanel / InterviewPanel) */}
      {activeTool && null}
    </div>
  );
}
