/**
 * 通用写作页：短篇、剧本、短剧、公众号、小红书等场景。
 *
 * V3：
 * - 模板选择 → 进入 LightweightEditor（共享 Tiptap + 选区气泡）
 * - 编辑器内容持久化到后端（GeneralDraft 表），sessionStorage 做离线兜底
 * - 顶部「返回模板」按钮回到卡片选择
 *
 * 设计取舍：
 * - 不绑定 storyId/chapterId（这是与小说写作页最大的区别）
 * - 不接图谱、不接知识库（独立写作场，不污染主图谱）
 */
import { useCallback, useEffect, useState } from 'react';
import {
  ArrowLeft,
  Drama,
  Feather,
  FileText,
  Heart,
  Megaphone,
  ScrollText,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { useDebouncedCallback } from 'use-debounce';
import Sidebar, { type SidebarKey } from './Sidebar';
import LightweightEditor from './LightweightEditor';
import {
  listGeneralDrafts,
  upsertGeneralDraft,
  deleteGeneralDraft,
  type GeneralDraft,
} from '../lib/api/generalDrafts';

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

const SS_DRAFT_PREFIX = 'lazilynovel.general.draft.';

function getLocalDraft(templateKey: string): string {
  try {
    return sessionStorage.getItem(SS_DRAFT_PREFIX + templateKey) ?? '';
  } catch {
    return '';
  }
}

function saveLocalDraft(templateKey: string, html: string) {
  try {
    sessionStorage.setItem(SS_DRAFT_PREFIX + templateKey, html);
  } catch {
    /* sessionStorage 写满时静默 */
  }
}

function clearLocalDraft(templateKey: string) {
  try {
    sessionStorage.removeItem(SS_DRAFT_PREFIX + templateKey);
  } catch {
    /* ignore */
  }
}

export default function GeneralWritePage({ active, onNavigate, onOpenApiKey }: Props) {
  const [selectedTemplate, setSelectedTemplate] = useState<string | null>(null);
  const [draftHTML, setDraftHTML] = useState<string>('');
  const [drafts, setDrafts] = useState<GeneralDraft[]>([]);
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saving' | 'saved'>('idle');

  // 加载草稿列表
  useEffect(() => {
    listGeneralDrafts()
      .then(setDrafts)
      .catch(() => {/* 后端不可用时静默 */});
  }, []);

  // 切换模板时从后端读对应草稿（fallback 到 sessionStorage）
  useEffect(() => {
    if (!selectedTemplate) return;
    const remote = drafts.find((d) => d.template_key === selectedTemplate);
    if (remote && remote.content_html) {
      setDraftHTML(remote.content_html);
    } else {
      setDraftHTML(getLocalDraft(selectedTemplate));
    }
  }, [selectedTemplate, drafts]);

  // 编辑器内容变化 → 防抖 1200ms 写后端 + sessionStorage 兜底
  const persistDebounced = useDebouncedCallback(async (html: string) => {
    if (!selectedTemplate) return;
    saveLocalDraft(selectedTemplate, html);
    setSaveStatus('saving');
    try {
      const updated = await upsertGeneralDraft(selectedTemplate, { content_html: html });
      setDrafts((prev) => {
        const idx = prev.findIndex((d) => d.template_key === selectedTemplate);
        if (idx >= 0) {
          const next = [...prev];
          next[idx] = updated;
          return next;
        }
        return [updated, ...prev];
      });
      setSaveStatus('saved');
      setTimeout(() => setSaveStatus('idle'), 2000);
    } catch {
      setSaveStatus('idle');
    }
  }, 1200);

  // 清空草稿
  const handleClear = useCallback(async () => {
    if (!selectedTemplate) return;
    const remote = drafts.find((d) => d.template_key === selectedTemplate);
    if (remote) {
      try {
        await deleteGeneralDraft(remote.id);
      } catch { /* ignore */ }
    }
    clearLocalDraft(selectedTemplate);
    setDrafts((prev) => prev.filter((d) => d.template_key !== selectedTemplate));
    setDraftHTML('');
    setSelectedTemplate(null);
    queueMicrotask(() => setSelectedTemplate(selectedTemplate));
  }, [selectedTemplate, drafts]);

  // 进入编辑模式
  if (selectedTemplate) {
    const tpl = TEMPLATES.find((t) => t.key === selectedTemplate);
    return (
      <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] p-3 gap-3 text-stone-800">
        <Sidebar active={active} onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

        <main className="flex-1 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
          {/* 顶栏 */}
          <div className="h-14 px-5 border-b border-stone-200/70 flex items-center justify-between shrink-0">
            <button
              onClick={() => setSelectedTemplate(null)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-stone-600 hover:bg-stone-100 hover:text-stone-900 transition"
            >
              <ArrowLeft size={14} />
              返回模板
            </button>
            <div className="text-xs text-stone-400">
              {saveStatus === 'saving' && '保存中…'}
              {saveStatus === 'saved' && '已自动保存'}
              {saveStatus === 'idle' && '内容自动保存到云端'}
            </div>
            <button
              onClick={handleClear}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-rose-600 hover:bg-rose-50 transition"
              title="清空当前模板的草稿"
            >
              <Trash2 size={14} />
              清空
            </button>
          </div>

          {/* 编辑器 */}
          <div className="flex-1 min-h-0">
            <LightweightEditor
              key={selectedTemplate}
              templateKey={selectedTemplate}
              templateLabel={tpl?.title ?? '通用写作'}
              initialHTML={draftHTML}
              onContentChange={persistDebounced}
            />
          </div>
        </main>
      </div>
    );
  }

  // 模板选择页
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] p-3 gap-3 text-stone-800">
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
            选模板进入编辑器，选区扩写 / 缩写 / 润色 / 重写一键就有。
          </p>
        </div>

        {/* Template grid */}
        <div className="flex-1 overflow-y-auto px-8 py-6">
          <div className="text-sm font-semibold text-stone-700 mb-4">选择一个模板开始</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {TEMPLATES.map((tpl) => {
              const Icon = tpl.icon;
              const remoteDraft = drafts.find((d) => d.template_key === tpl.key);
              const hasDraft = Boolean(remoteDraft?.content_html || getLocalDraft(tpl.key));
              return (
                <button
                  key={tpl.key}
                  onClick={() => setSelectedTemplate(tpl.key)}
                  className={`group relative text-left rounded-2xl border border-stone-200/60 px-5 py-5 transition-all ${tpl.cardClass} hover:shadow-md hover:-translate-y-0.5`}
                >
                  <div className={`w-10 h-10 rounded-xl bg-white flex items-center justify-center shadow-sm ${tpl.iconClass}`}>
                    <Icon size={20} />
                  </div>
                  <div className="mt-4 text-sm font-bold text-stone-900">{tpl.title}</div>
                  <p className="mt-1 text-xs text-stone-600 leading-relaxed">{tpl.description}</p>
                  {hasDraft && (
                    <div className="mt-3 inline-flex items-center gap-1 text-[10px] font-medium text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded-full">
                      <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                      有草稿
                    </div>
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
