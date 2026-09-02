/**
 * 作品大纲弹窗：卷分组 + 章节号 + 已写/未写状态。
 * 从 AssistantChatPanel 拆出：纯渲染 + 数据加载在父组件。
 */
import { ListTree, Loader2, X } from 'lucide-react';
import type { Chapter } from '../../../lib/api/chapters';
import type { OutlineNode } from '../../../lib/api/outlines';

interface OutlineModalProps {
  /** null=加载中；有值=大纲树 + 章节列表 */
  data: { nodes: OutlineNode[]; chapters: Chapter[] } | null;
  onClose: () => void;
  /** 跳到创作工作流（大纲可编辑） */
  onOpenWorkflow?: () => void;
}

export default function OutlineModal({ data, onClose, onOpenWorkflow }: OutlineModalProps) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 p-4"
      onClick={onClose}
    >
      <div
        className="flex max-h-[80vh] w-full max-w-lg flex-col rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface,#fdfcf7)] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex h-12 shrink-0 items-center gap-3 border-b border-[var(--c-border)] px-5">
          <ListTree size={15} className="text-[var(--c-brand)]" />
          <span className="text-sm font-semibold text-[var(--c-text)]">作品大纲</span>
          <span className="text-[11px] text-[var(--c-text-mute)]">
            {data
              ? `${data.chapters.length} 章 · 已写 ${data.chapters.filter((c) => (c.novel_content || '').trim()).length} 章`
              : ''}
          </span>
          <button
            onClick={onClose}
            className="ml-auto text-[var(--c-text-mute)] transition hover:text-[var(--c-text-soft)]"
          >
            <X size={16} />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-5 py-4">
          {data === null ? (
            <div className="flex h-32 items-center justify-center text-[var(--c-text-mute)]">
              <Loader2 size={16} className="animate-spin" />
            </div>
          ) : (
            <OutlineTree nodes={data.nodes} chapters={data.chapters} />
          )}
        </div>
        {onOpenWorkflow && (
          <div className="flex h-12 shrink-0 items-center justify-end gap-2 border-t border-[var(--c-border)] px-5">
            <span className="mr-auto text-[10px] text-[var(--c-text-mute)]">大纲在创作工作流里可编辑、可让 AI 修改</span>
            <button
              onClick={() => {
                onClose();
                onOpenWorkflow();
              }}
              className="brand-button inline-flex items-center gap-1 px-3 py-1.5 text-xs"
            >
              <ListTree size={12} /> 去工作流编辑
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

/** 大纲树渲染：卷分组 + 章节号 + 已写/未写状态（叶子顺序=章节号） */
function OutlineTree({ nodes, chapters }: { nodes: OutlineNode[]; chapters: Chapter[] }) {
  const byNum = new Map(chapters.map((c) => [c.chapter_number, c]));
  if (nodes.length === 0) {
    if (chapters.length === 0) {
      return <p className="py-6 text-center text-xs text-[var(--c-text-mute)]">还没有大纲和章节</p>;
    }
    return (
      <ul className="space-y-1">
        {chapters.map((c) => {
          const written = !!(c.novel_content || '').trim();
          return (
            <li key={c.id} className="flex items-center gap-2 text-xs">
              <span className="text-[var(--c-text-mute)] tabular-nums">第{c.chapter_number}章</span>
              <span className="font-medium text-[var(--c-text)]">《{c.title}》</span>
              <span className={`ml-auto shrink-0 ${written ? 'text-[var(--c-brand-hover)]' : 'text-[var(--c-warning)]'}`}>
                {written ? '已写' : '未写'}
              </span>
            </li>
          );
        })}
      </ul>
    );
  }
  const children = new Map<string | null, OutlineNode[]>();
  for (const n of nodes) {
    const key = n.parentId;
    if (!children.has(key)) children.set(key, []);
    children.get(key)!.push(n);
  }
  for (const group of children.values()) {
    group.sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  }
  let idx = 0;
  const rows: React.ReactNode[] = [];
  const walk = (pid: string | null, depth: number) => {
    for (const n of children.get(pid) ?? []) {
      const text = (n.text || '').trim();
      if (!text) continue;
      if (children.has(n.id)) {
        rows.push(
          <div key={n.id} className={`flex items-center gap-1.5 font-semibold text-[var(--c-text)] ${depth ? 'mt-2' : ''}`} style={{ paddingLeft: depth * 14 }}>
            <span className="text-[var(--c-text-mute)]">▍</span>{text.slice(0, 60)}
          </div>,
        );
        walk(n.id, depth + 1);
      } else {
        idx += 1;
        const ch = byNum.get(idx);
        const rawName = text.split(/[:：]/)[0] || '';
        // 去掉大纲文本里的「第N章」前缀，避免与左侧章号重复显示
        const cleanName = rawName.replace(/^第\s*[一二三四五六七八九十百千0-9０-９]+\s*章\s*/, '').trim() || rawName;
        const summary = text.split(/[:：]/).slice(1).join('：') || '';
        const title = ch?.title || cleanName || `第${idx}章`;
        const written = !!(ch?.novel_content || '').trim();
        rows.push(
          <div key={n.id} className="flex items-start gap-2 py-0.5" style={{ paddingLeft: depth * 14 }}>
            <span className="mt-0.5 w-12 shrink-0 text-right text-[10px] tabular-nums text-[var(--c-text-mute)]">第{idx}章</span>
            <span className="min-w-0 flex-1">
              <span className="text-xs font-medium text-[var(--c-text)]">《{title}》</span>
              {summary && <span className="ml-1.5 text-[11px] text-[var(--c-text-mute)]">{summary.slice(0, 40)}</span>}
            </span>
            <span className={`mt-0.5 shrink-0 text-[10px] ${written ? 'text-[var(--c-brand-hover)]' : 'text-[var(--c-warning)]'}`}>
              {written ? '已写' : '未写'}
            </span>
          </div>,
        );
      }
    }
  };
  walk(null, 0);
  return <div className="text-[13px] leading-6">{rows}</div>;
}
