/**
 * 消息气泡：用户纸签 / 懒懒正文回复。
 * 从 AssistantChatPanel 拆出：纯渲染组件，不含业务状态。
 */
import { toast } from 'sonner';
import { CornerDownLeft, Copy, Loader2, Quote } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ConversationMessage } from '../../../lib/api/conversations';
import { QUOTE_PREVIEW_MAX } from './utils';

interface MessageBubbleProps {
  msg: ConversationMessage;
  sending?: boolean;
  /** 工具执行进度（仅流式中的占位气泡展示） */
  toolStatus?: string;
  /** 把回复内容追加到当前正文末尾（带作者确认） */
  onInsertReply?: (text: string) => void;
}

/** 若问题文本被上游/引用拼接重复了整整一次（A+A 或 A\n\nA），折叠回单份 A。 */
export function dedupeRepeatedQuestion(text: string): string {
  const t = text.trim();
  if (t.length < 8) return text;
  for (const sep of ['\n\n', '\n', ' ']) {
    const parts = t.split(sep);
    if (parts.length === 2 && parts[0].trim() && parts[0].trim() === parts[1].trim()) {
      return parts[0].trim();
    }
  }
  if (t.length % 2 === 0) {
    const half = t.slice(0, t.length / 2);
    if (half === t.slice(t.length / 2)) return half;
  }
  return text;
}

export default function MessageBubble({ msg, sending, toolStatus, onInsertReply }: MessageBubbleProps) {
  const isUser = msg.role === 'user';
  const streaming = Boolean(sending && msg.id < 0);
  return (
    <div className={`${msg.id < 0 ? 'animate-message-in ' : ''}${isUser ? 'flex justify-end' : 'block'}`}>
      {/* 用户纸签与暖白回复卡，流式占位也保留卡片。 */}
      <div className={isUser ? 'wp2-msg-user max-w-[86%]' : `wp2-msg-ai${streaming ? ' is-streaming' : ''}`}>
        {!isUser && <div className="wp2-msg-who"><img src="/assets/ip/popups/panda-welcome.png" alt="" />懒懒</div>}
        {msg.quote && (
          <div className="wp2-msg-quote">
            <div className="mb-0.5 flex items-center gap-1 text-[var(--c-brand)]">
              <Quote size={9} />
              <span className="font-semibold">引用</span>
              <span className="text-[var(--c-brand-hover)]/60">·</span>
              <span>{msg.quote.length} 字</span>
            </div>
            <div className="line-clamp-2">
              {msg.quote.length > QUOTE_PREVIEW_MAX
                ? msg.quote.slice(0, QUOTE_PREVIEW_MAX) + '…'
                : msg.quote}
            </div>
          </div>
        )}
        <div className={isUser ? 'wp2-msg-user-text whitespace-pre-wrap' : undefined}>
          {isUser ? (
            dedupeRepeatedQuestion(msg.content)
          ) : !streaming || msg.content.trim() ? (
            <RichContent text={msg.content} />
          ) : (
            /* 工具执行中：状态文案；无状态则 Kimi 式呼吸圆点 */
            toolStatus ? (
              <span className="inline-flex items-center gap-1.5 text-[11px] text-[var(--c-text-soft)]">
                <Loader2 size={11} className="animate-spin text-[var(--c-brand)]" />
                {toolStatus}
              </span>
            ) : (
              <span className="inline-flex h-5 min-w-[48px] items-center gap-1.5 text-[var(--c-text-mute)]">
                <span className="kimi-dot" />
                <span className="kimi-dot" style={{ animationDelay: '0.18s' }} />
                <span className="kimi-dot" style={{ animationDelay: '0.36s' }} />
              </span>
            )
          )}
        </div>
        {!isUser && !streaming && msg.content.trim() && (
          <button type="button" className="mt-2 inline-flex items-center gap-1 text-xs text-[var(--c-text-soft)]"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(msg.content);
                toast.success('已复制回复');
              } catch { toast.error('无法访问剪贴板，请选中回复复制'); }
            }}>
            <Copy size={12} />复制回复
          </button>
        )}
        {!isUser && !streaming && msg.content.trim() && onInsertReply && (
          <button
            type="button"
            className="mt-2 ml-3 inline-flex items-center gap-1 text-xs text-[var(--c-text-soft)] hover:text-[var(--c-brand)]"
            onClick={() => {
              if (window.confirm('把这段回复追加到当前章节正文末尾？\n提示：若回复含分析说明，建议先用「复制回复」挑选段落。')) {
                onInsertReply(msg.content);
              }
            }}
          >
            <CornerDownLeft size={12} />插入到正文末尾
          </button>
        )}
      </div>
      {/* 已有正文后又开始工具调用（如写完落库）：卡片下方追加状态行 */}
      {!isUser && streaming && toolStatus && msg.content.trim() && (
        <div className="mt-1.5 flex items-center gap-1.5 text-[11px] text-[var(--c-text-mute)]">
          <Loader2 size={10} className="animate-spin text-[var(--c-brand)]" />
          {toolStatus}
        </div>
      )}
    </div>
  );
}

