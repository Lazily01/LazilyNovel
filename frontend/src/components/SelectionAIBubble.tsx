import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { Editor as EditorInstance } from '@tiptap/core';
import { PenLine, Maximize2, Minimize2, RefreshCw, MessageCircle, UserRound } from 'lucide-react';
import { toast } from 'sonner';
import type { AIAction } from '../lib/api';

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
  /**
   * 点击「查状态」时触发：把选中文字当作角色名，打开角色现状快照。
   * 只有选中 2-6 字（像角色名）时才显示该按钮。
   */
  onCheckCharacter?: (name: string) => void;
}

interface BubblePos {
  top: number;
  left: number;
  placement: 'above' | 'below';
}

const VIEWPORT_GUTTER = 12;
const BUBBLE_GAP = 8;
const BUBBLE_HEIGHT = 40;
const ESTIMATED_BUBBLE_WIDTH = 840;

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
  { action: 'polish', label: '润色', icon: PenLine, minLen: 8, shortHint: '选中文字太短，至少 8 字才能润色' },
  { action: 'rewrite', label: '重写', icon: RefreshCw, minLen: 8, shortHint: '选中文字太短，至少 8 字才能重写' },
];

/**
 * 选中文字时浮在选区上方的 AI 工具条。
 * - 选区为空 / busy / 未聚焦 → 不显示
 * - 任意动作触发后由父组件设置 busy=true 自动隐藏
 */
export function SelectionAIBubble({ editor, busy, onAction, onAsk, onCheckCharacter }: SelectionAIBubbleProps) {
  const [pos, setPos] = useState<BubblePos | null>(null);
  const [selection, setSelection] = useState<SelectionSnapshot | null>(null);
  const frameRef = useRef<number | null>(null);
  const selLen = selection?.text.replace(/\s+/g, '').length ?? 0;
  // 选中 2-6 个汉字 → 大概率是角色名，提供「查状态」入口
  const looksLikeCharacterName = Boolean(
    onCheckCharacter &&
    selection &&
    /^[\u4e00-\u9fff]{2,6}$/.test(selection.text.trim()),
  );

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
      // Bind to this editor instance. A global selector can point at another
      // editor when a page keeps more than one editor mounted.
      const editorDom = editor?.view.dom ?? null;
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
      if (rect.bottom <= 0 || rect.top >= window.innerHeight) {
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

      // Keep the toolbar inside the viewport. The old implementation always
      // placed it above the selection, which made it disappear at the top of
      // the editor and clip at the left/right edges.
      const bubbleWidth = Math.min(ESTIMATED_BUBBLE_WIDTH, Math.max(0, window.innerWidth - VIEWPORT_GUTTER * 2));
      const halfWidth = bubbleWidth / 2;
      const center = rect.left + rect.width / 2;
      const left = Math.max(
        VIEWPORT_GUTTER + halfWidth,
        Math.min(window.innerWidth - VIEWPORT_GUTTER - halfWidth, center),
      );
      const topEdge = Math.max(VIEWPORT_GUTTER, editorDom?.closest('.wp2-paper')?.getBoundingClientRect().top ?? 0);
      const placeAbove =
        rect.top >= BUBBLE_HEIGHT + BUBBLE_GAP + topEdge ||
        rect.top - topEdge >= window.innerHeight - rect.bottom;
      const placement = placeAbove ? 'above' : 'below';
      const rawTop = placeAbove ? rect.top - BUBBLE_GAP : rect.bottom + BUBBLE_GAP;
      const top = placeAbove
        ? Math.max(topEdge + BUBBLE_HEIGHT, rawTop)
        : Math.min(rawTop, window.innerHeight - VIEWPORT_GUTTER - BUBBLE_HEIGHT);
      setPos({ top, left, placement });
    };

    const scheduleUpdate = () => {
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
      frameRef.current = requestAnimationFrame(() => {
        frameRef.current = null;
        updatePos();
      });
    };
    const onSelectionChange = scheduleUpdate;
    document.addEventListener('selectionchange', onSelectionChange);
    window.addEventListener('scroll', scheduleUpdate, true);
    window.addEventListener('resize', scheduleUpdate);
    updatePos();
    return () => {
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
      document.removeEventListener('selectionchange', onSelectionChange);
      window.removeEventListener('scroll', scheduleUpdate, true);
      window.removeEventListener('resize', scheduleUpdate);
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
  function currentSelection(): SelectionSnapshot | null {
    const sel = window.getSelection();
    if (!editor || !sel?.rangeCount || sel.isCollapsed) return null;
    const range = sel.getRangeAt(0);
    if (!editor.view.dom.contains(range.commonAncestorContainer)) return null;
    const from = editor.view.posAtDOM(range.startContainer, range.startOffset);
    const to = editor.view.posAtDOM(range.endContainer, range.endOffset);
    return from >= 0 && to > from ? { text: sel.toString(), from, to } : null;
  }
  const handleClick = (action: AIAction, minLen: number, shortHint: string) => {
    const selection = currentSelection();
    if (!selection) {
      toast.info('请先选中要处理的文字');
      return;
    }
    if (selection.text.trim().length < minLen) {
      toast.info(shortHint);
      return;
    }
    onAction(action, selection);
  };

  const bubble = (
    <div
      className={
        'wp2-brush fixed z-[70] w-max max-w-[calc(100vw-24px)] flex-nowrap overflow-x-auto ' +
        (pos.placement === 'above' ? '-translate-x-1/2 -translate-y-full' : '-translate-x-1/2')
      }
      style={{ top: pos.top, left: pos.left }}
      // Keep the editor selection when the pointer moves onto the portal.
      onPointerDown={(e) => {
        e.preventDefault();
        e.stopPropagation();
      }}
    >
      <div className="wp2-br-ai">
        <span className="select-none">AI</span>
      </div>
      {ACTIONS.map(({ action, label, icon: Icon, minLen, shortHint }) => {
        const disabled = selLen < minLen;
        return (
          <button
            key={action}
            type="button"
            onClick={() => handleClick(action, minLen, shortHint)}
            title={disabled ? shortHint : label}
            className={`wp2-br-btn ${disabled ? 'off' : ''}`}
          >
            <Icon size={12} />
            <span>{label}</span>
          </button>
        );
      })}
      {onAsk && (
        <>
          {/* 视觉降级的细分割线：一次性变换 vs 多轮对话 */}
          <div className="wp2-br-div" aria-hidden />
          <button
            type="button"
            onClick={() => {
              const selection = currentSelection();
              if (!selection) {
                toast.info('请先选中要询问的文字');
                return;
              }
              onAsk(selection);
            }}
            title="把选中文字作为引用，送到右侧 AI 对话 Tab"
            className="wp2-br-btn ask"
          >
            <MessageCircle size={12} />
            <span>询问</span>
          </button>
        </>
      )}
      {looksLikeCharacterName && onCheckCharacter && selection && (
        <>
          <div className="wp2-br-div" aria-hidden />
          <button
            type="button"
            onClick={() => onCheckCharacter(selection.text.trim())}
            title="查看这个角色的现状快照（上次出场 / 关系 / 伏笔）"
            className="wp2-br-btn role"
          >
            <UserRound size={12} />
            <span>查状态</span>
          </button>
        </>
      )}
    </div>
  );

  return createPortal(bubble, document.body);
}
