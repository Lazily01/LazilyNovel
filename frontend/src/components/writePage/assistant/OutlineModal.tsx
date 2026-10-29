/**
 * 作品大纲弹窗：卷分组 + 章节号 + 已写/未写状态。
 * 从 AssistantChatPanel 拆出：纯渲染 + 数据加载在父组件。
 */
import { ListTree } from 'lucide-react';
import AppModal from '../../shared/AppModal';
import { PopupProgress } from '../../shared/PandaCompanion';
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
    <AppModal title="作品大纲" description={data ? `${data.chapters.length} 章 · 已写 ${data.chapters.filter((c) => (c.novel_content || '').trim()).length} 章` : '正在读取章节与大纲'} onClose={onClose} size="lg"
      footer={onOpenWorkflow && (
        <div className="flex items-center justify-between gap-4">
          <span className="text-xs text-[var(--c-text-soft)]">大纲可在创作工作流中编辑。</span>
          <button onClick={() => { onClose(); onOpenWorkflow(); }} className="popup-primary"><ListTree size={14} />去工作流编辑</button>
        </div>
      )}
    >
      <div className="px-7 py-6">
        {data === null ? <PopupProgress label="正在读取作品大纲…" /> : <OutlineTree nodes={data.nodes} chapters={data.chapters} />}
      </div>
    </AppModal>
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
              <span className={`ml-auto shrink-0 ${written ? 'text-[var(--c-brand-hover)]' : 'text-[var(--c-text-mute)]'}`}>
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
            <span className="mt-0.5 w-12 shrink-0 text-right text-[11px] tabular-nums text-[var(--c-text-mute)]">第{idx}章</span>
            <span className="min-w-0 flex-1">
              <span className="text-xs font-medium text-[var(--c-text)]">《{title}》</span>
              {summary && <span className="ml-1.5 text-[11px] text-[var(--c-text-mute)]">{summary.slice(0, 40)}</span>}
            </span>
            <span className={`mt-0.5 shrink-0 text-[11px] ${written ? 'text-[var(--c-brand-hover)]' : 'text-[var(--c-text-mute)]'}`}>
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
