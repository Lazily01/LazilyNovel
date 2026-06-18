import { useEffect, useState } from 'react';
import type { Editor as EditorInstance } from '@tiptap/core';
import { Sparkles, Wand2, Maximize2, Minimize2, RefreshCw, MessageCircle } from 'lucide-react';
import { toast } from 'sonner';
import type { AIAction } from '../api';

export interface SelectionSnapshot {
  text: string;
  /** 捕获时的 ProseMirror 位置，直接使用，避免点击后 DOM re-render 导致 posAtDOM 失效 */
  from: number;
  to: number;
}

interface SelectionAIBubbleProps {
  editor: EditorInstance | null;
  /** 当前是否有 AI 任务在跑，跑的时候应该隐藏气泡 */
  busy: boolean;
  onAction: (action: AIAction, selection: SelectionSnapshot) => void;
  /**
   * 点击「询问」按钮时触发：把选中的文字作为引用，送入右侧栏 AI 对话 Tab。
   * 不是 AIAction 的一部分（那 4 个是一次性变换，对话是多轮）。
   * 父组件如未提供，按钮就不渲染（向后兼容）。
   */
  onAsk?: (selection: SelectionSnapshot) => void;
}

interface BubblePos {
  top: number;
  left: number;
}

const ACTIONS: {
  action: AIAction;
  label: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  /** 触发该动作所需的最小字符数（中文计为 1）。低于该值时按钮置灰。 */
  minLen: number;
  /** 不足最小字数时点击的提示 */
  shortHint: string;
}[] = [
  { action: 'longer', label: '扩写', icon: Maximize2, minLen: 8, shortHint: '选中文字太短，至少 8 字才能扩写' },
  { action: 'shorter', label: '缩写', icon: Minimize2, minLen: 30, shortHint: '选中文字太短，至少 30 字才能缩写' },
  { action: 'polish', label: '润色', icon: Wand2, minLen: 8, shortHint: '选中文字太短，至少 8 字才能润色' },
  { action: 'rewrite', label: '重写', icon: RefreshCw, minLen: 8, shortHint: '选中文字太短，至少 8 字才能重写' },
];

/**
 * 选中文字时浮在选区上方的 AI 工具条。
 * - 选区为空 / busy / 未聚焦 → 不显示
 * - 任意动作触发后由父组件设置 busy=true 自动隐藏
 */
export function SelectionAIBubble({ editor, busy, onAction, onAsk }: SelectionAIBubbleProps) {
  const [pos, setPos] = useState<BubblePos | null>(null);
  const [selection, setSelection] = useState<SelectionSnapshot | null>(null);
  const selLen = selection?.text.replace(/\s+/g, '').length ?? 0;

  useEffect(() => {
    const updatePos = () => {
      if (busy) {
        setPos(null);
        setSelection(null);
        return;
      }
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0 || sel.isCollapsed) {
        setPos(null);
        setSelection(null);
        return;
      }
      const range = sel.getRangeAt(0);
      const editorDom = document.querySelector('.prose-write');
      if (!editorDom || !editorDom.contains(range.commonAncestorContainer)) {
        setPos(null);
        setSelection(null);
        return;
      }
      const rect = range.getBoundingClientRect();
      if (!rect || (rect.top === 0 && rect.left === 0)) {
        setPos(null);
        setSelection(null);
        return;
      }
      // 捕获时立即把 DOM range 转成 PM 位置：
      // 此刻 DOM 选区完全正确，且早于点击后的 re-render，posAtDOM 最可靠。
      // 不能用 editor.state.selection——DOM 的 selectionchange 早于 PM state 同步，会读到旧值。
      let pmFrom = 0;
      let pmTo = 0;
      if (editor) {
        try {
          const f = editor.view.posAtDOM(range.startContainer, range.startOffset);
          const t = editor.view.posAtDOM(range.endContainer, range.endOffset);
          if (f !== -1 && t !== -1 && f !== t) {
            pmFrom = Math.min(f, t);
            pmTo = Math.max(f, t);
          }
        } catch {
          // posAtDOM 异常时降级到 0,0
        }
      }
      setSelection({
        text: sel.toString(),
        from: pmFrom,
        to: pmTo,
      });
      setPos({ top: rect.top - 8, left: rect.left + rect.width / 2 });
    };

    const onSelectionChange = () => requestAnimationFrame(updatePos);
    document.addEventListener('selectionchange', onSelectionChange);
    window.addEventListener('scroll', updatePos, true);
    window.addEventListener('resize', updatePos);
    updatePos();
    return () => {
      document.removeEventListener('selectionchange', onSelectionChange);
      window.removeEventListener('scroll', updatePos, true);
      window.removeEventListener('resize', updatePos);
    };
  }, [busy, editor]);

  // Esc 取消选区
  useEffect(() => {
    if (!pos || !editor) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        editor.commands.blur();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [pos, editor]);

  if (!pos) return null;

  /**
   * 点击 AI 动作前，先把当前 DOM 选区同步到 ProseMirror state，
   * 否则 handleAI 读到的 selection 可能是过期的 {1,1,empty}。
   */
  const handleClick = (action: AIAction, minLen: number, shortHint: string) => {
    if (!selection) {
      toast.info('请先选中要处理的文字');
      return;
    }
    if (selLen < minLen) {
      toast.info(shortHint);
      return;
    }
    onAction(action, selection);
  };

  return (
    <div
      className="fixed z-40 -translate-x-1/2 -translate-y-full rounded-full border border-amber-900/10 bg-white/95 px-1.5 py-1 shadow-lg backdrop-blur-sm flex items-center gap-0.5"
      style={{ top: pos.top, left: pos.left }}
      // 阻止选区因点击工具条而丢失
      onMouseDown={(e) => e.preventDefault()}
    >
      <div className="flex items-center gap-1 pl-1.5 pr-2 text-xs text-violet-500">
        <Sparkles size={12} />
        <span className="select-none font-medium">AI</span>
      </div>
      {ACTIONS.map(({ action, label, icon: Icon, minLen, shortHint }) => {
        const disabled = selLen < minLen;
        return (
          <button
            key={action}
            type="button"
            onClick={() => handleClick(action, minLen, shortHint)}
            title={disabled ? shortHint : label}
            className={
              'flex items-center gap-1 rounded-full px-2.5 py-1 text-xs transition ' +
              (disabled
                ? 'text-stone-300 cursor-not-allowed'
                : 'text-stone-600 hover:bg-amber-50 hover:text-amber-700')
            }
          >
            <Icon size={12} />
            <span>{label}</span>
          </button>
        );
      })}
      {onAsk && (
        <>
          {/* 视觉降级的细分割线：一次性变换 vs 多轮对话 */}
          <div className="mx-1 h-4 w-px bg-stone-200" aria-hidden />
          <button
            type="button"
            onClick={() => {
              if (!selection) {
                toast.info('请先选中要询问的文字');
                return;
              }
              onAsk(selection);
            }}
            title="把选中文字作为引用，送到右侧 AI 对话 Tab"
            className="flex items-center gap-1 rounded-full px-2.5 py-1 text-xs text-stone-500 hover:bg-emerald-50 hover:text-emerald-700 transition"
          >
            <MessageCircle size={12} />
            <span>询问</span>
          </button>
        </>
      )}
    </div>
  );
}
