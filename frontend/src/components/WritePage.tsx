import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { ChevronLeft, ChevronRight, Sparkles } from 'lucide-react';
import {
  EditorCommand,
  EditorCommandEmpty,
  EditorCommandList,
  EditorContent,
  EditorRoot,
  useEditor,
  handleCommandNavigation,
  type EditorInstance,
  type JSONContent,
} from 'novel';
import { useDebouncedCallback } from 'use-debounce';
import StarterKit from '@tiptap/starter-kit';
import Placeholder from '@tiptap/extension-placeholder';
import CharacterCount from '@tiptap/extension-character-count';
import { Panel, PanelGroup } from 'react-resizable-panels';
import {
  createNextChapter,
  listChapters,
  streamInlineComplete,
  updateChapterContent,
  updateChapterMeta,
  type AIAction,
  type Chapter,
  type Story,
} from '../api';
import { authStore } from '../lib/auth/authStore';
import ResizeBar from './ResizeBar';
import ConfirmDialog from './ConfirmDialog';
import InlineSuggestion from './inlineSuggestion';
import { SelectionAIBubble, type SelectionSnapshot } from './SelectionAIBubble';
import { AIInlineCard } from './AIInlineCard';
import { TopBar, RightAssistant } from './writePage/AssistantPanels';
import { CharacterListEditorPanel, CharacterEditPanel } from './writePage/CharacterPanels';
import ChapterTitleBar from './writePage/ChapterTitleBar';
import { CHARACTER_OPTIONS, type CharacterOption, type CharacterRoleType, type WriteMode } from './writePage/types';
import type { GraphCharacter } from '../lib/api/stories';
import { buildChapterGraph } from '../lib/api/stories';
import { useInlineCompleteToggle } from '../hooks/useInlineCompleteToggle';
import { useAIWriter } from '../hooks/useAIWriter';

interface Props {
  story: Story;
  initialChapter: Chapter;
  chapterNav?: React.ReactNode;
  chapters?: Chapter[];
  onCreateNextChapter?: () => Promise<Chapter | null>;
  onCurrentChapterChange?: (chapterId: number) => void;
  /** 本地草稿更新后的回调，让父级同步更新本地 chapters 缓存 */
  onDraftChange?: (chapterId: number, html: string) => void;
  /** 章节标题被修改后的回调，用于左侧目录联动 */
  onTitleChange?: (chapterId: number, title: string) => void;
  /** 章节顺序整体重排（章号修改时使用） */
  onReorderChapters?: (next: Chapter[]) => void;
  /** 打开 API Key 设置弹窗（由 App 维护） */
  onOpenApiKeySettings?: () => void;
  /**
   * 右侧栏渲染覆写：传入则**替换**默认的 RightAssistant（分析/设定/对话三 Tab）。
   *
   * 漫画工坊用这个把右侧换成 MangaPanel：编辑器 + 章节列表完全复用写作页，
   * 用户在中间正常写作，写完调右边的"漫画化"工具，不再有割裂的"漫画专属页面"。
   *
   * 接受 (currentChapter) 函数式签名而不是 ReactNode：
   * - currentChapter 在 WritePage 内部是 state，外部直接传 ReactNode 拿不到
   * - 用函数让外部能根据切章实时拿到对应 chapter
   */
  rightPanelOverride?: (ctx: { chapter: Chapter | null }) => React.ReactNode;
}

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
  Placeholder.configure({
    placeholder: ({ node }) => (node.type.name === 'heading' ? '章节标题…' : '从这里开始你的故事，输入 / 召唤命令菜单…'),
    emptyEditorClass: 'is-editor-empty',
  }),
  CharacterCount.configure({}),
  InlineSuggestion,
];

/** 编辑器 DOM 配置：模块级常量，保持引用稳定，避免 EditorProvider 因 props 变化重建实例 */
const editorProps = {
  handleDOMEvents: { keydown: (_view: unknown, event: KeyboardEvent) => handleCommandNavigation(event) },
  attributes: { class: 'prose-write focus:outline-none' },
};

/** 把 PM 文档位置 [from, to] 转成屏幕坐标，供 AIInlineCard 浮层定位 */
function computeSelectionRect(
  editor: EditorInstance,
  from: number,
  to: number,
): { top: number; left: number; width: number } {
  try {
    const start = editor.view.coordsAtPos(from);
    const end = editor.view.coordsAtPos(to);
    const top = Math.max(start.bottom, end.bottom);
    const left = Math.min(start.left, end.left);
    const right = Math.max(start.right, end.right);
    return { top, left, width: Math.max(120, right - left) };
  } catch {
    // 文档结构异常时退化到屏幕中心
    return { top: window.innerHeight / 2 - 200, left: window.innerWidth / 2 - 240, width: 480 };
  }
}

/**
 * 编辑器实例桥接：必须渲染在 EditorContent（tiptap EditorProvider）内部。
 *
 * 为什么需要它：novel 的 EditorContent 用 EditorProvider 管理实例，在
 * React 18 StrictMode 下会经历 create→destroy→create，靠 onCreate 回调
 * 存到的 ref 可能停留在「已销毁实例」上（isDestroyed=true），导致后续所有
 * editor 命令变成 no-op（替换/插入全部失效）。
 *
 * useEditor() 响应式返回当前活实例，重建后自动更新，是唯一可靠的真相源。
 */
function EditorInstanceBridge({ onEditor }: { onEditor: (editor: EditorInstance | null) => void }) {
  const { editor } = useEditor();
  useEffect(() => {
    onEditor(editor ?? null);
    return () => onEditor(null);
  }, [editor, onEditor]);
  return null;
}

