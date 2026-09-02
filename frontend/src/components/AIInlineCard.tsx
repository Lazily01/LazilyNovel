/**
 * AI 行内卡片：选区动作（润色/扩写/缩写/重写）的浮层 UI。
 *
 * 行为：
 * - 选区动作不破坏原文，原文保留
 * - 卡片浮在选区下方，AI 流式打字写在卡片里
 * - 写完后用户决定：替换原文 / 插入到下方 / 丢弃 / 重新生成 / 追加自定义指令
 * - 自定义指令模式：用户输入 "再短一点"，会作为附加要求二次生成
 *
 * 不直接操作编辑器。所有变更通过 props.onAccept 回调由父组件执行。
 */
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Sparkles, X, Check, Plus, RefreshCw, Loader2 } from 'lucide-react';
import type { AIAction } from '../lib/api';
import { useAIStream } from '../hooks/useAIStream';

const ACTION_LABELS: Record<AIAction, string> = {
  continue: '续写',
  polish: '润色',
  rewrite: '重写',
  longer: '扩写',
  shorter: '缩写',
};

export interface AIInlineCardArgs {
  action: AIAction;
  /** 选区文字（用于发给后端） */
  selectedText: string;
  /** 选区周围的上下文文本，帮助AI理解语境 */
  context: string;
  /** 选区在编辑器中的范围（关闭卡片时父组件可清掉快照） */
  range: { from: number; to: number };
  /** 选区可视位置（决定卡片浮在屏幕哪里） */
  anchorRect: { top: number; left: number; width: number };
}

export interface AIInlineCardProps extends AIInlineCardArgs {
  /** 用 AI 生成的内容替换原选区 */
  onReplace: (text: string, range: { from: number; to: number }) => void;
  /** 把 AI 生成的内容插入到选区下方（不动原文） */
  onInsertAfter: (text: string, range: { from: number; to: number }) => void;
  /** 关闭卡片，丢弃所有结果 */
  onClose: () => void;
}

