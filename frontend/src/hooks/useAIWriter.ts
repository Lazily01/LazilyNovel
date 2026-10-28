/**
 * AI 流式写入编辑器 hook。
 *
 * 单一职责：把 AI 的 SSE chunk 流式写进 tiptap 编辑器。
 * 选区计算、按钮可用性、智能补全 都不在这里。
 *
 * 关键决策：
 * - 用 tiptap 高层 API editor.chain().insertContentAt(pos, chunk).run()
 *   不直接玩 ProseMirror transaction —— 之前那版手写 tr.split / tr.insertText
 *   在选区跨段落或编辑器失焦时会静默失败。
 * - chunk 累计游标：每次插入后 cursor += chunk.length，下一 chunk 续写在末尾。
 *   不依赖 view.state.selection（流式过程中选区可能被用户/补全干扰）。
 */
import { useCallback, useRef } from 'react';
import type { Editor as EditorInstance } from '@tiptap/core';
import { streamAIAssist, type AIAction } from '../lib/api';

export interface StartArgs {
  action: AIAction;
  text: string;
  context?: string;
  /** 作品 ID：服务端据此注入 canon 约束与本章目标字数 */
  storyId?: number;
  /**
   * 插入起止：
   * - 选区动作（polish/rewrite/longer/shorter/replace）：{ from, to } 会先删除该范围
   * - continue：传 undefined，自动追加到文档末尾
   */
  range?: { from: number; to: number };
  onChunk?: (chunk: string) => void;
  onWarning?: (message: string) => void;
  onDone?: () => void;
  onError?: (msg: string) => void;
}

/**
 * 调用方负责 useState 维护 busy。本 hook 只暴露 start / abort 两个稳定引用的函数。
 */
export function useAIWriter(getEditor: () => EditorInstance | null) {
  const ctrlRef = useRef<AbortController | null>(null);
  // getEditor 存 ref：调用方每次渲染传新箭头函数也不影响 start/abort 引用稳定，
  // 否则引用链（aiWriter→resetAIState→onBeforeSwitch→performSwitch）全部每渲染重建，
  // 导致 useChapterSwitch 的同步 effect 每渲染都重跑、与编辑器重挂载竞争。
  const getEditorRef = useRef(getEditor);
  getEditorRef.current = getEditor;

  const start = useCallback(
    (args: StartArgs) => {
      const editor = getEditorRef.current();
      if (!editor) {
        args.onError?.('编辑器未就绪');
        return;
      }
      // 上一次没结束就先 abort
      ctrlRef.current?.abort();

      const docSize = editor.state.doc.content.size;
      let cursor: number;
      if (args.range) {
        const safeFrom = Math.max(0, Math.min(args.range.from, docSize));
        const safeTo = Math.max(safeFrom, Math.min(args.range.to, docSize));
        if (safeTo > safeFrom) {
          // chain 会基于当前最新 view.state 构造 transaction
          editor
            .chain()
            .focus()
            .setTextSelection({ from: safeFrom, to: safeTo })
            .deleteSelection()
            .run();
        }
        cursor = safeFrom;
      } else {
        cursor = Math.max(0, editor.state.doc.content.size - 1);
      }

      const finish = (err?: string) => {
        ctrlRef.current = null;
        if (err) args.onError?.(err);
        else args.onDone?.();
      };

      ctrlRef.current = streamAIAssist({
        action: args.action,
        storyId: args.storyId,
        text: args.text,
        context: args.context,
        onWarning: (message) => args.onWarning?.(message),
        onDelta: (chunk) => {
          if (!chunk) return;
          const ed = getEditorRef.current();
          if (!ed) return;
          // cursor 按「实际插入的文档长度」步进，而非 chunk.length：
          // insertContentAt 按 HTML 解析 chunk，含 <>&、换行时实际增长 ≠ 字符串长度，
          // 用 doc 前后总长差值累计可保证续写位置不漂移。
          const before = ed.state.doc.content.size;
          ed.chain().insertContentAt(cursor, chunk).run();
          const after = ed.state.doc.content.size;
          cursor += after - before;
          args.onChunk?.(chunk);
        },
        onDone: () => finish(),
        onError: (msg) => finish(msg),
      });
    },
    [],
  );

  const abort = useCallback(() => {
    ctrlRef.current?.abort();
    ctrlRef.current = null;
  }, []);

  return { start, abort };
}
