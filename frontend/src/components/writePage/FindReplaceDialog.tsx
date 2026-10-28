/**
 * 章节内查找替换弹窗（仿 ProcessOn：搜索 / 替换 双选项卡）。
 *
 * 作用于当前编辑器章节：查找内容实时计数，上一处/下一处在编辑器里
 * 高亮跳转，替换与全部替换直接改写正文（触发正常自动保存）。
 */
import { useEffect, useRef, useState } from 'react';
import { Dialog } from 'radix-ui';
import { ChevronDown, ChevronUp, X } from 'lucide-react';
import { toast } from 'sonner';
import type { Editor as EditorInstance } from '@tiptap/core';
import '../shared/app-modal.css';

interface Props {
  editor: EditorInstance | null;
  open: boolean;
  onClose: () => void;
}

interface Match {
  /** ProseMirror 文档位置 */
  from: number;
  to: number;
}

/** 在各文本块内计算真实位置；段落边界不能用一个换行符代替。 */
function collectMatches(editor: EditorInstance, needle: string): Match[] {
  const matches: Match[] = [];
  if (!needle) return matches;
  editor.state.doc.descendants((node, pos) => {
    if (!node.isTextblock) return;
    const plain = node.textBetween(0, node.content.size, '', '\uFFFC');
    let idx = 0;
    while ((idx = plain.indexOf(needle, idx)) !== -1) {
      matches.push({ from: pos + 1 + idx, to: pos + 1 + idx + needle.length });
      idx += needle.length;
    }
    return false;
  });
  return matches;
}

