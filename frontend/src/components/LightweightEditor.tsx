/**
 * 轻量 Tiptap 编辑器，给「通用写作」页和未来的"AI 工具页独立工作区"用。
 *
 * 与 components/WritePage.tsx 的关系：
 * - WritePage 是小说写作主战场，强耦合 storyId/chapterId/卷管理/AI 流式生成（1000+ 行）
 * - 这个组件**不绑定故事/章节**，只做"输入 → HTML → onChange"，外加选区气泡
 * - 适合短篇、剧本、公众号等"一份独立稿件"场景
 *
 * 复用：
 * - SelectionAIBubble（选区扩写/缩写/润色/重写/询问）
 * - prose-write 样式（衬线 + text-indent + 三皮肤）
 *
 * 不包含：
 * - 续写正文/续写情节（这两个需要章节上下文）
 * - 智能补全（同上）
 * - AI 内联卡片（同上）
 *
 * 后续可以加：
 * - 风格切换（改 placeholder + initial content）
 * - 模板插入（在 onCreate 时填入模板骨架）
 */
import { useEffect, useRef, useState } from 'react';
import {
  EditorContent,
  EditorRoot,
  useEditor,
  type EditorInstance,
} from 'novel';
import StarterKit from '@tiptap/starter-kit';
import Placeholder from '@tiptap/extension-placeholder';
import CharacterCount from '@tiptap/extension-character-count';
import { toast } from 'sonner';
import { SelectionAIBubble, type SelectionSnapshot } from './SelectionAIBubble';
import { streamAIAssist, type AIAction } from '../api';

interface Props {
  /** 模板 key，决定 placeholder 文案与可能的初始 HTML */
  templateKey: string;
  templateLabel: string;
  /** 初始 HTML（首次渲染用），为空走 placeholder */
  initialHTML?: string;
  /** 内容变化回调（防抖在父级做） */
  onContentChange?: (html: string) => void;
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
  const [aiBusy, setAiBusy] = useState<AIAction | null>(null);
  const [wordCount, setWordCount] = useState(0);

  const placeholder = PLACEHOLDER_BY_TEMPLATE[templateKey] ?? '从这里开始你的故事…';
  const initialRef = useRef(initialHTML ?? '');

  // 字数监听
  useEffect(() => {
    if (!editorInstance) return;
    const update = () => {
      try {
        const cnt = editorInstance.storage?.characterCount?.characters?.() ?? 0;
        setWordCount(cnt);
      } catch {
        /* ignore */
      }
    };
    update();
    editorInstance.on('update', update);
    return () => {
      editorInstance.off('update', update);
    };
  }, [editorInstance]);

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

  return (
    <div className="flex flex-col h-full">
      {/* 顶部状态栏：模板名 + 字数 + AI busy 指示 */}
      <header className="h-12 px-4 border-b border-stone-200/70 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-2 text-sm">
          <span className="text-stone-400">模板</span>
          <span className="font-semibold text-stone-700">{templateLabel}</span>
          {aiBusy && (
            <span className="ml-2 text-xs text-violet-600 animate-pulse-soft">AI {actionLabel(aiBusy)} 中…</span>
          )}
        </div>
        <div className="text-xs text-stone-400 tabular-nums">{wordCount} 字</div>
      </header>

      {/* 编辑器主区 */}
      <div className="flex-1 min-h-0 overflow-y-auto px-8 py-6 relative">
        <EditorRoot>
          <EditorContent
            initialContent={initialRef.current ? { type: 'doc', content: undefined } : undefined}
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
