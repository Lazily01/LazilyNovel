/**
 * 轻量 Tiptap 编辑器，给「通用写作」页和未来的"AI 工具页独立工作区"用。
 *
 * 与 components/WritePage.tsx 的关系：
 * - WritePage 是小说写作主战场，强耦合 storyId/chapterId/卷管理/AI 流式生成
 * - 这个组件**不绑定故事/章节**，只做"输入 → HTML → onChange"，外加选区气泡
 * - 适合短篇、剧本、公众号等"一份独立稿件"场景
 *
 * 功能：
 * - SelectionAIBubble（选区扩写/缩写/润色/重写）
 * - AI 续写（流式追加到文末）
 * - 模板骨架（首次进入自动填入结构引导）
 * - 导出（纯文本 / Markdown / HTML）
 * - 字数目标进度条
 * - prose-write 样式（衬线 + text-indent + 三皮肤）
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  EditorContent,
  EditorRoot,
  useEditor,
  type EditorInstance,
  type JSONContent,
} from 'novel';
import { generateJSON } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import Placeholder from '@tiptap/extension-placeholder';
import CharacterCount from '@tiptap/extension-character-count';
import { toast } from 'sonner';
import { Download, Feather, Target } from 'lucide-react';
import { SelectionAIBubble, type SelectionSnapshot } from './SelectionAIBubble';
import { streamAIAssist, type AIAction } from '../api';
import { getSkeleton } from './generalWrite/templateSkeletons';
import { htmlToMarkdown } from './generalWrite/exportUtils';

interface Props {
  /** 模板 key，决定 placeholder 文案与可能的初始 HTML */
  templateKey: string;
  templateLabel: string;
  /** 初始 HTML（首次渲染用），为空走 placeholder 或模板骨架 */
  initialHTML?: string;
  /** 内容变化回调（防抖在父级做） */
  onContentChange?: (html: string) => void;
}

/** 导出下拉菜单 */
function ExportMenu({ editorRef }: { editorRef: React.RefObject<EditorInstance | null> }) {
  const [open, setOpen] = useState(false);

  const copyText = useCallback(() => {
    const ed = editorRef.current;
    if (!ed) return;
    navigator.clipboard.writeText(ed.getText()).then(() => toast.success('已复制纯文本'));
    setOpen(false);
  }, [editorRef]);

  const downloadMd = useCallback(() => {
    const ed = editorRef.current;
    if (!ed) return;
    const md = htmlToMarkdown(ed.getHTML());
    const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = '文稿.md'; a.click();
    URL.revokeObjectURL(url);
    toast.success('已下载 Markdown');
    setOpen(false);
  }, [editorRef]);

  const downloadHtml = useCallback(() => {
    const ed = editorRef.current;
    if (!ed) return;
    const blob = new Blob([ed.getHTML()], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = '文稿.html'; a.click();
    URL.revokeObjectURL(url);
    toast.success('已下载 HTML');
    setOpen(false);
  }, [editorRef]);

  return (
    <div className="relative">
      <button
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs text-stone-500 hover:bg-stone-100 hover:text-stone-700 transition"
        title="导出"
      >
        <Download size={13} />
        导出
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute right-0 top-full mt-1 z-20 w-36 rounded-lg border border-stone-200 bg-white shadow-lg py-1 text-xs">
            <button onClick={copyText} className="w-full text-left px-3 py-2 hover:bg-stone-50 text-stone-700">复制纯文本</button>
            <button onClick={downloadMd} className="w-full text-left px-3 py-2 hover:bg-stone-50 text-stone-700">下载 Markdown</button>
            <button onClick={downloadHtml} className="w-full text-left px-3 py-2 hover:bg-stone-50 text-stone-700">下载 HTML</button>
          </div>
        </>
      )}
    </div>
  );
}

/** 模板特定的 placeholder 文案 */
const PLACEHOLDER_BY_TEMPLATE: Record<string, string> = {
  essay: '一段心情、一篇游记，自由表达…',
  'short-story': '从这里开始你的短篇故事，三幕结构推荐…',
  'short-drama': '场景一  内 / 日 / xx\n人物 A：（动作）对白\n人物 B：对白',
  screenplay: '场景  内 / 日 / xx\nA：（动作）对白\nB：对白',
  wechat: '一句钩子标题；下面用小标题分段，图文并茂…',
  xhs: '🔥 钩子标题 + emoji + 干货段落',
};

const editorExtensions = [
  StarterKit.configure({
    heading: { levels: [1, 2, 3] },
    bulletList: { HTMLAttributes: { class: 'list-disc pl-6' } },
    orderedList: { HTMLAttributes: { class: 'list-decimal pl-6' } },
    blockquote: {
      HTMLAttributes: {
        class: 'border-l-4 border-emerald-300 pl-4 text-stone-600 italic',
      },
    },
    code: { HTMLAttributes: { class: 'bg-stone-100 px-1.5 py-0.5 rounded text-[0.92em]' } },
    codeBlock: false,
  }),
  CharacterCount.configure({}),
];