export function AIInlineCard({
  action,
  selectedText,
  context,
  range,
  anchorRect,
  onReplace,
  onInsertAfter,
  onClose,
}: AIInlineCardProps) {
  const ai = useAIStream();
  const [extraInstruction, setExtraInstruction] = useState('');
  const cardRef = useRef<HTMLDivElement>(null);
  const streamBodyRef = useRef<HTMLDivElement>(null);

  // 卡片定位：优先放在选区下方，空间不足时翻到上方，并始终留在视口内。
  const CARD_WIDTH = 480;
  const VIEWPORT_GUTTER = 12;
  const CARD_GAP = 8;
  const cardWidth = Math.min(CARD_WIDTH, Math.max(0, window.innerWidth - VIEWPORT_GUTTER * 2));
  const cardHeight = Math.min(480, Math.max(0, window.innerHeight - VIEWPORT_GUTTER * 2));
  const left = (() => {
    const center = anchorRect.left + anchorRect.width / 2;
    const ideal = center - cardWidth / 2;
    const max = window.innerWidth - cardWidth - VIEWPORT_GUTTER;
    return Math.max(VIEWPORT_GUTTER, Math.min(ideal, max));
  })();
  const belowTop = anchorRect.top + CARD_GAP;
  const aboveTop = anchorRect.top - CARD_GAP - cardHeight;
  const top = belowTop + cardHeight <= window.innerHeight - VIEWPORT_GUTTER
    ? belowTop
    : Math.max(VIEWPORT_GUTTER, aboveTop);

  // 首次挂载自动开始。
  // 用 ref 守门，防止 React 18 StrictMode 下 effect 双跑 → 触发两次请求
  // （第一次会被 cleanup 取消，但已经走了一趟网络）
  const startedRef = useRef(false);
  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    ai.start({ action, text: selectedText, context });

  }, []);

  // 流式过程中自动滚到底
  useEffect(() => {
    if (streamBodyRef.current) {
      streamBodyRef.current.scrollTop = streamBodyRef.current.scrollHeight;
    }
  }, [ai.text]);

  // Esc 关闭
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        ai.abort();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [ai, onClose]);

  const isStreaming = ai.status === 'streaming';
  const canApply = ai.status === 'done' && ai.text.trim().length > 0;

  const handleRegenerate = (instruction?: string) => {
    const finalText = instruction
      ? `${selectedText}\n\n（额外要求：${instruction}）`
      : selectedText;
    ai.start({ action, text: finalText, context });
  };

  const handleSubmitInstruction = (e: React.FormEvent) => {
    e.preventDefault();
    const instr = extraInstruction.trim();
    if (!instr || isStreaming) return;
    handleRegenerate(instr);
    setExtraInstruction('');
  };

  const card = (
    <div
      ref={cardRef}
      className="fixed z-50 rounded-xl border border-stone-200 bg-white shadow-xl flex flex-col"
      style={{ top, left, width: cardWidth, maxWidth: `calc(100vw - ${VIEWPORT_GUTTER * 2}px)`, maxHeight: cardHeight }}
      onPointerDown={(e) => e.stopPropagation()}
    >
      {/* 头 */}
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-stone-100">
        <div className="flex items-center gap-2 text-sm">
          <Sparkles size={14} className="text-emerald-500" />
          <span className="font-medium text-stone-700">AI {ACTION_LABELS[action]}</span>
          {isStreaming && <Loader2 size={12} className="animate-spin text-stone-400" />}
        </div>
        <button
          type="button"
          onClick={() => {
            ai.abort();
            onClose();
          }}
          className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-stone-600"
          title="关闭 (Esc)"
        >
          <X size={14} />
        </button>
      </div>

      {/* 流式内容区 */}
      <div
        ref={streamBodyRef}
        className="px-4 py-3 overflow-y-auto text-[15px] leading-7 text-stone-800 whitespace-pre-wrap min-h-[80px] max-h-[260px]"
      >
        {ai.status === 'error' ? (
          <span className="text-red-500 text-sm">⚠ {ai.error}</span>
        ) : ai.text ? (
          <>
            {ai.text}
            {isStreaming && <span className="inline-block w-0.5 h-4 ml-0.5 bg-emerald-400 animate-pulse align-middle" />}
          </>
        ) : (
          <ThinkingIndicator />
        )}
      </div>

      {/* 操作按钮区 */}
      <div className="px-4 py-2.5 border-t border-stone-100 flex items-center gap-1.5 flex-wrap">
        <button
          type="button"
          disabled={!canApply}
          onClick={() => onReplace(ai.text, range)}
          className="flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-medium bg-emerald-500 text-white hover:bg-emerald-600 disabled:bg-stone-200 disabled:text-stone-400 disabled:cursor-not-allowed transition"
        >
          <Check size={12} />
          替换原文
        </button>
        <button
          type="button"
          disabled={!canApply}
          onClick={() => onInsertAfter(ai.text, range)}
          className="flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-medium bg-white border border-stone-200 text-stone-700 hover:bg-stone-50 disabled:opacity-40 disabled:cursor-not-allowed transition"
        >
          <Plus size={12} />
          插入下方
        </button>
        <button
          type="button"
          disabled={isStreaming}
          onClick={() => handleRegenerate()}
          className="flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-medium bg-white border border-stone-200 text-stone-700 hover:bg-stone-50 disabled:opacity-40 disabled:cursor-not-allowed transition"
        >
          <RefreshCw size={12} />
          重新生成
        </button>
      </div>

      {/* 自定义指令栏 */}
      <form onSubmit={handleSubmitInstruction} className="px-4 pb-3">
        <div className="flex items-center gap-2 rounded-lg border border-stone-200 px-3 py-1.5 focus-within:border-emerald-300 focus-within:bg-emerald-50/30 transition">
          <input
            type="text"
            value={extraInstruction}
            onChange={(e) => setExtraInstruction(e.target.value)}
            placeholder="再给个指令，例如：再短一点 / 更生动 / 改第一人称"
            disabled={isStreaming}
            className="flex-1 text-xs bg-transparent outline-none placeholder:text-stone-400 disabled:cursor-not-allowed"
          />
          <button
            type="submit"
            disabled={!extraInstruction.trim() || isStreaming}
            className="text-xs text-emerald-500 disabled:text-stone-300 font-medium"
          >
            发送
          </button>
        </div>
      </form>
    </div>
  );

  return createPortal(card, document.body);
}

/** 思考中指示器：跳动的点 + 经过秒数。
 *  推理模型（mimo / deepseek-r1 等）在思考期没有输出，给用户一个"在干活"的反馈。
 */
function ThinkingIndicator() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const t = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(t);
  }, []);
  return (
    <div className="flex items-center gap-2 text-stone-400 text-sm">
      <span className="inline-flex gap-1">
        <span className="w-1.5 h-1.5 bg-emerald-400 rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
        <span className="w-1.5 h-1.5 bg-emerald-400 rounded-full animate-bounce" style={{ animationDelay: '120ms' }} />
        <span className="w-1.5 h-1.5 bg-emerald-400 rounded-full animate-bounce" style={{ animationDelay: '240ms' }} />
      </span>
      <span>AI 正在思考{seconds > 0 ? ` · ${seconds}s` : '…'}</span>
    </div>
  );
}
