/**
 * 编辑器配置常量与工具 — 从 components/WritePage.tsx 抽出。
 *
 * 拆分目标（G2）：
 * - WritePage.tsx 主体专注于「业务状态 + UI 编排」
 * - 这里集中所有「编辑器引擎层」的常量、纯工具、桥接组件
 *
 * 拆分原则：
 * - 只搬常量和无状态函数 / 桥接组件，不搬业务 hook
 * - 行为完全不变，仅文件位置变化
 * - 这些东西未来 LightweightEditor 也可以引用一部分（避免重复定义）
 */
import { useEffect } from 'react';
import {
  handleCommandNavigation,
  useEditor,
  type EditorInstance,
} from 'novel';
import StarterKit from '@tiptap/starter-kit';
import Placeholder from '@tiptap/extension-placeholder';
import CharacterCount from '@tiptap/extension-character-count';
import InlineSuggestion from '../inlineSuggestion';
import { SlashMenuExtension } from './slashMenu';

/** 编辑器扩展配置：模块级常量保持引用稳定，避免 EditorProvider 因 props 变化重建实例。 */
export const editorExtensions = [
  StarterKit.configure({
    heading: { levels: [1, 2, 3] },
    bulletList: { HTMLAttributes: { class: 'list-disc pl-6' } },
    orderedList: { HTMLAttributes: { class: 'list-decimal pl-6' } },
    blockquote: {
      HTMLAttributes: {
        class: 'border-l-2 border-emerald-300 pl-4 text-stone-600 italic',
      },
    },
    code: { HTMLAttributes: { class: 'bg-stone-100 px-1.5 py-0.5 rounded text-[0.92em]' } },
    codeBlock: false,
  }),
  Placeholder.configure({
    placeholder: ({ node }) =>
      node.type.name === 'heading' ? '章节标题…' : '从这里开始你的故事…',
    emptyEditorClass: 'is-editor-empty',
  }),
  CharacterCount.configure({}),
  InlineSuggestion,
  SlashMenuExtension,
];

/** 编辑器 DOM 配置：模块级常量保持引用稳定。 */
export const editorProps = {
  handleDOMEvents: {
    keydown: (_view: unknown, event: KeyboardEvent) => handleCommandNavigation(event),
  },
  attributes: { class: 'prose-write focus:outline-none' },
};

/** 把 PM 文档位置 [from, to] 转成屏幕坐标,供 AIInlineCard 浮层定位。 */
export function computeSelectionRect(
  editor: EditorInstance,
  from: number,
  to: number,
): { top: number; left: number; width: number } {
  try {
    const start = editor.view.coordsAtPos(from);
    const end = editor.view.coordsAtPos(to);
    const top = Math.max(start.bottom, end.bottom);
    const left = Math.min(start.left, end.left);
    const right = Math.max(start.right, end.right);
    return { top, left, width: Math.max(120, right - left) };
  } catch {
    // 文档结构异常时退化到屏幕中心
    return { top: window.innerHeight / 2 - 200, left: window.innerWidth / 2 - 240, width: 480 };
  }
}

/**
 * 编辑器实例桥接：必须渲染在 EditorContent（tiptap EditorProvider）内部。
 *
 * 为什么需要它：novel 的 EditorContent 用 EditorProvider 管理实例,在
 * React 18 StrictMode 下会经历 create→destroy→create,靠 onCreate 回调
 * 存到的 ref 可能停留在「已销毁实例」上（isDestroyed=true）,导致后续所有
 * editor 命令变成 no-op（替换/插入全部失效）。
 *
 * useEditor() 响应式返回当前活实例,重建后自动更新,是唯一可靠的真相源。
 */
export function EditorInstanceBridge({
  onEditor,
}: {
  onEditor: (editor: EditorInstance | null) => void;
}) {
  const { editor } = useEditor();
  useEffect(() => {
    onEditor(editor ?? null);
    return () => onEditor(null);
  }, [editor, onEditor]);
  return null;
}