const editorProps = {
  attributes: { class: 'prose-write focus:outline-none' },
};

/**
 * 必须渲染在 EditorRoot/EditorContent 内：从 useEditor() 拿响应式 editor 实例传给父级。
 * 见 components/WritePage.tsx:118 同名组件的注释。
 */
function EditorBridge({ onEditor }: { onEditor: (e: EditorInstance | null) => void }) {
  const { editor } = useEditor();
  useEffect(() => {
    onEditor(editor ?? null);
    return () => onEditor(null);
  }, [editor, onEditor]);
  return null;
}

export default function LightweightEditor({
  templateKey,
  templateLabel,
  initialHTML,
  onContentChange,
}: Props) {
  const [editorInstance, setEditorInstance] = useState<EditorInstance | null>(null);
  const editorInstanceRef = useRef<EditorInstance | null>(null);
  editorInstanceRef.current = editorInstance;
  const [aiBusy, setAiBusy] = useState<AIAction | null>(null);
  const [wordCount, setWordCount] = useState(0);
  const [wordTarget, setWordTarget] = useState<number | null>(null);
  const [showTargetInput, setShowTargetInput] = useState(false);
  const [targetDraft, setTargetDraft] = useState('');
  const targetCelebrated = useRef(false);

  const placeholder = PLACEHOLDER_BY_TEMPLATE[templateKey] ?? '从这里开始你的故事…';
  // 无草稿时尝试加载模板骨架
  const skeleton = !initialHTML ? getSkeleton(templateKey) : null;
  const initialRef = useRef(initialHTML || skeleton || '');
  const initialContent = useMemo<JSONContent | undefined>(() => {
    if (!initialRef.current) return undefined;
    return generateJSON(initialRef.current, editorExtensions) as JSONContent;
  }, []);

  // 字数监听 + 目标达标检测
  useEffect(() => {
    if (!editorInstance) return;
    const update = () => {
      try {
        const cnt = editorInstance.storage?.characterCount?.characters?.() ?? 0;
        setWordCount(cnt);
        if (wordTarget && cnt >= wordTarget && !targetCelebrated.current) {
          targetCelebrated.current = true;
          toast.success(`🎉 达成 ${wordTarget} 字目标！`);
        }
        if (wordTarget && cnt < wordTarget) {
          targetCelebrated.current = false;
        }
      } catch {
        /* ignore */
      }
    };
    update();
    editorInstance.on('update', update);
    return () => {
      editorInstance.off('update', update);
    };
  }, [editorInstance, wordTarget]);

  // 选区 AI 动作处理：调 streamAIAssist 拿流式结果，结束后替换选区
  const handleSelectionAction = (action: AIAction, sel: SelectionSnapshot) => {
    if (!editorInstance) return;
    if (aiBusy) return;
    setAiBusy(action);
    const ed = editorInstance;
    const fullText = ed.getText();
    let collected = '';
    streamAIAssist({
      action,
      text: sel.text,
      context: fullText.slice(0, 8000),
      onDelta: (delta) => {
        collected += delta;
      },
      onDone: () => {
        const finalText = collected.trim();
        setAiBusy(null);
        if (!finalText) {
          toast.info('AI 没有返回内容，请重试');
          return;
        }
        // 用 ProseMirror 位置精确替换原选区
        ed.chain()
          .focus()
          .setTextSelection({ from: sel.from, to: sel.to })
          .insertContent(finalText)
          .run();
        toast.success(`AI ${actionLabel(action)} 完成`);
        // 触发父级保存
        if (onContentChange) onContentChange(ed.getHTML());
      },
      onError: (msg) => {
        setAiBusy(null);
        toast.error('AI 请求失败', { description: msg });
      },
    });
  };

  // AI 续写：取全文末尾作 context，流式追加到文档末尾
  const handleContinue = useCallback(() => {
    const ed = editorInstanceRef.current;
    if (!ed || aiBusy) return;
    const fullText = ed.getText().trim();
    if (!fullText) { toast.info('先写一些内容，再让 AI 续写'); return; }
    if (fullText.replace(/\s+/g, '').length < 15) { toast.info('内容太短，请先写至少 15 个字'); return; }
    setAiBusy('continue');
    const context = fullText.slice(Math.max(0, fullText.length - 1500));
    let cursor = Math.max(0, ed.state.doc.content.size - 1);
    streamAIAssist({
      action: 'continue',
      text: '',
      context,
      onDelta: (chunk) => {
        const currentEd = editorInstanceRef.current;
        if (!currentEd) return;
        currentEd.chain().insertContentAt(cursor, chunk).run();
        cursor += chunk.length;
      },
      onDone: () => {
        setAiBusy(null);
        toast.success('AI 续写完成');
        const currentEd = editorInstanceRef.current;
        if (currentEd && onContentChange) onContentChange(currentEd.getHTML());
      },
      onError: (msg) => {
        setAiBusy(null);
        toast.error('AI 续写失败', { description: msg });
      },
    });
  }, [aiBusy, onContentChange]);

  // 字数目标设定
  const commitTarget = useCallback(() => {
    const n = parseInt(targetDraft, 10);
    if (n && n > 0) {
      setWordTarget(n);
      targetCelebrated.current = false;
      toast.success(`已设定 ${n} 字目标`);
    }
    setShowTargetInput(false);
  }, [targetDraft]);

  return (
    <div className="flex flex-col h-full">
      {/* 顶部状态栏 */}
      <header className="h-12 px-4 border-b border-stone-200/70 flex items-center justify-between shrink-0 gap-2">
        <div className="flex items-center gap-2 text-sm min-w-0">
          <span className="text-stone-400">模板</span>
          <span className="font-semibold text-stone-700 truncate">{templateLabel}</span>
          {aiBusy && (
            <span className="ml-1 text-xs text-violet-600 animate-pulse-soft shrink-0">AI {actionLabel(aiBusy)} 中…</span>
          )}
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {/* AI 续写按钮 */}
          <button
            onClick={handleContinue}
            disabled={Boolean(aiBusy)}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium text-violet-700 bg-violet-50 hover:bg-violet-100 disabled:opacity-40 disabled:cursor-not-allowed transition"
            title="AI 续写：基于全文末尾流式追加"
          >
            <Feather size={13} />
            续写
          </button>
          {/* 导出 */}
          <ExportMenu editorRef={editorInstanceRef} />
          {/* 字数 + 目标 */}
          <div className="flex items-center gap-1 text-xs text-stone-400 tabular-nums">
            {wordTarget && (
              <span className={wordCount >= wordTarget ? 'text-emerald-600 font-medium' : ''}>
                {wordCount}/{wordTarget}
              </span>
            )}
            {!wordTarget && <span>{wordCount} 字</span>}
            <button
              onClick={() => { setShowTargetInput((v) => !v); setTargetDraft(wordTarget ? String(wordTarget) : ''); }}
              className="p-0.5 rounded hover:bg-stone-100 text-stone-400 hover:text-stone-600 transition"
              title="设定字数目标"
            >
              <Target size={12} />
            </button>
          </div>
        </div>
      </header>

      {/* 字数目标输入 */}
      {showTargetInput && (
        <div className="px-4 py-2 border-b border-stone-100 bg-stone-50/50 flex items-center gap-2 text-xs">
          <span className="text-stone-500">目标字数：</span>
          <input
            autoFocus
            type="number"
            min={100}
            step={100}
            value={targetDraft}
            onChange={(e) => setTargetDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') commitTarget(); if (e.key === 'Escape') setShowTargetInput(false); }}
            className="w-24 px-2 py-1 rounded border border-stone-200 text-stone-700 focus:outline-none focus:ring-1 focus:ring-violet-300"
            placeholder="如 3000"
          />
          <button onClick={commitTarget} className="px-2 py-1 rounded bg-violet-600 text-white hover:bg-violet-700 transition">确定</button>
          {wordTarget && (
            <button onClick={() => { setWordTarget(null); setShowTargetInput(false); }} className="px-2 py-1 rounded text-stone-500 hover:bg-stone-100 transition">清除</button>
          )}
        </div>
      )}

      {/* 字数目标进度条 */}
      {wordTarget && (
        <div className="h-1 bg-stone-100 shrink-0">
          <div
            className={`h-full transition-all duration-500 ${wordCount >= wordTarget ? 'bg-emerald-500' : 'bg-violet-400'}`}
            style={{ width: `${Math.min(100, (wordCount / wordTarget) * 100)}%` }}
          />
        </div>
      )}

      {/* 编辑器主区 */}
      <div className="flex-1 min-h-0 overflow-y-auto px-8 py-6 relative">
        <EditorRoot>
          <EditorContent
            initialContent={initialContent}
            extensions={[
              ...editorExtensions,
              Placeholder.configure({
                placeholder: () => placeholder,
                emptyEditorClass: 'is-editor-empty',
              }),
            ]}
            editorProps={editorProps}
            onUpdate={({ editor }) => {
              if (onContentChange) onContentChange(editor.getHTML());
            }}
          >
            <EditorBridge onEditor={setEditorInstance} />
          </EditorContent>
        </EditorRoot>
        <SelectionAIBubble
          editor={editorInstance}
          busy={Boolean(aiBusy)}
          onAction={handleSelectionAction}
          // 通用写作不接 AI 对话 Tab（没有右侧栏），所以不传 onAsk
        />
      </div>
    </div>
  );
}

function actionLabel(action: AIAction): string {
  switch (action) {
    case 'longer':
      return '扩写';
    case 'shorter':
      return '缩写';
    case 'polish':
      return '润色';
    case 'rewrite':
      return '重写';
    case 'continue':
      return '续写';
    default:
      return action;
  }
}
