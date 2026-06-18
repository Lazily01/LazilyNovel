/**
 * 通用写作页：短篇、剧本、短剧、公众号、小红书等场景。
 *
 * MVP 版本（D1）：
 * - 模板选择：散文 / 短篇小说 / 短剧脚本 / 剧本 / 公众号 / 小红书
 * - 极简编辑器（共享小说写作页的超能编辑器组件，待 V2 真正接入 Tiptap）
 * - 右侧轻量 ChatPanel（不要图谱、不要设定面板）
 *
 * 当前版本：先把 Tab 入口和模板卡片搭起来；编辑器与 AI 联动等 V2 接入。
 */
import { useState } from 'react';
import { FileText, Drama, Megaphone, Heart, ScrollText, Feather, Sparkles } from 'lucide-react';
import Sidebar, { type SidebarKey } from './Sidebar';

interface Props {
  active: SidebarKey;
  onNavigate: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
}

interface Template {
  key: string;
  title: string;
  description: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  cardClass: string;
  iconClass: string;
}

const TEMPLATES: Template[] = [
  {
    key: 'essay',
    title: '散文 / 随笔',
    description: '一段心情、一篇游记，自由表达。',
    icon: Feather,
    cardClass: 'bg-emerald-50/70 hover:bg-emerald-50',
    iconClass: 'text-emerald-600',
  },
  {
    key: 'short-story',
    title: '短篇小说',
    description: '两万字以内的完整故事，节奏紧凑。',
    icon: ScrollText,
    cardClass: 'bg-sky-50/70 hover:bg-sky-50',
    iconClass: 'text-sky-600',
  },
  {
    key: 'short-drama',
    title: '短剧脚本',
    description: '抖音 / 红果 / 河马剧场风格，3 秒一钩子，标准剧本格式。',
    icon: Drama,
    cardClass: 'bg-rose-50/70 hover:bg-rose-50',
    iconClass: 'text-rose-600',
  },
  {
    key: 'screenplay',
    title: '剧本',
    description: '场景 / 人物 / 对白 / 动作的标准剧本格式。',
    icon: FileText,
    cardClass: 'bg-amber-50/70 hover:bg-amber-50',
    iconClass: 'text-amber-700',
  },
  {
    key: 'wechat',
    title: '公众号文章',
    description: '小标题 + 段落 + 图文并茂，公众号长文友好排版。',
    icon: Megaphone,
    cardClass: 'bg-violet-50/70 hover:bg-violet-50',
    iconClass: 'text-violet-600',
  },
  {
    key: 'xhs',
    title: '小红书种草',
    description: '钩子标题 + 表情符号节奏 + 干货段落。',
    icon: Heart,
    cardClass: 'bg-fuchsia-50/70 hover:bg-fuchsia-50',
    iconClass: 'text-fuchsia-600',
  },
];

export default function GeneralWritePage({ active, onNavigate, onOpenApiKey }: Props) {
  const [selectedTemplate, setSelectedTemplate] = useState<string | null>(null);

  return (
    <div className="h-screen flex bg-[#f6f4ff] p-3 gap-3 text-stone-800">
      <Sidebar active={active} onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <main className="flex-1 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
        {/* Header */}
        <div className="px-8 pt-8 pb-4 border-b border-stone-100">
          <div className="flex items-center gap-2 text-stone-500 text-xs">
            <Sparkles size={14} className="text-emerald-500" />
            <span>不绑定作品 / 章节，独立写作场</span>
          </div>
          <h1 className="mt-1 text-2xl font-bold text-stone-900">通用写作</h1>
          <p className="mt-1.5 text-sm text-stone-500 max-w-2xl">
            短篇、剧本、短剧、公众号、小红书……不需要长篇连续性的写作场景，从这里开始。
            选模板 → 编辑器进入对应排版 → 选区气泡 / AI 工具一应俱全。
          </p>
        </div>

        {/* Template grid */}
        <div className="flex-1 overflow-y-auto px-8 py-6">
          <div className="text-sm font-semibold text-stone-700 mb-4">选择一个模板开始</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {TEMPLATES.map((tpl) => {
              const Icon = tpl.icon;
              const selected = selectedTemplate === tpl.key;
              return (
                <button
                  key={tpl.key}
                  onClick={() => setSelectedTemplate(tpl.key)}
                  className={`group relative text-left rounded-2xl border px-5 py-5 transition-all ${tpl.cardClass} ${
                    selected ? 'border-emerald-300 ring-2 ring-emerald-200/70 shadow-md' : 'border-stone-200/60 hover:shadow-md hover:-translate-y-0.5'
                  }`}
                >
                  <div className={`w-10 h-10 rounded-xl bg-white flex items-center justify-center shadow-sm ${tpl.iconClass}`}>
                    <Icon size={20} />
                  </div>
                  <div className="mt-4 text-sm font-bold text-stone-900">{tpl.title}</div>
                  <p className="mt-1 text-xs text-stone-600 leading-relaxed">{tpl.description}</p>
                  {selected && (
                    <div className="mt-3 text-[11px] font-semibold text-emerald-700">已选中</div>
                  )}
                </button>
              );
            })}
          </div>

          {selectedTemplate && (
            <div className="mt-8 rounded-2xl border border-stone-200/70 bg-stone-50/60 p-6">
              <div className="text-sm font-semibold text-stone-800">
                模板 “{TEMPLATES.find((t) => t.key === selectedTemplate)?.title}” 编辑器
              </div>
              <p className="mt-1 text-xs text-stone-500">
                编辑器接入正在开发中（D1 V2）。下一步会复用小说写作页的 Tiptap + 选区气泡，
                右侧仅保留轻量 AI 工具栏。
              </p>
              <div className="mt-4 min-h-[200px] rounded-xl border border-dashed border-stone-300 bg-white/60 flex items-center justify-center text-xs text-stone-400">
                Editor placeholder
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