export default function WritePage({
  story,
  initialChapter,
  chapterNav,
  chapters: chaptersProp,
  onCreateNextChapter,
  onCurrentChapterChange,
  onDraftChange,
  onTitleChange,
  onReorderChapters,
  onOpenApiKeySettings,
  rightPanelOverride,
}: Props) {
  const [chaptersFallback, setChaptersFallback] = useState<Chapter[]>([]);
  const chapters = chaptersProp ?? chaptersFallback;
  // ref 持有 chapters 最新值，让 performSwitch 不依赖 chapters state（避免每次自动保存重建回调）
  const chaptersRef = useRef(chapters);
  chaptersRef.current = chapters;
  const setChapters = setChaptersFallback;
  const [currentId, setCurrentId] = useState<number>(initialChapter.id);
  const [aiBusy, setAiBusy] = useState<AIAction | null>(null);
  const [aiCard, setAiCard] = useState<{
    action: AIAction;
    selectedText: string;
    context: string;
    range: { from: number; to: number };
    anchorRect: { top: number; left: number; width: number };
  } | null>(null);
  const [hasSelection, setHasSelection] = useState(false);
  const [aiAssistantOpen, setAiAssistantOpen] = useState(true);
  const [mobileAIOpen, setMobileAIOpen] = useState(false);
  const [writeMode, setWriteMode] = useState<WriteMode>('chapter');
  const [characters, setCharacters] = useState<CharacterOption[]>(() => {
    try {
      const saved = localStorage.getItem(`characters:${initialChapter.story_id}`);
      return saved ? JSON.parse(saved) : CHARACTER_OPTIONS;
    } catch { return CHARACTER_OPTIONS; }
  });

  // 角色变更时持久化到 localStorage
  useEffect(() => {
    try {
      localStorage.setItem(`characters:${initialChapter.story_id}`, JSON.stringify(characters));
    } catch { /* quota exceeded */ }
  }, [characters, initialChapter.story_id]);
  const [editingCharacter, setEditingCharacter] = useState<CharacterOption | null>(null);
  const [pendingDeleteCharacter, setPendingDeleteCharacter] = useState<CharacterOption | null>(null);

  // 正文字数（不含标题），随编辑器更新实时变化
  const [wordCount, setWordCount] = useState(0);

  // 智能补全开关（localStorage 持久化，详见 useInlineCompleteToggle）
  const [inlineCompleteEnabled, setInlineCompleteEnabled] = useInlineCompleteToggle();

  // 缺失 API Key 时的引导弹窗（用户没激活任何 text 端点）
  const [missingKeyDialog, setMissingKeyDialog] = useState<boolean>(false);

  /** 校验当前文本模型端点是否已配置激活；未配置则弹引导框，返回 false */
  const ensureTextApiKey = useCallback((): boolean => {
    const user = authStore.getState().user;
    if (user?.has_active_text_endpoint) return true;
    setMissingKeyDialog(true);
    return false;
  }, []);

  const editorRef = useRef<EditorInstance | null>(null);
  // selectionUpdate 监听器引用，用于编辑器实例切换时正确解绑旧监听
  const syncSelectionRef = useRef<() => void>(() => {});
  // 用于触发依赖 editor 的子组件（如 SelectionAIBubble）重新渲染
  const [editorInstance, setEditorInstance] = useState<EditorInstance | null>(null);
  /**
   * 选区气泡的「询问」事件载荷：用户选中文字后点询问，
   * 这里持有引用直到 RightAssistant 的 chat tab 消费完毕（onQuoteConsumed）。
   * capturedAt 用作去重 key，避免同一次点击因 props 引用变化重复触发。
   */
  const [pendingAskQuote, setPendingAskQuote] = useState<{
    text: string;
    from: number;
    to: number;
    capturedAt: number;
  } | null>(null);
  // 最近一次"非空"PM 选区快照。点击 TopBar 按钮时编辑器会失焦、选区被 ProseMirror collapse，
  // 必须用这个快照才能拿到用户真实选中的范围。
  const lastPMSelectionRef = useRef<{ from: number; to: number } | null>(null);
  const aiWriter = useAIWriter(() => editorRef.current);
  const initialContentHTML = useRef<string>(initialChapter.novel_content ?? '');
  // 用 ref 跟踪当前章节 id，避免 handleEditorUpdate 闭包带 stale id
  const currentIdRef = useRef<number>(initialChapter.id);
  useEffect(() => {
    currentIdRef.current = currentId;
  }, [currentId]);

  // 编辑器滚动容器：切章后需重置到顶部
  const editorScrollRef = useRef<HTMLElement>(null);

  // 智能补全：进行中的请求 + 触发防抖
  const inlineCtrlRef = useRef<AbortController | null>(null);
  const inlineTimerRef = useRef<number | null>(null);
  const lastRejectAtRef = useRef<number>(0);
  // 用 ref 跟踪开关，避免在闭包中拿到旧值
  const inlineEnabledRef = useRef(inlineCompleteEnabled);
  useEffect(() => {
    inlineEnabledRef.current = inlineCompleteEnabled;
    if (!inlineCompleteEnabled) {
      // 关掉时立即清掉灰字 + 取消请求
      inlineCtrlRef.current?.abort();
      inlineCtrlRef.current = null;
      if (inlineTimerRef.current) {
        window.clearTimeout(inlineTimerRef.current);
        inlineTimerRef.current = null;
      }
      editorRef.current?.commands.clearInlineSuggestion();
    }
  }, [inlineCompleteEnabled]);

  // 卸载时清理：保存草稿 + 取消请求
  useEffect(() => {
    return () => {
      inlineCtrlRef.current?.abort();
      if (inlineTimerRef.current) window.clearTimeout(inlineTimerRef.current);
      // 编辑器卸载前保存当前章节草稿（fire-and-forget）
      const editor = editorRef.current;
      const chapterId = currentIdRef.current;
      if (editor) {
        debouncedSave.cancel();
        const html = editor.getHTML();
        if (html && html !== '<p></p>') {
          updateChapterContent(chapterId, html).catch(() => {});
        }
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 监听 Esc：用户主动拒绝灰字 → 3 秒内不再自动触发，避免烦人
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      // 仅当当前有进行中或已显示的建议
      if (inlineCtrlRef.current || inlineTimerRef.current) {
        lastRejectAtRef.current = Date.now();
      }
    };
    window.addEventListener('keydown', handler, true);
    return () => window.removeEventListener('keydown', handler, true);
  }, []);

  useEffect(() => {
    if (chaptersProp) return;
    listChapters(story.id).then(setChaptersFallback).catch(() => setChaptersFallback([initialChapter]));
  }, [story.id, initialChapter, chaptersProp]);

  const debouncedSave = useDebouncedCallback(async (chapterId: number, html: string) => {
    try {
      await updateChapterContent(chapterId, html);
      onDraftChange?.(chapterId, html);
      setChapters((prev) => prev.map((chapter) => (chapter.id === chapterId ? { ...chapter, novel_content: html } : chapter)));
    } catch (error) {
      console.error('autosave failed', error);
      toast.error('自动保存失败', { description: '请检查网络连接，内容可能未保存' });
    }
  }, 1000);

  /**
   * 底层切章：
   * - 保留 Tiptap 实例，仅用 commands.setContent 替换文档（避免 unmount/remount 卡顿）
   * - 将上一章节草稿 fire-and-forget 保存
   * - 同步更新本地 chapters 缓存，避免回切丢失
   */
  const performSwitch = useCallback((targetId: number) => {
    const editor = editorRef.current;
    const prevId = currentIdRef.current;
    if (targetId === prevId) return;

    // 切章先清掉智能补全
    inlineCtrlRef.current?.abort();
    inlineCtrlRef.current = null;
    if (inlineTimerRef.current) {
      window.clearTimeout(inlineTimerRef.current);
      inlineTimerRef.current = null;
    }
    editor?.commands.clearInlineSuggestion();

    // 切章中止所有 AI 任务（续写 + 润色卡片）
    aiWriter.abort();
    setAiBusy(null);
    setAiCard(null);

    // 1) 保存上一章节草稿
    debouncedSave.cancel();
    if (editor) {
      const html = editor.getHTML();
      if (html && html !== '<p></p>') {
        onDraftChange?.(prevId, html);
        setChapters((prev) => prev.map((c) => (c.id === prevId ? { ...c, novel_content: html } : c)));
        updateChapterContent(prevId, html).catch((err) => {
          console.error('switch chapter autosave failed', err);
          toast.error('切章保存失败', { description: '上一章内容可能未保存' });
        });
        // 增量灌入图谱：写完后自动同步，不再需要手动点"构建图谱"
        const graphBuilt = localStorage.getItem(`graphBuilt:${story.id}`);
        if (graphBuilt) {
          buildChapterGraph(story.id, prevId).catch(() => {});
        }
      }
    }

    // 2) 拿目标章节内容（优先本地缓存）
    const target = chaptersRef.current.find((c) => c.id === targetId);
    const targetHTML = target?.novel_content ?? '';
    initialContentHTML.current = targetHTML;

    // 3) 就地替换编辑器内容，不重建实例
    if (editor) {
      // emitUpdate=false 避免触发 onUpdate 导致错误保存
      editor.commands.setContent(targetHTML || '<p></p>', false);
      editor.commands.focus('start');
      // 切章后更新字数
      const plainText = editor.getText();
      setWordCount(plainText.replace(/\s+/g, '').length);
    }

    // 切章后滚动回顶部，避免停留在上一章的阅读位置
    requestAnimationFrame(() => {
      editorScrollRef.current?.scrollTo({ top: 0, behavior: 'auto' });
    });

    setCurrentId(targetId);
    currentIdRef.current = targetId;
    onCurrentChapterChange?.(targetId);
  }, [debouncedSave, onCurrentChapterChange, onDraftChange, setChapters]);

  // 外部（App 点章节列表）传入新 initialChapter 时，同步切章
  useEffect(() => {
    if (initialChapter.id !== currentIdRef.current) {
      performSwitch(initialChapter.id);
    }
  }, [initialChapter.id, performSwitch]);

  // 进入写作页时：如果图谱已构建且设定面板角色为空，自动从图谱拉取角色
  useEffect(() => {
    if (!story?.id || characters.length > 0) return;
    let cancelled = false;
    (async () => {
      try {
        const built = localStorage.getItem(`graphBuilt:${story.id}`);
        if (!built) return;
        const { listGraphCharacters } = await import('../lib/api/stories');
        const { characters: discovered } = await listGraphCharacters(story.id);
        if (cancelled || !discovered?.length) return;
        // 直接写入 characters state，不走 handleCharactersDiscovered（声明在后面）
        setCharacters((prev) => {
          const existingNames = new Set(prev.map((c) => c.name));
          const newChars: CharacterOption[] = [];
          for (const gc of discovered) {
            if (existingNames.has(gc.name)) continue;
            const attrs = gc.attributes || {};
            newChars.push({
              id: `graph-${gc.uuid || Date.now() + Math.random()}`,
              name: gc.name,
              roleType: attrs.role_type?.includes('主') ? 'main' : 'secondary',
              gender: (attrs.gender === '女' ? '女' : attrs.gender === '男' ? '男' : '未知') as CharacterOption['gender'],
              tag: attrs.personality || gc.labels?.[0] || '',
              personality: attrs.motivation || attrs.personality || gc.summary || '',
            });
          }
          if (newChars.length === 0) return prev;
          return [...prev, ...newChars];
        });
        toast.success(`图谱中识别出 ${discovered.length} 个角色`, { description: '已添加到设定面板' });
      } catch { /* 图谱不可用则静默忽略 */ }
    })();
    return () => { cancelled = true; };
  }, [story?.id, characters.length]);

  const switchChapter = useCallback((chapterId: number) => {
    performSwitch(chapterId);
  }, [performSwitch]);

  /**
   * 智能补全触发：
   * - 用户输入后调用；防抖 800ms 后发请求
   * - 任何新输入或光标移动都会取消进行中的请求并清掉灰字
   */
  const triggerInlineComplete = useCallback((editor: EditorInstance) => {
    // 不开就不做
    if (!inlineEnabledRef.current) return;

    // 永远先取消上一次
    inlineCtrlRef.current?.abort();
    inlineCtrlRef.current = null;
    if (inlineTimerRef.current) {
      window.clearTimeout(inlineTimerRef.current);
      inlineTimerRef.current = null;
    }
    editor.commands.clearInlineSuggestion();

    // 选区不为空 → 不触发
    const { from, to, empty } = editor.state.selection;
    if (!empty) return;

    // 距上次拒绝 < 3s 不触发
    if (Date.now() - lastRejectAtRef.current < 3000) return;

    // 取光标处的 textBetween：当前段落必须有一定长度，避免空段触发
    const docSize = editor.state.doc.content.size;
    const beforeText = editor.state.doc.textBetween(0, from, '\n', '\n');
    const afterText = editor.state.doc.textBetween(to, docSize, '\n', '\n');
    if (beforeText.trim().length < 4) return;

    // 防抖触发
    // 捕获当前 editor 实例，流式回调中校验一致性，防止 StrictMode 重建后操作错误实例
    const capturedEditor = editor;
    inlineTimerRef.current = window.setTimeout(() => {
      inlineTimerRef.current = null;
      const triggerPos = editor.state.selection.from;
      // 二次校验：光标位置可能已经变了
      if (triggerPos !== from) return;

      // 累积所有 chunk，等到第一个非空字符出现时一次性 set；之后流式 append。
      // 这样可以避开"前几个 chunk 是空白"导致永远不显示的问题。
      let buf = '';
      let shown = false;
      inlineCtrlRef.current = streamInlineComplete({
        before: beforeText,
        after: afterText,
        onDelta: (chunk) => {
          if (!inlineEnabledRef.current) return;
          // 校验 editor 实例一致性，避免 StrictMode 重建后操作已销毁实例
          const currentEd = editorRef.current;
          if (!currentEd || currentEd !== capturedEditor || currentEd.isDestroyed) return;
          buf += chunk;
          if (!shown) {
            const cleaned = buf.replace(/^[\s\n]+/, '');
            if (!cleaned) return; // 还全是空白，继续累积
            shown = true;
            currentEd.commands.setInlineSuggestion(cleaned, triggerPos);
            buf = ''; // 重置，后续 chunk 走 append
          } else {
            currentEd.commands.appendInlineSuggestion(chunk);
          }
        },
        onDone: () => {
          inlineCtrlRef.current = null;
          if (!shown) {
            console.debug('[inline-complete] stream completed with no content');
          }
        },
        onError: (msg) => {
          inlineCtrlRef.current = null;
          const ed = editorRef.current;
          if (ed && !ed.isDestroyed) ed.commands.clearInlineSuggestion();
          // 缺 key：自动关掉开关并弹引导框，避免不停白请求
          if (msg.includes('API Key') || msg.includes('api key')) {
            setInlineCompleteEnabled(false);
            setMissingKeyDialog(true);
          } else if (msg.includes('超时')) {
            // 超时只 debug，不弹 toast（补全功能本身是隐式的）
            console.debug('[inline-complete] timeout');
          } else {
            console.warn('[inline-complete]', msg);
          }
        },
      });
    }, 800);
  }, []);

  const handleEditorUpdate = useCallback(({ editor }: { editor: EditorInstance }) => {
    editorRef.current = editor;
    const html = editor.getHTML();
    // 用 currentIdRef.current 避免 stale closure
    debouncedSave(currentIdRef.current, html);
    // 实时更新正文字数（纯文本去空白后长度，不含标题）
    const plainText = editor.getText();
    setWordCount(plainText.replace(/\s+/g, '').length);
    // 用户输入后触发智能补全（每次输入都会先取消旧请求并清掉灰字）
    triggerInlineComplete(editor);
  }, [debouncedSave, triggerInlineComplete]);

  // 保存成功后，延迟拉取图谱中新增的角色（增量图谱更新需要几秒处理时间）
  const lastGraphSyncRef = useRef(0);
  useEffect(() => {
    if (!story?.id) return;
    // 每次 wordCount 变化说明有新内容写入，但不要太频繁
    const now = Date.now();
    if (now - lastGraphSyncRef.current < 30000) return; // 最少30秒同步一次
    lastGraphSyncRef.current = now;

    const timer = setTimeout(async () => {
      try {
        const built = localStorage.getItem(`graphBuilt:${story.id}`);
        if (!built) return;
        const { listGraphCharacters } = await import('../lib/api/stories');
        const { characters: discovered } = await listGraphCharacters(story.id);
        if (!discovered?.length) return;
        setCharacters((prev) => {
          const existingNames = new Set(prev.map((c) => c.name));
          const newChars: CharacterOption[] = [];
          for (const gc of discovered) {
            if (existingNames.has(gc.name)) continue;
            const attrs = gc.attributes || {};
            newChars.push({
              id: `graph-${gc.uuid || Date.now() + Math.random()}`,
              name: gc.name,
              roleType: attrs.role_type?.includes('主') ? 'main' : 'secondary',
              gender: (attrs.gender === '女' ? '女' : attrs.gender === '男' ? '男' : '未知') as CharacterOption['gender'],
              tag: attrs.personality || gc.labels?.[0] || '',
              personality: attrs.motivation || attrs.personality || gc.summary || '',
            });
          }
          if (newChars.length === 0) return prev;
          toast.success(`发现新角色：${newChars.map(c => c.name).join('、')}`, { description: '已添加到设定面板' });
          return [...prev, ...newChars];
        });
      } catch { /* 静默 */ }
    }, 8000); // 保存后等8秒让图谱处理完
    return () => clearTimeout(timer);
  }, [wordCount, story?.id]);

  /**
   * 由 EditorInstanceBridge 在 Provider 内部用 useEditor() 拿到当前活实例后调用。
   * StrictMode 重建编辑器时，旧实例传 null（解绑），新实例重新绑定，
   * 保证 editorRef 永远指向「活」的实例，避免命令发给已销毁实例变 no-op。
   */
  const handleEditorReady = useCallback((editor: EditorInstance | null) => {
    // 解绑旧实例的监听
    const prev = editorRef.current;
    if (prev && prev !== editor) {
      prev.off('selectionUpdate', syncSelectionRef.current);
    }

    editorRef.current = editor;
    setEditorInstance(editor);
    if (!editor) return;

    // 初始化正文字数（首次加载/刷新时 onUpdate 不会触发）
    const initialPlainText = editor.getText();
    setWordCount(initialPlainText.replace(/\s+/g, '').length);

    const syncSelection = () => {
      const { from, to, empty } = editor.state.selection;
      setHasSelection(!empty);
      if (!empty) lastPMSelectionRef.current = { from, to };
    };
    syncSelectionRef.current = syncSelection;
    syncSelection();
    editor.on('selectionUpdate', syncSelection);
  }, []);

  const handleCreateChapter = async () => {
    if (onCreateNextChapter) {
      const chapter = await onCreateNextChapter();
      if (chapter) await switchChapter(chapter.id);
      return;
    }
    try {
      const chapter = await createNextChapter(story.id);
      setChapters((prev) => [...prev, chapter]);
      await switchChapter(chapter.id);
    } catch (error: unknown) {
      toast.error('新建章节失败', { description: error instanceof Error ? error.message : '未知错误' });
    }
  };

  const handleAI = async (action: AIAction, selectionSnapshot?: SelectionSnapshot) => {
    const editor = editorRef.current;
    if (!editor || aiBusy) return;
    if (!ensureTextApiKey()) return;

    let selectedText = '';
    let contextText = '';
    let from = editor.state.selection.from;
    let to = editor.state.selection.to;

    if (action === 'continue') {
      const fullText = editor.getText().trim();
      if (!fullText) {
        toast.info('当前章节还没有正文，先写几句话再让 AI 续写吧');
        return;
      }
      // 限制：少于 15 个有效字符（去空白）的内容，AI 难以判断风格，容易瞎写
      if (fullText.replace(/\s+/g, '').length < 15) {
        toast.info('正文太短，请先写至少 15 个字让 AI 了解风格');
        return;
      }
      contextText = fullText.slice(Math.max(0, fullText.length - 1500));
    } else {
      // 选区获取优先级：
      //   1) 气泡传入的 PM 位置快照（在 selectionchange 时同步捕获，最可靠）
      //   2) lastPMSelectionRef（TopBar 路径：点击按钮瞬间失焦，PM 选区已 collapse，但快照还在）
      //   3) editor.state.selection（兜底）
      let resolved = false;
      if (selectionSnapshot && selectionSnapshot.from !== selectionSnapshot.to) {
        // 直接使用气泡捕获时的 PM 位置，跳过不稳定的 posAtDOM 转换
        // （点击按钮后 React re-render 可能重建 DOM，导致 posAtDOM 返回 -1）
        from = selectionSnapshot.from;
        to = selectionSnapshot.to;
        selectedText = selectionSnapshot.text;
        resolved = true;
      }
      if (!resolved && lastPMSelectionRef.current && lastPMSelectionRef.current.from !== lastPMSelectionRef.current.to) {
        from = lastPMSelectionRef.current.from;
        to = lastPMSelectionRef.current.to;
        // 用 PM 位置直接取文本，避免依赖陈旧的 DOM
        const docSize = editor.state.doc.content.size;
        if (from <= docSize && to <= docSize) {
          selectedText = editor.state.doc.textBetween(from, to, '\n');
          resolved = true;
        }
      }
      if (!resolved) {
        if (from === to) {
          toast.info('请先选中要处理的文字');
          return;
        }
        selectedText = editor.state.doc.textBetween(from, to, '\n');
      }
      // 选区动作的最低长度由 SelectionAIBubble 自己拦截；
      // 这里只做兜底：纯空白选区拒绝
      if (!selectedText.trim()) {
        toast.info('选中的内容是空白');
        return;
      }
    }

    if (action === 'continue') {
      // 续写：追加型动作，直接流式写入文档末尾，不走卡片
      setAiBusy(action);
      aiWriter.start({
        action,
        text: selectedText,
        context: contextText,
        range: undefined,
        onDone: () => setAiBusy(null),
        onError: (message) => {
          setAiBusy(null);
          toast.error('AI 调用失败', { description: message });
        },
      });
      return;
    }

    // 选区动作：弹出卡片浮层，原文不动，由用户决定要不要采纳
    const anchorRect = computeSelectionRect(editor, from, to);
    // 为选区动作提供上下文：只取选区前后文，不包含选区本身
    // 若把选区也放入 context，AI 会看到双份原文，导致缩写/扩写偏向返回原文
    const docSize = editor.state.doc.content.size;
    const contextBefore = Math.max(0, from - 500);
    const contextAfter = Math.min(docSize, to + 500);
    const beforeText = editor.state.doc.textBetween(contextBefore, from, '\n');
    const afterText = editor.state.doc.textBetween(to, contextAfter, '\n');
    const selectionContext = [beforeText, afterText].filter(Boolean).join('\n');
    setAiCard({
      action,
      selectedText,
      context: selectionContext,
      range: { from, to },
      anchorRect,
    });
  };

  const handleAbortAI = () => {
    aiWriter.abort();
    setAiBusy(null);
  };

  const handleOpenCharacterList = () => {
    setWriteMode('characters');
  };

  /** 图谱识别出角色后，同步到设定面板 */
  const handleCharactersDiscovered = useCallback((discovered: GraphCharacter[]) => {
    setCharacters((prev) => {
      // 去重：已有角色名不再重复添加
      const existingNames = new Set(prev.map((c) => c.name));
      const newChars: CharacterOption[] = [];
      for (const gc of discovered) {
        if (existingNames.has(gc.name)) continue;
        const attrs = gc.attributes || {};
        newChars.push({
          id: `graph-${gc.uuid || Date.now() + Math.random()}`,
          name: gc.name,
          roleType: attrs.role_type?.includes('主') ? 'main' : 'secondary',
          gender: (attrs.gender === '女' ? '女' : attrs.gender === '男' ? '男' : '未知') as CharacterOption['gender'],
          tag: attrs.personality || gc.labels?.[0] || '',
          personality: attrs.motivation || attrs.personality || gc.summary || '',
        });
      }
      if (newChars.length === 0) return prev;
      return [...prev, ...newChars];
    });
    toast.success(`AI 识别出 ${discovered.length} 个角色`, { description: '已添加到设定面板' });
  }, []);

  const handleAddCharacter = (roleType: CharacterRoleType) => {
    const nextIndex = characters.filter((character) => character.roleType === roleType).length + 1;
    const newCharacter: CharacterOption = {
      id: `${roleType}-${Date.now()}`,
      name: '未命名',
      roleType,
      gender: '男',
      tag: roleType === 'main' ? '主要角色' : '次要角色',
      personality: '待补充',
    };
    setCharacters((prev) => [...prev, newCharacter]);
    setEditingCharacter(newCharacter);
    setWriteMode('characterEdit');
    toast.success(`已添加第 ${nextIndex} 个${roleType === 'main' ? '主要角色' : '次要角色'}`);
  };

  const handleGenerateCharacter = (roleType: CharacterRoleType) => {
    const generatedCharacter: CharacterOption = roleType === 'main'
      ? { id: `generated-main-${Date.now()}`, name: `生成主角${characters.length + 1}`, roleType, gender: '未知', tag: '剧情核心', personality: '目标明确' }
      : { id: `generated-secondary-${Date.now()}`, name: `生成配角${characters.length + 1}`, roleType, gender: '未知', tag: '剧情辅助', personality: '特点鲜明' };
    setCharacters((prev) => [...prev, generatedCharacter]);
    toast.success('已生成角色');
  };

  const handleEditCharacter = (character: CharacterOption) => {
    setEditingCharacter(character);
    setWriteMode('characterEdit');
  };

  const handleDeleteCharacter = (characterId: string) => {
    const targetCharacter = characters.find((character) => character.id === characterId);
    if (!targetCharacter) return;
    setPendingDeleteCharacter(targetCharacter);
  };

  const confirmDeleteCharacter = () => {
    if (!pendingDeleteCharacter) return;
    const characterId = pendingDeleteCharacter.id;
    setCharacters((prev) => prev.filter((character) => character.id !== characterId));
    if (editingCharacter?.id === characterId) {
      setEditingCharacter(null);
      setWriteMode('characters');
    }
    setPendingDeleteCharacter(null);
    toast.success('角色已删除');
  };

  const handleBackToCharacterList = () => {
    setWriteMode('characters');
  };

  const handleBackToChapter = () => {
    setWriteMode('chapter');
  };

  const currentIndex = chapters.findIndex((chapter) => chapter.id === currentId);
  const prevChapter = currentIndex > 0 ? chapters[currentIndex - 1] : null;
  const nextChapter = currentIndex >= 0 && currentIndex < chapters.length - 1 ? chapters[currentIndex + 1] : null;
  const currentChapter = currentIndex >= 0 ? chapters[currentIndex] : initialChapter;

  // 章节标题持久化（blur/Enter 时触发）
  const handleTitleCommit = useCallback(
    async (nextTitle: string) => {
      const cid = currentChapter.id;
      // 乐观更新：先通知父级同步左侧目录，再发请求
      onTitleChange?.(cid, nextTitle);
      try {
        await updateChapterMeta(cid, { title: nextTitle });
      } catch (err: unknown) {
        toast.error('保存标题失败', { description: err instanceof Error ? err.message : '未知错误' });
      }
    },
    [currentChapter.id, onTitleChange],
  );

  /**
   * 章号修改：把当前章节"插入"到目标位置，其它章节按方向顺延。
   * 例如：第3章改成第5章 → 原3-5之间整体上移一格；改成第1章 → 原1-2下移一格。
   */
  const handleChapterNumberCommit = useCallback(
    (nextNumber: number) => {
      const cid = currentChapter.id;
      const oldNumber = currentChapter.chapter_number;
      if (nextNumber === oldNumber) return;

      // 按当前 chapter_number 排序，保证算法基于稳定顺序
      const sorted = [...chapters].sort((a, b) => a.chapter_number - b.chapter_number);
      const target = sorted.find((c) => c.id === cid);
      if (!target) return;

      // 1) 移除当前章节
      const without = sorted.filter((c) => c.id !== cid);
      // 2) 在目标 chapter_number 位置插入（位置索引 = nextNumber - 1）
      const insertIdx = Math.max(0, Math.min(nextNumber - 1, without.length));
      without.splice(insertIdx, 0, target);
      // 3) 重排 chapter_number 为 1..N（保证连续）
      const rebased: Chapter[] = without.map((c, i) => ({ ...c, chapter_number: i + 1 }));
      onReorderChapters?.(rebased);
    },
    [chapters, currentChapter.id, currentChapter.chapter_number, onReorderChapters],
  );

  return (
    <div className="h-full text-stone-800 pr-3 pb-3 pl-3 pt-3">
      <PanelGroup direction="horizontal" autoSaveId="lazilynovel.write.layout.v1" className="h-full">
        {chapterNav ? (
          <>
            <Panel defaultSize={16} minSize={12} maxSize={28} className="hidden md:block">
              {chapterNav}
            </Panel>
            <ResizeBar />
          </>
        ) : null}

        <Panel minSize={30} className="px-3">
          {writeMode === 'characters' ? (
            <CharacterListEditorPanel
              characters={characters}
              onAddCharacter={handleAddCharacter}
              onGenerateCharacter={handleGenerateCharacter}
              onEditCharacter={handleEditCharacter}
              onDeleteCharacter={handleDeleteCharacter}
              onBack={handleBackToChapter}
            />
          ) : writeMode === 'characterEdit' && editingCharacter ? (
            <CharacterEditPanel character={editingCharacter} onBack={handleBackToCharacterList} />
          ) : (
            <div className="h-full flex flex-col min-w-0 rounded-2xl border border-stone-200/80 shadow-sm overflow-hidden skin-surface">
              <TopBar
                onAI={handleAI}
                aiBusy={aiBusy}
                hasSelection={hasSelection}
                onAbortAI={handleAbortAI}
                inlineCompleteEnabled={inlineCompleteEnabled}
                onToggleInlineComplete={() => {
                  // 关 → 开：先校验 key
                  if (!inlineCompleteEnabled && !ensureTextApiKey()) return;
                  setInlineCompleteEnabled((v) => !v);
                }}
                wordCount={wordCount}
              />
              {/* 图谱引导横幅：首次进入提示构建图谱 */}
              {!localStorage.getItem(`graphBuilt:${story.id}`) && !localStorage.getItem(`graphDismissed:${story.id}`) && (
                <div className="flex items-center gap-2 px-4 py-2 bg-violet-50 border-b border-violet-100 text-xs text-violet-700 shrink-0">
                  <Sparkles size={14} />
                  <span>开启 AI 深度分析？点击右侧「AI 助手」→「走向预测」→「构建图谱」，自动识别角色、关系和伏笔</span>
                  <button
                    onClick={() => localStorage.setItem(`graphDismissed:${story.id}`, '1')}
                    className="ml-auto text-violet-400 hover:text-violet-600"
                  >
                    ✕
                  </button>
                </div>
              )}
              <main ref={editorScrollRef} className="flex-1 overflow-y-auto flex flex-col">
                <div className="w-full max-w-[760px] mx-auto px-6 md:px-12 pt-10 pb-6 flex-1">
                  <ChapterTitleBar
                    chapterNumber={currentChapter.chapter_number}
                    title={currentChapter.title ?? ''}
                    maxNumber={chapters.length}
                    onTitleCommit={handleTitleCommit}
                    onChapterNumberCommit={handleChapterNumberCommit}
                  />
                  <EditorRoot key={currentChapter.id}>
                    <EditorContent
                      extensions={editorExtensions}
                      initialContent={(currentChapter.novel_content ?? '<p></p>') as unknown as JSONContent}
                      onUpdate={handleEditorUpdate}
                      editorProps={editorProps}
                    >
                      <EditorInstanceBridge onEditor={handleEditorReady} />
                      <EditorCommand className="z-50 h-auto max-h-[330px] w-72 overflow-y-auto rounded-lg border border-stone-200 bg-white shadow-lg p-1">
                        <EditorCommandEmpty className="px-3 py-2 text-xs text-stone-400">没有匹配的命令</EditorCommandEmpty>
                        <EditorCommandList />
                      </EditorCommand>
                    </EditorContent>
                  </EditorRoot>
                  <SelectionAIBubble
                    editor={editorInstance}
                    busy={Boolean(aiBusy) || Boolean(aiCard)}
                    onAction={(action, selection) => handleAI(action, selection)}
                    onAsk={(selection) => {
                      // 点「询问」：把选中文字打到右侧栏 AI 对话 Tab，
                      // 由 RightAssistant 的 useEffect(capturedAt) 触发自动切 tab。
                      // 同时确保 AI 助手是展开的（折叠时点询问就自动展开）。
                      if (!aiAssistantOpen) setAiAssistantOpen(true);
                      setPendingAskQuote({
                        text: selection.text,
                        from: selection.from,
                        to: selection.to,
                        capturedAt: Date.now(),
                      });
                    }}
                  />
                  {aiCard && (
                    <AIInlineCard
                      action={aiCard.action}
                      selectedText={aiCard.selectedText}
                      context={aiCard.context}
                      range={aiCard.range}
                      anchorRect={aiCard.anchorRect}
                      onReplace={(text, range) => {
                        const ed = editorRef.current;
                        if (!ed) {
                          setAiCard(null);
                          return;
                        }
                        const docSize = ed.state.doc.content.size;
                        const safeFrom = Math.max(0, Math.min(range.from, docSize));
                        const safeTo = Math.max(safeFrom, Math.min(range.to, docSize));

                        // 只要 range 在文档范围内就直接替换
                        const canReplace = safeTo > safeFrom && safeTo <= docSize;

                        if (canReplace) {
                          ed.chain()
                            .focus()
                            .insertContentAt({ from: safeFrom, to: safeTo }, text)
                            .run();
                        } else {
                          // range 失效（文档已被修改），在光标位置插入
                          toast.info('原文已被修改，替换内容已插入到光标位置');
                          const cursor = ed.state.selection.from;
                          ed.chain()
                            .focus()
                            .insertContentAt(cursor, text)
                            .run();
                        }
                        lastPMSelectionRef.current = null;
                        setAiCard(null);
                      }}
                      onInsertAfter={(text, range) => {
                        const ed = editorRef.current;
                        if (ed) {
                          const docSize = ed.state.doc.content.size;
                          const safeTo = Math.max(0, Math.min(range.to, docSize));
                          // 在选区末尾插入新段落 + 内容
                          ed.chain()
                            .focus()
                            .setTextSelection({ from: safeTo, to: safeTo })
                            .insertContent(`\n\n${text}`)
                            .run();
                        }
                        lastPMSelectionRef.current = null;
                        setAiCard(null);
                      }}
                      onClose={() => setAiCard(null)}
                    />
                  )}
                </div>

                {/* 翻页栏：始终贴底；正文短时由 mt-auto 顶到底 */}
                <div className="w-full max-w-[760px] mx-auto px-6 md:px-12 pb-8 pt-4 mt-auto flex items-center justify-between text-xs text-stone-400 border-t border-stone-100">
                  <button onClick={() => prevChapter && switchChapter(prevChapter.id)} disabled={!prevChapter} className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg hover:bg-stone-50 hover:text-stone-700 disabled:opacity-30 disabled:cursor-not-allowed transition">
                    <ChevronLeft size={13} /> {prevChapter ? `第 ${prevChapter.chapter_number} 话` : '已是第一话'}
                  </button>
                  <button onClick={() => (nextChapter ? switchChapter(nextChapter.id) : handleCreateChapter())} className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg hover:bg-stone-50 hover:text-emerald-600 transition">
                    {nextChapter ? `第 ${nextChapter.chapter_number} 话` : '新建下一话'} <ChevronRight size={13} />
                  </button>
                </div>
              </main>
            </div>
          )}
        </Panel>

        {aiAssistantOpen ? (
          <>
            <ResizeBar />
            <Panel defaultSize={20} minSize={14} maxSize={36}>
              {rightPanelOverride ? (
                rightPanelOverride({ chapter: currentChapter })
              ) : (
                <RightAssistant
                  collapsed={false}
                  onToggle={() => setAiAssistantOpen(false)}
                  onOpenCharacterList={handleOpenCharacterList}
                  onCharactersDiscovered={handleCharactersDiscovered}
                  storyId={story.id}
                  storyTitle={story.title}
                  storyDescription={story.description ?? undefined}
                  storyGenre={story.genre ?? undefined}
                  storyEra={story.era ?? undefined}
                  getChapterContent={() => {
                    const ed = editorRef.current;
                    return ed ? ed.getText() : '';
                  }}
                  pendingAskQuote={pendingAskQuote}
                  onAskQuoteConsumed={() => setPendingAskQuote(null)}
                />
              )}
            </Panel>
          </>
        ) : (
          rightPanelOverride ? null : (
            <RightAssistant
              collapsed
              onToggle={() => setAiAssistantOpen(true)}
              onOpenCharacterList={handleOpenCharacterList}
              onCharactersDiscovered={handleCharactersDiscovered}
              storyId={story.id}
              storyTitle={story.title}
              storyDescription={story.description ?? undefined}
              storyGenre={story.genre ?? undefined}
              storyEra={story.era ?? undefined}
              getChapterContent={() => {
                const ed = editorRef.current;
                return ed ? ed.getText() : '';
              }}
            />
          )
        )}
      </PanelGroup>

      {/* xl 以下：浮动 AI 助手按钮 + 全屏 overlay */}
      <div className="xl:hidden">
        {!mobileAIOpen && (
          <button
            onClick={() => setMobileAIOpen(true)}
            className="fixed bottom-6 right-6 z-40 flex h-12 w-12 items-center justify-center rounded-full bg-violet-600 text-white shadow-lg hover:bg-violet-700 transition"
            title="AI 助手"
          >
            <Sparkles size={22} />
          </button>
        )}
        {mobileAIOpen && (
          <div className="fixed inset-0 z-50 bg-white flex flex-col">
            <div className="flex items-center justify-between px-4 py-3 border-b border-stone-200 shrink-0">
              <h2 className="text-sm font-semibold text-stone-800">AI 助手</h2>
              <button
                onClick={() => setMobileAIOpen(false)}
                className="text-stone-400 hover:text-stone-600"
              >
                ✕
              </button>
            </div>
            <div className="flex-1 overflow-y-auto">
              {rightPanelOverride ? (
                rightPanelOverride({ chapter: currentChapter })
              ) : (
                <RightAssistant
                  collapsed={false}
                  onToggle={() => setMobileAIOpen(false)}
                  onOpenCharacterList={handleOpenCharacterList}
                  onCharactersDiscovered={handleCharactersDiscovered}
                  storyId={story.id}
                  storyTitle={story.title}
                  storyDescription={story.description ?? undefined}
                  storyGenre={story.genre ?? undefined}
                  storyEra={story.era ?? undefined}
                  getChapterContent={() => {
                    const ed = editorRef.current;
                    return ed ? ed.getText() : '';
                  }}
                  pendingAskQuote={pendingAskQuote}
                  onAskQuoteConsumed={() => setPendingAskQuote(null)}
                />
              )}
            </div>
          </div>
        )}
      </div>
      <ConfirmDialog
        open={Boolean(pendingDeleteCharacter)}
        title="删除角色"
        message={pendingDeleteCharacter ? `确认删除角色「${pendingDeleteCharacter.name}」吗？删除后当前页面不会保留这个角色。` : ''}
        confirmText="删除"
        danger
        onConfirm={confirmDeleteCharacter}
        onCancel={() => setPendingDeleteCharacter(null)}
      />
      <ConfirmDialog
        open={missingKeyDialog}
        title="尚未配置文本模型"
        message={
          <span>
            AI 功能需要先在「API 设置」里添加并激活一个文本模型端点。
            <br />
            支持任何 OpenAI 兼容服务（DeepSeek / 通义千问 / 火山豆包 / 自建网关 / Ollama 等）。
            <br />
            点击「去设置」打开 API Key 设置弹窗。
          </span>
        }
        confirmText="去设置"
        cancelText="稍后"
        onConfirm={() => {
          setMissingKeyDialog(false);
          onOpenApiKeySettings?.();
        }}
        onCancel={() => setMissingKeyDialog(false)}
      />
    </div>
  );
}
