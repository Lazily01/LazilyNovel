import { useEffect, useState } from 'react';
import { Loader2, Workflow, X } from 'lucide-react';
import { listPromptTemplates, type PromptTemplateItem } from '../../../lib/api/promptTemplates';

/**
 * 流程模板选择器（对标白梦/蛙蛙的「工作流模板」）。
 *
 * 与「选择提示词」（风格模板，注入文风层）的区别：流程模板是**任务型指令**，
 * 选中后作为一条消息发给副笔，驱动整本书的推进 —— 一键成书 / 番茄爆款启动 /
 * 补齐细纲 / 去 AI 味精修 等 10 个模板（内容源：docs/WORKFLOW_TEMPLATES.md，
 * 启动时自动入库）。
 */
export default function WorkflowPresetModal({
  onPick,
  onClose,
}: {
  onPick: (content: string, name: string) => void;
  onClose: () => void;
}) {
  const [items, setItems] = useState<PromptTemplateItem[] | null>(null);
  const [preview, setPreview] = useState<PromptTemplateItem | null>(null);

  useEffect(() => {
    listPromptTemplates('public')
      .then((rows) => setItems(rows.filter((r) => (r.tags || '').includes('流程模板'))))
      .catch(() => setItems([]));
  }, []);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4" role="dialog" aria-modal="true">
      <div className="flex max-h-[80vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] shadow-xl">
        <div className="flex shrink-0 items-center gap-2 border-b border-[var(--c-border)] px-4 py-3">
          <Workflow size={14} className="text-[var(--c-brand)]" />
          <h2 className="m-0 text-[13px] font-bold text-[var(--c-text)]">流程模板</h2>
          <span className="text-[10px] text-[var(--c-text-mute)]">选中即作为一条指令发给副笔</span>
          <button type="button" onClick={onClose} className="ml-auto text-[var(--c-text-mute)] transition hover:text-[var(--c-text)]" title="关闭">
            <X size={14} />
          </button>
        </div>

        <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
          <div className="min-h-0 overflow-y-auto border-r border-[var(--c-border)] p-2">
            {items === null ? (
              <div className="flex items-center gap-2 px-2 py-3 text-[11px] text-[var(--c-text-mute)]">
                <Loader2 size={12} className="animate-spin" /> 加载中…
              </div>
            ) : items.length === 0 ? (
              <p className="px-2 py-3 text-[11px] text-[var(--c-text-mute)]">暂无流程模板（启动时自动从 docs/WORKFLOW_TEMPLATES.md 入库）。</p>
            ) : (
              items.map((it) => (
                <button
                  key={it.id}
                  type="button"
                  onMouseEnter={() => setPreview(it)}
                  onFocus={() => setPreview(it)}
                  onClick={() => { onPick(it.content, it.name); onClose(); }}
                  className={`block w-full rounded-md px-2 py-1.5 text-left transition ${
                    preview?.id === it.id ? 'bg-[var(--c-brand-faint)]' : 'hover:bg-[var(--c-surface-soft)]'
                  }`}
                >
                  <span className="block truncate text-[12px] font-semibold text-[var(--c-text)]">{it.name}</span>
                  <span className="mt-0.5 block truncate text-[10px] text-[var(--c-text-mute)]">{it.description}</span>
                </button>
              ))
            )}
          </div>
          <div className="min-h-0 overflow-y-auto px-3 py-2">
            {preview ? (
              <pre className="whitespace-pre-wrap break-words font-sans text-[11px] leading-5 text-[var(--c-text-soft)]">{preview.content}</pre>
            ) : (
              <p className="text-[11px] text-[var(--c-text-mute)]">悬停左侧模板可预览内容。</p>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
