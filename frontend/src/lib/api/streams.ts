/**
 * 流式 API 便捷层：把 lib/api 的 async-iterator SSE 包装成回调式
 * （onDelta/onDone/onError + AbortController），供 React hooks 直接使用。
 * 底层 async-iterator（chapters.ts 的 *Stream 系列）仍是唯一的事实来源。
 */
import {
  aiAssistStream,
  aiChatStream,
  aiInlineCompleteStream,
  type AiAssistAction,
  type AIChatMessage,
} from './chapters';
import { parseSseError } from './client';

/** 把流中抛出的异常转成用户可读的消息（超时给友好提示）。 */
function describeStreamError(err: unknown, timeoutHint: string): string {
  const errName = err instanceof DOMException ? err.name : '';
  if (errName === 'TimeoutError' || (err instanceof Error && err.message?.includes('timeout'))) {
    return timeoutHint;
  }
  return err instanceof Error ? err.message : String(err);
}

/** AI 文本变换流（润色/扩写/重写/续写）：assist 是文本变换，不是对话。 */
export function streamAIAssist(payload: {
  action: AiAssistAction;
  text: string;
  context?: string;
  storyId?: number;
  onDelta: (delta: string) => void;
  onWarning?: (message: string) => void;
  onDone: () => void;
  onError: (err: string) => void;
}): AbortController {
  const ctrl = new AbortController();
  const { action, text, context, storyId, onDelta, onWarning, onDone, onError } = payload;
  (async () => {
    try {
      for await (const ev of aiAssistStream({ action, text, context, story_id: storyId, signal: ctrl.signal })) {
        if (ev.event === 'delta') onDelta(ev.data);
        else if (ev.event === 'canon_warning') {
          try {
            const data = JSON.parse(ev.data) as { findings?: Array<{ role?: string; expected?: string; written?: string }> };
            const first = data.findings?.[0];
            if (first?.role && first?.expected && first?.written) {
              onWarning?.(`${first.role}在设定里是「${first.expected}」，这次写成了「${first.written}」。`);
            }
          } catch { /* 坏事件不阻塞正文 */ }
        } else if (ev.event === 'done') {
          onDone();
          return;
        } else if (ev.event === 'error') {
          onError(parseSseError(ev.data));
          return;
        }
      }
      onDone();
    } catch (err) {
      if (ctrl.signal.aborted) return;
      onError(describeStreamError(err, 'AI 响应超时，请稍后重试'));
    }
  })();
  return ctrl;
}

/** 通用多轮对话流式（写作页 AI 对话 Tab 用）。
 *
 * 与 streamAIAssist 的区别：assist 是文本变换（润色/扩写/重写），
 * chat 是自然多轮对话——不会把用户输入原样吐回来。
 */
export function streamAIChat(payload: {
  messages: AIChatMessage[];
  chapter_context?: string;
  quote?: string;
  onDelta: (delta: string) => void;
  onDone: () => void;
  onError: (err: string) => void;
}): AbortController {
  const ctrl = new AbortController();
  const { messages, chapter_context, quote, onDelta, onDone, onError } = payload;
  (async () => {
    try {
      for await (const ev of aiChatStream({ messages, chapter_context, quote, signal: ctrl.signal })) {
        if (ev.event === 'delta') onDelta(ev.data);
        else if (ev.event === 'done') {
          onDone();
          return;
        } else if (ev.event === 'error') {
          onError(parseSseError(ev.data));
          return;
        }
      }
      onDone();
    } catch (err) {
      if (ctrl.signal.aborted) return;
      onError(describeStreamError(err, 'AI 响应超时，请稍后重试'));
    }
  })();
  return ctrl;
}

/** 行内补全流（编辑器 ghost text）。error 事件额外携带 code（如 MISSING_API_KEY）供调用方识别。 */
export function streamInlineComplete(payload: {
  before: string;
  after?: string;
  onDelta: (delta: string) => void;
  onDone: () => void;
  onError: (err: string) => void;
}): AbortController {
  const ctrl = new AbortController();
  const { before, after, onDelta, onDone, onError } = payload;
  (async () => {
    try {
      for await (const ev of aiInlineCompleteStream({ before, after, signal: ctrl.signal })) {
        if (ev.event === 'delta') onDelta(ev.data);
        else if (ev.event === 'done') {
          onDone();
          return;
        } else if (ev.event === 'error') {
          onError(parseSseError(ev.data));
          return;
        }
      }
      onDone();
    } catch (err) {
      if (ctrl.signal.aborted) return;
      onError(describeStreamError(err, 'AI 补全超时，请稍后重试'));
    }
  })();
  return ctrl;
}
