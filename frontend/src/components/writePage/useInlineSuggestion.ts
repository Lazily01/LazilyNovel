/**
 * 内联智能补全 hook。
 *
 * 从 WritePage.tsx 提取：管理 ghost-text 补全的触发、流式接收、Escape 拒绝追踪与清理。
 * 单一职责：给定编辑器 + 开关状态，暴露 triggerInlineComplete 和 cleanup。
 */
import { useCallback, useEffect, useRef } from 'react';
import type { EditorInstance } from 'novel';
import { streamInlineComplete } from '../../api';

interface Opts {
  editorRef: React.RefObject<EditorInstance | null>;
  enabled: boolean;
  /** API Key 缺失时回调（弹设置弹窗） */
  onMissingKey: () => void;
  /** 关闭补全开关（Key 缺失时自动禁用） */
  onDisable: () => void;
}

export function useInlineSuggestion({ editorRef, enabled, onMissingKey, onDisable }: Opts) {
  const inlineCtrlRef = useRef<AbortController | null>(null);
  const inlineTimerRef = useRef<number | null>(null);
  const lastRejectAtRef = useRef<number>(0);
  const inlineEnabledRef = useRef(enabled);

  // 同步 enabled → ref，关闭时立即清理
  useEffect(() => {
    inlineEnabledRef.current = enabled;
    if (!enabled) {
      inlineCtrlRef.current?.abort();
      inlineCtrlRef.current = null;
      if (inlineTimerRef.current) { window.clearTimeout(inlineTimerRef.current); inlineTimerRef.current = null; }
      editorRef.current?.commands.clearInlineSuggestion();
    }
  }, [enabled, editorRef]);

  // Escape 拒绝追踪：用户按 Esc 拒绝补全后 3 秒内不再触发
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (inlineCtrlRef.current || inlineTimerRef.current) { lastRejectAtRef.current = Date.now(); }
    };
    window.addEventListener('keydown', handler, true);
    return () => window.removeEventListener('keydown', handler, true);
  }, []);

  // 卸载清理
  useEffect(() => {
    return () => {
      inlineCtrlRef.current?.abort();
      if (inlineTimerRef.current) window.clearTimeout(inlineTimerRef.current);
    };
  }, []);

  /** 切章 / 手动中止时调用 */
  const cleanup = useCallback(() => {
    inlineCtrlRef.current?.abort();
    inlineCtrlRef.current = null;
    if (inlineTimerRef.current) { window.clearTimeout(inlineTimerRef.current); inlineTimerRef.current = null; }
    editorRef.current?.commands.clearInlineSuggestion();
  }, [editorRef]);

  /** 编辑器 update 事件后调用，判断是否触发补全 */
  const triggerInlineComplete = useCallback((editor: EditorInstance) => {
    if (!inlineEnabledRef.current) return;
    inlineCtrlRef.current?.abort();
    inlineCtrlRef.current = null;
    if (inlineTimerRef.current) { window.clearTimeout(inlineTimerRef.current); inlineTimerRef.current = null; }
    editor.commands.clearInlineSuggestion();

    const { from, to, empty } = editor.state.selection;
    if (!empty) return;
    if (Date.now() - lastRejectAtRef.current < 3000) return;

    const docSize = editor.state.doc.content.size;
    const beforeText = editor.state.doc.textBetween(0, from, '\n', '\n');
    if (beforeText.trim().length < 4) return;

    const capturedEditor = editor;
    inlineTimerRef.current = window.setTimeout(() => {
      inlineTimerRef.current = null;
      const triggerPos = editor.state.selection.from;
      if (triggerPos !== from) return;

      let buf = '';
      let shown = false;
      const afterText = editor.state.doc.textBetween(to, docSize, '\n', '\n');
      inlineCtrlRef.current = streamInlineComplete({
        before: beforeText, after: afterText,
        onDelta: (chunk) => {
          if (!inlineEnabledRef.current) return;
          const currentEd = editorRef.current;
          if (!currentEd || currentEd !== capturedEditor || currentEd.isDestroyed) return;
          buf += chunk;
          if (!shown) {
            const cleaned = buf.replace(/^[\s\n]+/, '');
            if (!cleaned) return;
            shown = true;
            currentEd.commands.setInlineSuggestion(cleaned, triggerPos);
            buf = '';
          } else { currentEd.commands.appendInlineSuggestion(chunk); }
        },
        onDone: () => { inlineCtrlRef.current = null; if (!shown) console.debug('[inline-complete] stream completed with no content'); },
        onError: (msg) => {
          inlineCtrlRef.current = null;
          const ed = editorRef.current;
          if (ed && !ed.isDestroyed) ed.commands.clearInlineSuggestion();
          if (msg.includes('API Key') || msg.includes('api key')) { onDisable(); onMissingKey(); }
          else if (msg.includes('超时')) { console.debug('[inline-complete] timeout'); }
          else { console.warn('[inline-complete]', msg); }
        },
      });
    }, 800);
  }, [editorRef, onMissingKey, onDisable]);

  return { triggerInlineComplete, cleanup };
}
