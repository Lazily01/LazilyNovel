/**
 * AI 卡片交互 hook。
 *
 * 从 WritePage.tsx 提取：管理 aiBusy / aiCard / hasSelection 状态，
 * 以及 handleAI / handleAbortAI / handleAiCardReplace / handleAiCardInsertAfter。
 */
import { useCallback, useState } from 'react';
import type { RefObject } from 'react';
import { toast } from 'sonner';
import type { EditorInstance } from 'novel';
import { type AIAction } from '../../lib/api';
import { authStore } from '../../lib/auth/authStore';
import { type SelectionSnapshot } from '../SelectionAIBubble';
import { computeSelectionRect } from './editorConfig';
import type { useAIWriter } from '../../hooks/useAIWriter';

export interface AICardState {
  action: AIAction;
  selectedText: string;
  context: string;
  range: { from: number; to: number };
  anchorRect: { top: number; left: number; width: number };
}

interface Opts {
  editorRef: RefObject<EditorInstance | null>;
  lastPMSelectionRef: RefObject<{ from: number; to: number } | null>;
  aiWriter: ReturnType<typeof useAIWriter>;
  /** 作品 ID：服务端据此注入 canon 约束与本章目标字数 */
  storyId: number;
  /** API Key 缺失时回调（弹设置弹窗） */
  onMissingKey: () => void;
}

export function useAICard({ editorRef, lastPMSelectionRef, aiWriter, storyId, onMissingKey }: Opts) {
  const [aiBusy, setAiBusy] = useState<AIAction | null>(null);
  const [aiCard, setAiCard] = useState<AICardState | null>(null);
  const [hasSelection, setHasSelection] = useState(false);

  // ── API key check ──
  const ensureTextApiKey = useCallback((): boolean => {
    const user = authStore.getState().user;
    if (user?.has_active_text_endpoint) return true;
    onMissingKey();
    return false;
  }, [onMissingKey]);

  // ── AI 主入口 ──
  const handleAI = useCallback(async (action: AIAction, selectionSnapshot?: SelectionSnapshot) => {
    const editor = editorRef.current;
    if (!editor || aiBusy) return;
    if (!ensureTextApiKey()) return;

    let selectedText = '';
    let contextText = '';
    let from = editor.state.selection.from;
    let to = editor.state.selection.to;

    if (action === 'continue') {
      const fullText = editor.getText().trim();
      if (!fullText) { toast.info('当前章节还没有正文，先写几句话再让 AI 续写吧'); return; }
      if (fullText.replace(/\s+/g, '').length < 15) { toast.info('正文太短，请先写至少 15 个字让 AI 了解风格'); return; }
      contextText = fullText.slice(Math.max(0, fullText.length - 1500));
    } else {
      let resolved = false;
      if (selectionSnapshot && selectionSnapshot.from !== selectionSnapshot.to) {
        from = selectionSnapshot.from; to = selectionSnapshot.to;
        selectedText = selectionSnapshot.text; resolved = true;
      }
      if (!resolved && lastPMSelectionRef.current && lastPMSelectionRef.current.from !== lastPMSelectionRef.current.to) {
        from = lastPMSelectionRef.current.from; to = lastPMSelectionRef.current.to;
        const docSize = editor.state.doc.content.size;
        if (from <= docSize && to <= docSize) { selectedText = editor.state.doc.textBetween(from, to, '\n'); resolved = true; }
      }
      if (!resolved) {
        if (from === to) { toast.info('请先选中要处理的文字'); return; }
        selectedText = editor.state.doc.textBetween(from, to, '\n');
      }
      if (!selectedText.trim()) { toast.info('选中的内容是空白'); return; }
    }

    if (action === 'continue') {
      setAiBusy(action);
      aiWriter.start({
        action, storyId, text: selectedText, context: contextText, range: undefined,
        onWarning: (message) => toast.warning('设定可能写岔了', { description: message, duration: 9000 }),
        onDone: () => setAiBusy(null),
        onError: (message) => { setAiBusy(null); toast.error('AI 调用失败', { description: message }); },
      });
      return;
    }

    const anchorRect = computeSelectionRect(editor, from, to);
    const docSize = editor.state.doc.content.size;
    const contextBefore = Math.max(0, from - 500);
    const contextAfter = Math.min(docSize, to + 500);
    const beforeText = editor.state.doc.textBetween(contextBefore, from, '\n');
    const afterText = editor.state.doc.textBetween(to, contextAfter, '\n');
    const selectionContext = [beforeText, afterText].filter(Boolean).join('\n');
    setAiCard({ action, selectedText, context: selectionContext, range: { from, to }, anchorRect });
  }, [aiBusy, ensureTextApiKey, aiWriter, editorRef, lastPMSelectionRef]);

  const handleAbortAI = useCallback(() => { aiWriter.abort(); setAiBusy(null); }, [aiWriter]);

  // ── AI 卡片回调 ──
  const handleAiCardReplace = useCallback((text: string, range: { from: number; to: number }) => {
    const ed = editorRef.current;
    if (!ed) { setAiCard(null); return; }
    const docSize = ed.state.doc.content.size;
    const safeFrom = Math.max(0, Math.min(range.from, docSize));
    const safeTo = Math.max(safeFrom, Math.min(range.to, docSize));
    if (safeTo > safeFrom && safeTo <= docSize) {
      ed.chain().focus().insertContentAt({ from: safeFrom, to: safeTo }, text).run();
    } else {
      toast.info('原文已被修改，替换内容已插入到光标位置');
      const cursor = ed.state.selection.from;
      ed.chain().focus().insertContentAt(cursor, text).run();
    }
    lastPMSelectionRef.current = null;
    setAiCard(null);
  }, [editorRef, lastPMSelectionRef]);

  const handleAiCardInsertAfter = useCallback((text: string, range: { from: number; to: number }) => {
    const ed = editorRef.current;
    if (ed) {
      const docSize = ed.state.doc.content.size;
      const safeTo = Math.max(0, Math.min(range.to, docSize));
      ed.chain().focus().setTextSelection({ from: safeTo, to: safeTo }).insertContent(`\n\n${text}`).run();
    }
    lastPMSelectionRef.current = null;
    setAiCard(null);
  }, [editorRef, lastPMSelectionRef]);

  const closeAiCard = useCallback(() => setAiCard(null), []);

  /** 切章时重置 AI 状态 */
  const resetAIState = useCallback(() => {
    aiWriter.abort();
    setAiBusy(null);
    setAiCard(null);
  }, [aiWriter]);

  return {
    aiBusy,
    aiCard,
    hasSelection,
    setHasSelection,
    ensureTextApiKey,
    handleAI,
    handleAbortAI,
    handleAiCardReplace,
    handleAiCardInsertAfter,
    closeAiCard,
    resetAIState,
  };
}
