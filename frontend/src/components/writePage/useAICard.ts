/**
 * AI 卡片交互 hook。
 *
 * 从 WritePage.tsx 提取：管理 aiBusy / aiCard / hasSelection 状态，
 * 以及 handleAI / handleAbortAI / handleAiCardReplace / handleAiCardInsertAfter。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { Fragment, Slice } from '@tiptap/pm/model';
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
  chapterId: number;
  /** API Key 缺失时回调（弹设置弹窗） */
  onMissingKey: () => void;
}

// 用文档节点替换，避免把模型文字解释为 HTML 或吞掉段落边界。
export function insertSelectionText(ed: EditorInstance, from: number, to: number, text: string, after = false) {
  const { schema, tr } = ed.state;
  const clean = text.trim().replace(/([。！？!?])\1+/g, '$1');
  const lines = clean.split(/\r?\n+/).filter(line => line.trim());
  if (!lines.length) return;
  if (after) lines.unshift('');
  const blocks = lines.map(line => schema.nodes.paragraph.create(null, line ? schema.text(line) : null));
  const slice = new Slice(Fragment.fromArray(blocks), 1, 1);
  let finalTr = tr.replaceRange(after ? to : from, to, slice);
  // 选区边界恰好落在句末标点前/后时，清掉跨段落边界的重复标点（如 '。。'）
  const checkPos = after ? to + 2 : from + clean.length + 1;
  const around = finalTr.doc.textBetween(Math.max(0, checkPos - 2), Math.min(finalTr.doc.content.size, checkPos + 2), '');
  const dup = around.match(/([。！？!?])\1/);
  if (dup) {
    const idx = Math.max(0, checkPos - 2) + around.indexOf(dup[0]) + 1;
    finalTr = finalTr.delete(idx, idx + 1);
  }
  ed.view.dispatch(finalTr.scrollIntoView());
  ed.view.focus();
}

const notifiedInterruptKeys = new Set<string>();

export function useAICard({ editorRef, lastPMSelectionRef, aiWriter, storyId, chapterId, onMissingKey }: Opts) {
  const streamKey = 'lz:continuation:' + storyId + ':' + chapterId;
  const activeKey = useRef<string | null>(null);
  const clearMarker = useCallback(() => {
    if (!activeKey.current) return;
    try { sessionStorage.removeItem(activeKey.current); } catch { /* 本地存储不可用 */ }
    activeKey.current = null;
  }, []);
  // 挂载时消费中断标记；notifiedInterruptKeys 挡住 StrictMode 双跑重复弹，
  // 但真实刷新（全新 JS 上下文）能正常弹出提醒。
  useEffect(() => {
    try {
      if (sessionStorage.getItem(streamKey) && activeKey.current !== streamKey) {
        sessionStorage.removeItem(streamKey);
        if (!notifiedInterruptKeys.has(streamKey)) {
          notifiedInterruptKeys.add(streamKey);
          toast.info('上次续写中断了，已保留已保存的内容。核对末段后可点「续写正文」继续。', { duration: 10000 });
        }
      }
    } catch { /* 本地存储不可用 */ }
  }, [streamKey]);
  // 卸载只取消本地流，绝不删除中断标记；否则刷新页面时浏览器卸载组件把标记清了，
  // 新页面挂载读不到标记自然弹不出「上次续写中断了」。
  const abortRef = useRef(aiWriter.abort);
  abortRef.current = aiWriter.abort;
  useEffect(() => () => {
    abortRef.current();
  }, []);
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
      if (!fullText) { toast.info('当前章节还没有正文，先写几句话再让懒懒续写吧'); return; }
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
      activeKey.current = streamKey;
      try { sessionStorage.setItem(streamKey, '1'); } catch { /* 本地存储不可用 */ }
      aiWriter.start({
        action, storyId, text: selectedText, context: contextText, range: undefined,
        onWarning: (message) => toast.warning('设定可能写岔了', { description: message, duration: 9000 }),
        onDone: () => { clearMarker(); setAiBusy(null); },
        onError: (message) => { clearMarker(); setAiBusy(null); toast.error('AI 调用失败', { description: message }); },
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
  }, [streamKey, clearMarker, aiBusy, ensureTextApiKey, aiWriter, editorRef, lastPMSelectionRef]);

  const handleAbortAI = useCallback(() => { aiWriter.abort(); clearMarker(); setAiBusy(null); }, [aiWriter, clearMarker]);

  // ── AI 卡片回调 ──
  const handleAiCardReplace = useCallback((text: string, range: { from: number; to: number }) => {
    const ed = editorRef.current;
    if (!ed) { setAiCard(null); return; }
    const docSize = ed.state.doc.content.size;
    const safeFrom = Math.max(0, Math.min(range.from, docSize));
    const safeTo = Math.max(safeFrom, Math.min(range.to, docSize));
    if (safeTo > safeFrom && safeFrom === range.from && safeTo === range.to) {
      const selected = ed.state.doc.textBetween(safeFrom, safeTo, '\n');
      if (aiCard && selected.replace(/\s/g, '') !== aiCard.selectedText.replace(/\s/g, '')) {
        toast.warning('原选区已变化，请重新选择后再替换');
        return;
      }
      insertSelectionText(ed, safeFrom, safeTo, text);
    } else {
      toast.warning('原选区已变化，请重新选择后再替换');
      return;
    }
    lastPMSelectionRef.current = null;
    setAiCard(null);
  }, [aiCard, editorRef, lastPMSelectionRef]);

  const handleAiCardInsertAfter = useCallback((text: string, range: { from: number; to: number }) => {
    const ed = editorRef.current;
    if (ed) {
      const docSize = ed.state.doc.content.size;
      const safeTo = Math.max(0, Math.min(range.to, docSize));
      insertSelectionText(ed, safeTo, safeTo, text, true);
    }
    lastPMSelectionRef.current = null;
    setAiCard(null);
  }, [editorRef, lastPMSelectionRef]);

  const closeAiCard = useCallback(() => setAiCard(null), []);

  /** 切章时重置 AI 状态：只取消本地流，不删 sessionStorage 中断标记（仅完成/手动停止才清） */
  const resetAIState = useCallback(() => {
    aiWriter.abort();
    activeKey.current = null;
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