export default function FindReplaceDialog({ editor, open, onClose }: Props) {
  const [tab, setTab] = useState<'search' | 'replace'>('search');
  const [findText, setFindText] = useState('');
  const [replaceText, setReplaceText] = useState('');
  const [matches, setMatches] = useState<Match[]>([]);
  const [active, setActive] = useState<Match | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);

  // 每次打开都从干净状态开始
  useEffect(() => {
    if (!open) return;
    setTab('search');
    setFindText('');
    setReplaceText('');
    setMatches([]);
    setActive(null);
  }, [open]);

  // 查找内容变化 → 实时搜索计数
  useEffect(() => {
    if (!open || !editor) return;
    const refresh = () => {
      setMatches(collectMatches(editor, findText));
      setActive(null);
    };
    refresh();
    editor.on('update', refresh);
    return () => { editor.off('update', refresh); };
  }, [findText, open, editor]);

  const focusMatch = (m: Match) => {
    if (!editor) return;
    editor.chain().focus().setTextSelection({ from: m.from, to: m.to }).scrollIntoView().run();
    setActive(m);
  };

  const goFirst = () => {
    if (matches.length > 0) focusMatch(matches[0]);
  };

  const goNext = () => {
    if (!editor || matches.length === 0) return;
    const cursor = active ? active.to : editor.state.selection.to;
    focusMatch(matches.find((m) => m.from >= cursor) ?? matches[0]);
  };

  const goPrev = () => {
    if (!editor || matches.length === 0) return;
    const cursor = active ? active.from : editor.state.selection.from;
    focusMatch([...matches].reverse().find((m) => m.to <= cursor) ?? matches[matches.length - 1]);
  };

  const replaceOne = () => {
    if (!editor || matches.length === 0) {
      toast.info('没有可替换的内容');
      return;
    }
    const m = active ?? matches[0];
    const chain = editor.chain().focus();
    if (replaceText) chain.insertContentAt({ from: m.from, to: m.to }, { type: 'text', text: replaceText });
    else chain.deleteRange({ from: m.from, to: m.to });
    chain.run();
    // 内容变了重新收集，并继续定位到下一处
    const ms = collectMatches(editor, findText);
    setMatches(ms);
    const next = ms.find((x) => x.from >= m.from + Math.max(1, replaceText.length));
    if (next) focusMatch(next);
    else setActive(null);
  };

  const replaceAll = () => {
    if (!editor || matches.length === 0) {
      toast.info('没有可替换的内容');
      return;
    }
    // 从后往前替换，前面的位置不受影响
    const sorted = [...matches].sort((a, b) => b.from - a.from);
    const chain = editor.chain().focus();
    for (const m of sorted) {
      if (replaceText) chain.insertContentAt({ from: m.from, to: m.to }, { type: 'text', text: replaceText });
      else chain.deleteRange({ from: m.from, to: m.to });
    }
    chain.run();
    setMatches(collectMatches(editor, findText));
    setActive(null);
  };

  if (!open) return null;

  const inputCls =
    'flex-1 min-w-0 rounded-lg bg-[var(--c-surface-soft)] px-3 py-2 text-sm text-[var(--c-text)] placeholder:text-stone-400 outline-none focus:ring-1 focus:ring-[var(--popup-accent)] transition';
  const btnCls =
    'px-4 py-1.5 rounded-lg bg-stone-100 text-stone-800 text-sm hover:bg-stone-200 active:bg-stone-300 transition';

  return (
    <Dialog.Root open modal={false} onOpenChange={(value) => { if (!value) onClose(); }}>
      <Dialog.Portal>
      <Dialog.Content
        aria-describedby={undefined}
        className="popup-find app-modal-panel"
        onInteractOutside={(e) => e.preventDefault()}
        onOpenAutoFocus={(e) => { e.preventDefault(); previousFocus.current = document.activeElement as HTMLElement | null; inputRef.current?.focus(); }}
        onCloseAutoFocus={(e) => { e.preventDefault(); if (previousFocus.current?.isConnected) previousFocus.current.focus(); }}
      >
      <Dialog.Title className="sr-only">查找替换</Dialog.Title>
      {/* 选项卡 + 关闭 */}
      <div className="relative flex items-center gap-6 px-6 pt-4 border-b border-stone-100">
        <button
          onClick={() => setTab('search')}
          aria-pressed={tab === 'search'}
          className={`relative pb-2.5 text-sm ${tab === 'search' ? 'font-semibold text-stone-900' : 'text-stone-400 hover:text-stone-600'}`}
        >
          搜索
          {tab === 'search' && <span className="absolute bottom-0 left-0 right-0 h-0.5 bg-[var(--popup-accent)] rounded-full" />}
        </button>
        <button
          onClick={() => setTab('replace')}
          aria-pressed={tab === 'replace'}
          className={`relative pb-2.5 text-sm ${tab === 'replace' ? 'font-semibold text-stone-900' : 'text-stone-400 hover:text-stone-600'}`}
        >
          替换
          {tab === 'replace' && <span className="absolute bottom-0 left-0 right-0 h-0.5 bg-[var(--popup-accent)] rounded-full" />}
        </button>
        <button
          onClick={onClose}
          title="关闭 (Esc)"
          aria-label="关闭查找替换"
          className="absolute right-3 top-2.5 p-1.5 rounded-lg text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition"
        >
          <X size={15} />
        </button>
      </div>

      {/* 输入区 */}
      <div className="px-6 py-4 space-y-3">
        <div className="flex items-center gap-2">
          <label htmlFor="popup-find-text" className="text-sm text-stone-600 whitespace-nowrap">查找内容：</label>
          <div className="relative flex-1 min-w-0">
            <input
              id="popup-find-text"
              ref={inputRef}
              value={findText}
              onChange={(e) => setFindText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  if (e.shiftKey) goPrev();
                  else goNext();
                }
              }}
              placeholder="输入查找内容"
              className={`${inputCls} pr-12 w-full`}
            />
            <span className="absolute right-2 top-1/2 -translate-y-1/2 min-w-[24px] h-5 px-1 rounded bg-stone-200 text-stone-600 text-xs flex items-center justify-center tabular-nums">
              {matches.length}
            </span>
          </div>
        </div>
        {tab === 'replace' && (
          <div className="flex items-center gap-2">
            <label htmlFor="popup-replace-text" className="text-sm text-stone-600 whitespace-nowrap">替换为：</label>
            <input
              id="popup-replace-text"
              value={replaceText}
              onChange={(e) => setReplaceText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') replaceOne();
              }}
              placeholder="输入替换内容"
              className={`${inputCls} w-full`}
            />
          </div>
        )}
      </div>

      {/* 操作区 */}
      <div className="px-6 pb-5 flex items-center justify-center gap-2">
        <button onClick={goPrev} className={`${btnCls} inline-flex items-center gap-1`}>
          <ChevronUp size={13} /> 上一处
        </button>
        <button onClick={goNext} className={`${btnCls} inline-flex items-center gap-1`}>
          <ChevronDown size={13} /> 下一处
        </button>
        {tab === 'search' ? (
          <button onClick={goFirst} className={btnCls}>查找</button>
        ) : (
          <>
            <button onClick={replaceOne} className={btnCls}>替换</button>
            <button onClick={replaceAll} className={btnCls}>全部替换</button>
          </>
        )}
      </div>
      </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