/** 把 AI 回复渲染为 Markdown，其中「【第N章】」出处标记渲染成高亮标签（引用溯源）。
 * remark-gfm：启用 GFM 扩展（表格 / 删除线 / 任务列表 / 自动链接），
 * 否则 AI 输出的 Markdown 表格会原样显示为管道符文本。 */
function RichContent({ text }: { text: string }) {
  return (
    <div className="chat-markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkCjkFriendlyStrong]}
        rehypePlugins={[rehypeChapterRefs]}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

type SyntaxNode = {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: SyntaxNode[];
};

const CHAPTER_REF_RE = /(【第\d+章[^】]*】)/g;
const RAW_STRONG_RE = /(\*\*[^*\n]+\*\*)/g;

/** CommonMark rejects some bold delimiters adjacent to CJK punctuation. */
function remarkCjkFriendlyStrong() {
  return (tree: SyntaxNode) => replaceText(tree, RAW_STRONG_RE, (value) => ({
    type: 'strong',
    children: [{ type: 'text', value: value.slice(2, -2) }],
  }), new Set(['code', 'inlineCode']));
}

/** Replace chapter references after Markdown parsing so paragraphs stay intact. */
export function rehypeChapterRefs() {
  return (tree: SyntaxNode) => replaceText(tree, CHAPTER_REF_RE, (value) => ({
    type: 'element',
    tagName: 'span',
    properties: {
      className: ['mx-0.5', 'inline-flex', 'cursor-help', 'items-center', 'rounded',
        'bg-[var(--c-brand-faint)]', 'px-1', 'py-px', 'align-middle', 'text-[11px]',
        'font-semibold', 'text-[var(--c-brand)]'],
      title: 'AI 回答引用的作品出处（引用溯源）',
    },
    children: [{ type: 'text', value: value.slice(1, -1) }],
  }), new Set(['pre', 'code']));
}

function replaceText(
  node: SyntaxNode,
  pattern: RegExp,
  replacement: (value: string) => SyntaxNode,
  skipped: Set<string>,
): void {
  if (skipped.has(node.type) || (node.tagName && skipped.has(node.tagName))) return;
  if (!node.children) return;
  node.children = node.children.flatMap((child) => {
    if (child.type !== 'text' || !child.value || !pattern.test(child.value)) {
      pattern.lastIndex = 0;
      replaceText(child, pattern, replacement, skipped);
      return [child];
    }
    pattern.lastIndex = 0;
    return child.value.split(pattern).filter(Boolean).map((part) => {
      pattern.lastIndex = 0;
      return pattern.test(part) ? replacement(part) : { type: 'text', value: part };
    });
  });
}
