/**
 * AI 流式调用 hook（不依赖编辑器）。
 *
 * 设计：
 * - 单一职责 —— 只负责发起 streamAIAssist + 把 chunk 累积成完整文本
 * - 不写编辑器、不管 DOM、不管选区
 * - 业务侧（卡片浮层 / 续写直写）拿 text 和 status 自己决定怎么呈现
 *
 * 状态机：idle → streaming → done | error | aborted
 */
import { useCallback, useRef, useState } from 'react';
import { streamAIAssist, type AIAction } from '../lib/api';

export type AIStatus = 'idle' | 'streaming' | 'done' | 'error' | 'aborted';

export interface StartArgs {
  action: AIAction;
  text: string;
  context?: string;
}

export interface UseAIStream {
  status: AIStatus;
  /** 流式累积的完整文本 */
  text: string;
  /** 错误信息（status === 'error' 时有值） */
  error: string | null;
  start: (args: StartArgs) => void;
  abort: () => void;
  reset: () => void;
}

export function useAIStream(): UseAIStream {
  const [status, setStatus] = useState<AIStatus>('idle');
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const ctrlRef = useRef<AbortController | null>(null);

  const start = useCallback((args: StartArgs) => {
    // 上次没结束先 abort
    ctrlRef.current?.abort();
    setText('');
    setError(null);
    setStatus('streaming');

    ctrlRef.current = streamAIAssist({
      action: args.action,
      text: args.text,
      context: args.context,
      onDelta: (chunk) => {
        if (!chunk) return;
        setText((prev) => prev + chunk);
      },
      onDone: () => {
        ctrlRef.current = null;
        setStatus('done');
      },
      onError: (msg) => {
        ctrlRef.current = null;
        setError(msg);
        setStatus('error');
      },
    });
  }, []);

  const abort = useCallback(() => {
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    setStatus((s) => (s === 'streaming' ? 'aborted' : s));
  }, []);

  const reset = useCallback(() => {
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    setStatus('idle');
    setText('');
    setError(null);
  }, []);

  return { status, text, error, start, abort, reset };
}
