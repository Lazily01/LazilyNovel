import { useEffect, useState } from 'react';
import { listPromptTemplates, type PromptTemplateItem } from '../../lib/api/promptTemplates';
import AppModal from '../shared/AppModal';
import { PopupProgress } from '../shared/PandaCompanion';

/** 先预览任务指令，再明确发送到副笔。 */
export default function WorkflowPresetModal({ onPick, onClose }: {
  onPick: (content: string, name: string) => void;
  onClose: () => void;
}) {
  const [items, setItems] = useState<PromptTemplateItem[]>([]);
  const [preview, setPreview] = useState<PromptTemplateItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(false);
    listPromptTemplates('public').then((rows) => {
      if (!active) return;
      const templates = rows.filter((r) => (r.tags || '').includes('流程模板'));
      setItems(templates);
      setPreview(templates[0] ?? null);
    }).catch(() => { if (active) setError(true); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [reload]);

  return (
    <AppModal title="流程模板" description="先读一遍指令，选好后交给副笔执行。" mascot size="3xl" className="popup-workflow" onClose={onClose}
      footer={
        <div className="flex items-center justify-between gap-4">
          <span className="text-xs leading-6 text-stone-500">发送后会调用对话中选定的模型。</span>
          <button className="popup-primary" disabled={!preview || loading || error} onClick={() => {
            if (preview) { onPick(preview.content, preview.name); onClose(); }
          }}>使用此模板并发送</button>
        </div>
      }
    >
      {loading ? <PopupProgress label="正在读取流程模板…" /> : error ? (
        <div className="p-7" role="alert"><p className="text-sm text-red-700">模板加载失败。</p><button className="popup-secondary mt-4" onClick={() => setReload((n) => n + 1)}>重新读取</button></div>
      ) : items.length === 0 ? (
        <p className="p-8 text-sm text-stone-500">还没有可用的流程模板。</p>
      ) : (
        <div className="popup-template-grid">
          <nav aria-label="流程模板列表" className="popup-template-list">
            {items.map((it) => (
              <button key={it.id} aria-pressed={preview?.id === it.id} onClick={() => setPreview(it)}>
                <span className="block text-sm font-semibold">{it.name}</span>
                <span className="mt-1 block text-xs leading-6 text-stone-500">{it.description}</span>
              </button>
            ))}
          </nav>
          <section className="p-6" aria-label="模板指令预览">
            <h3 className="font-display text-lg mb-4">{preview?.name}</h3>
            <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-7 text-[var(--c-text-soft)]">{preview?.content}</pre>
          </section>
        </div>
      )}
    </AppModal>
  );
}
