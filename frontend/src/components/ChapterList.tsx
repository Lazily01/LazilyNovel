import { Plus, Trash2, PanelLeftClose, PanelLeftOpen } from 'lucide-react';
import type { Chapter } from '../api';

interface Props {
  chapters: Chapter[];
  currentChapterId: number | null;
  collapsed?: boolean;
  onToggleCollapse?: () => void;
  onPick: (chapter: Chapter, index: number) => void;
  onCreate: () => void;
  onDelete?: (chapter: Chapter) => void;
  creating?: boolean;
  showCharCount?: boolean;
}

/**
 * NotebookLM 风章节目录卡片：
 * - 展开：w-56 圆角白卡，自带顶部 header（标题 + 折叠按钮）
 * - 收起：w-10 窄列，只剩展开图标 + 章节数字按钮
 * 写作页和漫画工坊共用此组件，保持完全一致。
 */
export default function ChapterList({
  chapters,
  currentChapterId,
  collapsed = false,
  onToggleCollapse,
  onPick,
  onCreate,
  onDelete,
  creating,
  showCharCount = true,
}: Props) {
  if (collapsed) {
    return (
      <aside className="hidden md:flex w-10 shrink-0 h-full rounded-2xl bg-white border border-stone-200/80 shadow-sm flex-col items-center py-2 gap-1.5">
        <button
          onClick={onToggleCollapse}
          title="展开章节目录"
          className="w-8 h-8 rounded-lg text-stone-500 hover:bg-stone-100 hover:text-stone-900 flex items-center justify-center transition shrink-0"
        >
          <PanelLeftOpen size={15} />
        </button>
        <div className="w-5 h-px bg-stone-200 my-0.5" />
        <div className="flex-1 overflow-y-auto flex flex-col items-center gap-1 w-full px-1">
          {chapters.map((chapter, idx) => {
            const active = chapter.id === currentChapterId;
            return (
              <button
                key={chapter.id}
                onClick={() => onPick(chapter, idx)}
                title={`第 ${chapter.chapter_number} 话`}
                className={`w-8 h-8 rounded-lg text-[11px] font-bold tabular-nums flex items-center justify-center transition shrink-0 ${
                  active
                    ? 'bg-emerald-500 text-white shadow-sm'
                    : 'text-stone-500 hover:bg-stone-100 hover:text-stone-900'
                }`}
              >
                {chapter.chapter_number}
              </button>
            );
          })}
        </div>
        <button
          onClick={onCreate}
          disabled={creating}
          title="新建章节"
          className="w-8 h-8 rounded-lg text-stone-400 hover:bg-emerald-50 hover:text-emerald-600 flex items-center justify-center transition disabled:opacity-40 shrink-0"
        >
          <Plus size={14} />
        </button>
      </aside>
    );
  }

  return (
    <aside className="hidden md:flex w-full h-full rounded-2xl bg-white border border-stone-200/80 shadow-sm flex-col overflow-hidden">
      <div className="px-4 h-12 flex items-center justify-between border-b border-stone-100 shrink-0">
        <div className="flex items-baseline gap-2 min-w-0">
          <span className="text-sm font-semibold text-stone-900">章节目录</span>
          <span className="text-[11px] text-stone-400 tabular-nums">{chapters.length}</span>
        </div>
        {onToggleCollapse && (
          <button
            onClick={onToggleCollapse}
            title="收起章节目录"
            className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition shrink-0"
          >
            <PanelLeftClose size={14} />
          </button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto px-2 py-2">
        {chapters.length === 0 ? (
          <div className="px-2 py-3 text-xs text-stone-400">还没有章节</div>
        ) : (
          chapters.map((chapter, idx) => {
            const active = chapter.id === currentChapterId;
            const charCount = chapter.novel_content?.length ?? 0;
            const status = chapter.novel_content
              ? '已有正文'
              : chapter.messages?.length
              ? '创作中'
              : '未开始';

            return (
              <div key={chapter.id} className="group flex items-center gap-1 mb-0.5">
                <button
                  onClick={() => onPick(chapter, idx)}
                  className={`flex-1 text-left px-3 py-2 rounded-xl text-sm transition ${
                    active
                      ? 'bg-emerald-50 text-emerald-900 font-semibold'
                      : 'text-stone-600 hover:bg-stone-50 hover:text-stone-900'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate">第 {chapter.chapter_number} 话</span>
                    {showCharCount && charCount > 0 && (
                      <span className="text-[10px] text-stone-400 tabular-nums shrink-0">
                        {charCount}
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 truncate text-[11px] text-stone-400">{status}</div>
                </button>
                {onDelete && (
                  <button
                    onClick={() => onDelete(chapter)}
                    title="删除章节"
                    className="opacity-0 group-hover:opacity-100 p-1.5 rounded text-stone-400 hover:bg-rose-50 hover:text-rose-600 transition shrink-0"
                  >
                    <Trash2 size={12} />
                  </button>
                )}
              </div>
            );
          })
        )}
      </div>

      <div className="px-3 py-2 border-t border-stone-100 shrink-0">
        <button
          onClick={onCreate}
          disabled={creating}
          className="w-full flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs text-stone-600 hover:bg-emerald-50 hover:text-emerald-700 transition disabled:opacity-40"
        >
          <Plus size={13} /> {creating ? '新建中…' : '新建章节'}
        </button>
      </div>
    </aside>
  );
}
