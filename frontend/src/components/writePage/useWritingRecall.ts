/**
 * 边写边召回 hook（A2）：光标静止 1.2s 后，取光标所在段落，
 * 调 /stories/{id}/recall 召回相关角色/伏笔/事实，侧边栏呈现。
 *
 * 红线（PRD-004 §2.4）：
 * - debounce 1.2s，连续击键不触发
 * - 相同文本 30s 内不重复请求（memo）
 * - 文本 < 8 字不请求
 * - 失败静默（不打扰写作）
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { EditorInstance } from 'novel';
import { request } from '../../lib/api/client';

export interface RecallEntity {
  name: string;
  summary: string;
}

export interface RecallResult {
  characters: RecallEntity[];
  foreshadowing: RecallEntity[];
  related_facts: { fact: string }[];
  degraded: boolean;
}

const DEBOUNCE_MS = 1200;
const MEMO_TTL_MS = 30_000;
const CONTEXT_MAX = 300;
const MEMO_MAX = 50;

export function useWritingRecall(opts: {
  editor: EditorInstance | null;
  storyId: number;
  /** 门槛开关：短篇召回的只是作者刚写的内容，仅长篇（≥50 章）启用 */
  enabled?: boolean;
}): { recall: RecallResult | null; loading: boolean; reset: () => void } {
  const { editor, storyId, enabled = true } = opts;
  const [recall, setRecall] = useState<RecallResult | null>(null);
  const [loading, setLoading] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastCtxRef = useRef('');
  const memoRef = useRef(new Map<string, { at: number; result: RecallResult }>());

  const fetchRecall = useCallback(
    async (context: string) => {
      const hit = memoRef.current.get(context);
      if (hit && Date.now() - hit.at < MEMO_TTL_MS) {
        setRecall(hit.result);
        return;
      }
      setLoading(true);
      try {
        const result = (await request(`/api/stories/${storyId}/recall`, {
          method: 'POST',
          body: { context },
          timeoutMs: 4000,
        })) as RecallResult;
        setRecall(result);
        memoRef.current.set(context, { at: Date.now(), result });
        if (memoRef.current.size > MEMO_MAX) {
          const oldest = memoRef.current.keys().next().value;
          if (oldest) memoRef.current.delete(oldest);
        }
      } catch {
        /* 静默失败 */
      } finally {
        setLoading(false);
      }
    },
    [storyId],
  );

  useEffect(() => {
    if (!editor || !enabled) return;
    const handler = () => {
      const { $from } = editor.state.selection;
      const ctx = ($from.parent.textContent || '').slice(0, CONTEXT_MAX).trim();
      if (ctx.length < 8) return;
      if (ctx === lastCtxRef.current) return;
      lastCtxRef.current = ctx;
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => {
        void fetchRecall(ctx);
      }, DEBOUNCE_MS);
    };
    editor.on('selectionUpdate', handler);
    editor.on('update', handler);
    return () => {
      editor.off('selectionUpdate', handler);
      editor.off('update', handler);
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [editor, fetchRecall, enabled]);

  const reset = useCallback(() => {
    setRecall(null);
    lastCtxRef.current = '';
    if (timerRef.current) clearTimeout(timerRef.current);
  }, []);

  return { recall, loading, reset };
}
