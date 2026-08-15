import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Feather, Loader2, Plus, Trash2 } from 'lucide-react';
import {
  listGeneralDrafts,
  upsertGeneralDraft,
  deleteGeneralDraft,
  type GeneralDraft,
} from '../lib/api/generalDrafts';
import Sidebar, { type SidebarKey } from './Sidebar';

interface Props {
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
}

export default function ShortWritePage({ onOpenApiKey, onNavigate }: Props) {
  const [drafts, setDrafts] = useState<GeneralDraft[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [templateKey, setTemplateKey] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const list = await listGeneralDrafts();
        setDrafts(list);
        if (list.length > 0) openDraft(list[0]);
      } catch {
        /* 后端不可用时保持空状态 */
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const openDraft = (d: GeneralDraft) => {
    setActiveId(d.id);
    setTemplateKey(d.template_key);
    setTitle(d.title);
    setContent(d.content_html || '');
  };

  const handleNew = () => {
    setActiveId(null);
    setTemplateKey(`short-${Date.now()}`);
    setTitle('');
    setContent('');
  };

  const handleSave = async () => {
    if (!templateKey) return;
    setSaving(true);
    try {
      const saved = await upsertGeneralDraft(templateKey, {
        content_html: content,
        title: title.trim() || undefined,
      });
      setActiveId(saved.id);
      setDrafts((prev) => [saved, ...prev.filter((d) => d.id !== saved.id)]);
      toast.success('已保存');
    } catch (err: unknown) {
      toast.error('保存失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await deleteGeneralDraft(id);
      setDrafts((prev) => prev.filter((d) => d.id !== id));
      if (activeId === id) handleNew();
      toast.success('已删除');
    } catch (err: unknown) {
      toast.error('删除失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    }
  };

  const wordCount = content.replace(/\s+/g, '').length;

  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
      <Sidebar active="short" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <div className="flex-1 flex flex-col min-w-0 rounded-xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
        <header className="h-16 px-6 flex items-center justify-between shrink-0 border-b border-stone-200">
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-black text-stone-900">短篇写作</h1>
            <span className="text-xs text-stone-400">轻量写作，一次成稿</span>
          </div>
          <button
            onClick={handleNew}
            className="brand-button inline-flex items-center gap-1.5 px-4 py-2 text-xs"
          >
            <Plus size={13} /> 新建
          </button>
        </header>

        <div className="flex-1 flex min-h-0">
          <aside className="w-60 shrink-0 border-r border-stone-200 overflow-y-auto">
            {loading ? (
              <div className="p-8 flex items-center justify-center text-stone-400">
                <Loader2 size={16} className="animate-spin" />
              </div>
            ) : drafts.length === 0 ? (
              <div className="p-8 text-center text-xs text-stone-400">还没有草稿，点右上角新建</div>
            ) : (
              drafts.map((d) => (
                <div
                  key={d.id}
                  onClick={() => openDraft(d)}
                  className={`group px-4 py-3 cursor-pointer border-b border-stone-100 transition ${
                    activeId === d.id ? 'bg-emerald-50/60' : 'hover:bg-stone-50'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-medium text-stone-800 truncate">{d.title || '未命名'}</span>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDelete(d.id);
                      }}
                      className="opacity-0 group-hover:opacity-100 text-stone-300 hover:text-rose-500 transition shrink-0"
                      title="删除"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                  <div className="mt-1 text-[11px] text-stone-400">{d.word_count} 字</div>
                </div>
              ))
            )}
          </aside>

          <main className="flex-1 flex flex-col min-w-0">
            <div className="px-6 pt-5 pb-3 border-b border-stone-100 shrink-0">
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="短篇标题"
                className="w-full text-lg font-bold text-stone-900 placeholder-stone-300 outline-none bg-transparent"
              />
            </div>
            <div className="flex-1 min-h-0 flex flex-col">
              <textarea
                value={content}
                onChange={(e) => setContent(e.target.value)}
                placeholder="开始写…"
                className="flex-1 resize-none px-6 py-5 text-[15px] leading-8 text-stone-700 placeholder-stone-300 outline-none"
              />
              <div className="h-12 px-6 flex items-center justify-between border-t border-stone-100 shrink-0">
                <span className="flex items-center gap-1.5 text-xs text-stone-400">
                  <Feather size={12} /> {wordCount} 字
                </span>
                <button
                  onClick={handleSave}
                  disabled={saving || !templateKey}
                  className="brand-button px-4 py-1.5 text-xs disabled:opacity-40"
                >
                  {saving ? '保存中…' : '保存'}
                </button>
              </div>
            </div>
          </main>
        </div>
      </div>
    </div>
  );
}
