/**
 * WritePage — 小说写作主战场（壳组件）。
 *
 * 核心逻辑已拆分到 hooks：
 * - useInlineSuggestion: 内联智能补全
 * - useChapterSwitch: 章节切换 + 自动保存
 * - useAICard: AI 卡片交互（选区动作 / 续写）
 * - useCharacterCRUD: 角色 CRUD + 图谱同步
 *
 * 本文件只做：组合 hooks → 计算 derived → 渲染布局。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { MessageCircle } from 'lucide-react';
import FactExtractionBanner from './shared/FactExtractionBanner';
import { type EditorInstance } from 'novel';
import { Panel, PanelGroup } from 'react-resizable-panels';
import {
  createNextChapter,
  getChapter,
  listChapters,
  updateChapterMeta,
  type Chapter,
  type Story,
} from '../lib/api';
import ResizeBar from '../components/ResizeBar';
import ConfirmDialog from '../components/ConfirmDialog';
import PlanDraft, { type DraftTarget } from './writePage/PlanDraft';
import { getVersion } from './writePage/contentVersions';
import { clearPlans, draftPlan } from './writePage/chapterPlanStore';
import { RightAssistant } from './writePage/AssistantPanels';
import { useAssistantStore } from './writePage/assistantStore';
import { textToHtml } from './writePage/AssistantChatPanel';
import { useWritingRecall } from './writePage/useWritingRecall';
import { canPourDelta, resolveChapterId, shouldReloadAfterWrite } from './writePage/liveWrite';
import CharacterSnapshotPopover from './writePage/CharacterSnapshotPopover';
import { CharacterListEditorPanel, CharacterEditPanel } from './writePage/CharacterPanels';
import WritePageEditor from './writePage/WritePageEditor';
import DraftRecoveryBanner from './writePage/DraftRecoveryBanner';
import { useDraftRecovery } from './writePage/useDraftRecovery';
import FindReplaceDialog from './writePage/FindReplaceDialog';
import PostWriteInterviewModal from './writePage/PostWriteInterviewModal';
import { usePostWriteInterviewNudge } from './writePage/usePostWriteInterviewNudge';
import { type WriteMode } from './writePage/types';
import type { SaveState } from './writePage/types';
import { useAssistantUIState } from './writePage/useAssistantUIState';
import { useCharacterPanelState } from './writePage/useCharacterPanelState';
import { useInlineSuggestion } from './writePage/useInlineSuggestion';
import { useChapterSwitch } from './writePage/useChapterSwitch';
import { isSaveShortcut } from './writePage/saveShortcut';
import { useAICard } from './writePage/useAICard';
import { useCharacterCRUD } from './writePage/useCharacterCRUD';
import { useInlineCompleteToggle } from '../hooks/useInlineCompleteToggle';
import { useAIWriter } from '../hooks/useAIWriter';
import { LS_KEYS, lsGetString, lsRemove, lsSetJSON } from '../lib/persist';
import { getStoryStyle } from '../lib/api/styleSample';
import { cancelTask, getTaskStatus, listTasks } from '../lib/api/graph';
import './home/v2/home-v2.css';
import './write-page-v2.css';

interface Props {
  story: Story;
  initialChapter: Chapter;
  chapterNav?: React.ReactNode;
  chapters?: Chapter[];
  /** 计数单位：小说「章」，剧本作品「集」 */
  unit?: string;
  /** 专注模式：只留纸面（状态由 App 顶栏共享） */
  focusMode?: boolean;
  onCreateNextChapter?: () => Promise<Chapter | null>;
  onCurrentChapterChange?: (chapterId: number) => void;
  onDraftChange?: (chapterId: number, html: string) => void;
  onTitleChange?: (chapterId: number, title: string) => void;
  onReorderChapters?: (next: Chapter[]) => void;
  onOpenApiKeySettings?: () => void;
  /** 跳转到独立「设定」页（走向预测的同步记忆引导用） */
  onGoToSettingsPage?: () => void;
  /** 跳转到世界观指定栏目 */
  onOpenWorld?: (tab?: string) => void;
  /** AI 对话通过工具写入章节后刷新章节树（附写入信息） */
  onChaptersChanged?: (info?: import('./writePage/AssistantChatPanel').AiWriteInfo) => void;
  /** 目录面板查找替换改到了当前章节：递增后重载编辑器（丢弃本地缓冲） */
  reloadSignal?: number;
}

export default function WritePage({
  story,
  initialChapter,
  chapterNav,
  chapters: chaptersProp,
  unit = '章',
  focusMode = false,
  onCreateNextChapter,
  onCurrentChapterChange,
  onDraftChange,
  onTitleChange,
  onReorderChapters,
  onOpenApiKeySettings,
  onGoToSettingsPage,
  onOpenWorld,
  onChaptersChanged,
  reloadSignal,
}: Props) {
  // ── Chapter state ──
  const [chaptersFallback, setChaptersFallback] = useState<Chapter[]>([]);
  const chapters = chaptersProp ?? chaptersFallback;
  const setChapters = setChaptersFallback;
  const [currentId, setCurrentId] = useState<number>(initialChapter.id);
  const currentIdRef = useRef<number>(initialChapter.id);
  const editorContentChapterIdRef = useRef<number>(initialChapter.id);
  useEffect(() => { currentIdRef.current = currentId; }, [currentId]);

  // ── UI state ──
  const assistantUI = useAssistantUIState();
  const { aiAssistantOpen, setAiAssistantOpen, mobileAIOpen, setMobileAIOpen } = assistantUI;
  const [writeMode, setWriteMode] = useState<WriteMode>('chapter');
  const [wordCount, setWordCount] = useState(0);
  const [saveState, setSaveState] = useState<SaveState>('saved');
  const [inlineCompleteEnabled, setInlineCompleteEnabled] = useInlineCompleteToggle();
  const [missingKeyDialog, setMissingKeyDialog] = useState<boolean>(false);
  // 章节内查找替换弹窗（顶部「替换」按钮打开）
  const [findReplaceOpen, setFindReplaceOpen] = useState(false);

  // ── Editor refs ──
  const editorRef = useRef<EditorInstance | null>(null);
  const aiLockedEditorRef = useRef<{ editor: EditorInstance; wasEditable: boolean } | null>(null);
  const liveWriteRef = useRef<{
    active: boolean;
    chapterNumber: number | null;
    chapterId: number | null;
    buffer: string;
    timer: number;
    poured: boolean;
  }>({ active: false, chapterNumber: null, chapterId: null, buffer: '', timer: 0, poured: false });
  const syncSelectionRef = useRef<() => void>(() => {});
  const [editorInstance, setEditorInstance] = useState<EditorInstance | null>(null);
  const lastPMSelectionRef = useRef<{ from: number; to: number } | null>(null);
  const getEditor = useCallback(() => editorRef.current, []);
  const hasAIEditorPreview = useCallback(() => {
    const preview = liveWriteRef.current;
    return preview.chapterId === editorContentChapterIdRef.current
      && (preview.active || preview.poured);
  }, []);
  const releaseAIEditorLock = useCallback(() => {
    const held = aiLockedEditorRef.current;
    if (!held) return;
    aiLockedEditorRef.current = null;
    if (!held.editor.isDestroyed) held.editor.setEditable(held.wasEditable, false);
  }, []);
  const lockAIEditor = useCallback(() => {
    const editor = editorRef.current;
    if (!editor || editor.isDestroyed || aiLockedEditorRef.current?.editor === editor) return;
    releaseAIEditorLock();
    aiLockedEditorRef.current = { editor, wasEditable: editor.isEditable };
    editor.setEditable(false, false);
    toast.info('AI 正在写入本章，编辑器暂时只读', {
      id: 'ai-editor-preview-readonly',
      description: '需要手动编辑时，可在右侧停止生成；结束后会自动恢复。',
    });
  }, [releaseAIEditorLock]);

  // ── AI 向导落地任务：进入写作页后自动打开 AI 对话，由对话 agent 撰写第一章 ──
  // （对话 agent 自带读大纲/读角色工具，写章节走 create/append/rewrite 工具落库，
  //   完成后通过 onChaptersChanged 刷新目录与编辑器，无需这里直接流式写编辑器）
  const setAutoSendChat = useAssistantStore((s) => s.setAutoSendChat);
  const chatAutoSendRef = useRef(false);
  const autoSendStoryIdRef = useRef(story.id);
  useEffect(() => {
    if (autoSendStoryIdRef.current !== story.id) {
      autoSendStoryIdRef.current = story.id;
      chatAutoSendRef.current = false;
    }
    if (chatAutoSendRef.current) return;
    const raw = lsGetString(LS_KEYS.pendingChatGen);
    if (!raw) return;
    let task: { storyId: number; message: string; planningTaskId?: string };
    try {
      task = JSON.parse(raw);
    } catch {
      lsRemove(LS_KEYS.pendingChatGen);
      return;
    }
    if (task.storyId !== story.id) return;
    const sendOnce = () => {
      if (chatAutoSendRef.current || lsGetString(LS_KEYS.pendingChatGen) !== raw) return;
      chatAutoSendRef.current = true;
      lsRemove(LS_KEYS.pendingChatGen);
      setAutoSendChat(task.message || '请写第1章正文');
      setAiAssistantOpen(true);
    };
    if (!task.planningTaskId) {
      sendOnce();
      return;
    }
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    const poll = async () => {
      try {
        const state = await getTaskStatus(task.planningTaskId!);
        if (cancelled) return;
        failures = 0;
        if (state.status === 'pending' || state.status === 'processing') {
          setPlanningProgress({
            message: state.message || '正在整理创作规划…',
            progress: state.progress ?? 0,
          });
        }
        if (state.status === 'completed') {
          setPlanningProgress(null);
          const rawWarnings = state.result?.warnings;
          const warnings = Array.isArray(rawWarnings)
            ? rawWarnings.filter((item): item is string => typeof item === 'string')
            : [];
          if (warnings.length) {
            toast.info('规划已完成，但有部分资产未生成', { description: warnings.join('；') });
          }
          // 等待期间作者可能已经手写首章；自动指令只能针对仍为空的首章。
          const freshChapters = await listChapters(story.id);
          const first = freshChapters.find((chapter) => chapter.chapter_number === 1);
          const latest = first ? await getChapter(first.id) : null;
          if (cancelled) return;
          if (!latest || (latest.novel_content || '').trim()) {
            if (lsGetString(LS_KEYS.pendingChatGen) === raw) {
              lsRemove(LS_KEYS.pendingChatGen);
              toast.info('自动写首章已跳过：首章不存在或已有正文，请按需手动让 AI 继续');
            }
            return;
          }
          sendOnce();
          return;
        }
        if (state.status === 'failed') {
          setPlanningProgress(null);
          if (lsGetString(LS_KEYS.pendingChatGen) === raw) {
            lsRemove(LS_KEYS.pendingChatGen);
            toast.error('作品已创建，但自动规划失败；没有开始写第 1 章', {
              description: state.error || '请在任务中心查看原因，确认大纲后再写。',
            });
          }
          return;
        }
      } catch {
        if (cancelled) return;
        failures += 1;
        if (failures === 3) {
          toast.error('暂时无法确认规划或首章状态；已保留待写任务，恢复连接后会继续检查');
        }
      }
      timer = setTimeout(() => { void poll(); }, 3000);
    };
    void poll();
    return () => {
      cancelled = true;
      setPlanningProgress(null);
      if (timer) clearTimeout(timer);
    };
  }, [story.id, setAutoSendChat]);

  // ── 填表建书入口：只展示后台规划进度（该入口不自动开写） ──
  useEffect(() => {
    const raw = lsGetString(LS_KEYS.pendingPlanning);
    if (!raw) return;
    let parsed: { storyId: number; planningTaskId: string };
    try {
      parsed = JSON.parse(raw);
    } catch {
      lsRemove(LS_KEYS.pendingPlanning);
      return;
    }
    if (parsed.storyId !== story.id) return;
    // 向导入口的 pendingChatGen 已在上面轮询同一个任务，避免重复
    if (lsGetString(LS_KEYS.pendingChatGen)) return;

    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    const clearPending = () => {
      if (lsGetString(LS_KEYS.pendingPlanning) === raw) lsRemove(LS_KEYS.pendingPlanning);
    };
    const poll = async () => {
      try {
        const state = await getTaskStatus(parsed.planningTaskId);
        if (cancelled) return;
        failures = 0;
        if (state.status === 'pending' || state.status === 'processing') {
          setPlanningProgress({
            message: state.message || '正在整理创作规划…',
            progress: state.progress ?? 0,
          });
        }
        if (state.status === 'completed') {
          setPlanningProgress(null);
          const rawWarnings = state.result?.warnings;
          const warnings = Array.isArray(rawWarnings)
            ? rawWarnings.filter((item): item is string => typeof item === 'string')
            : [];
          if (warnings.length) {
            toast.info('规划已完成，但有部分资产未生成', { description: warnings.join('；') });
          }
          clearPending();
          return;
        }
        if (state.status === 'failed') {
          setPlanningProgress(null);
          clearPending();
          toast.error('后台规划失败', { description: state.error || '可在任务中心查看原因' });
          return;
        }
      } catch {
        if (cancelled) return;
        failures += 1;
        if (failures >= 3) {
          clearPending();
          return;
        }
      }
      timer = setTimeout(() => { void poll(); }, 3000);
    };
    void poll();
    return () => {
      cancelled = true;
      setPlanningProgress(null);
      if (timer) clearTimeout(timer);
    };
  }, [story.id]);

  const aiWriter = useAIWriter(getEditor);
  const editorScrollRef = useRef<HTMLElement>(null);

  // ── Ask quote（写时询问引用）：WritePage 写入 store，面板订阅 ──
  const setPendingAskQuote = useAssistantStore((s) => s.setPendingAskQuote);
  const [preview, setPreview] = useState<DraftTarget | null>(null);
  useEffect(() => () => {
    clearPlans();
    useAssistantStore.getState().clearPlanRequest();
  }, [story.id]);
  const [highlightQuote, setHighlightQuote] = useState<{ text: string; nonce: number } | null>(null);
  const highlightNonceRef = useRef(0);

  // ── 角色现状快照（编辑器选中角色名 → 查状态） ──
  const [snapshotName, setSnapshotName] = useState<string | null>(null);

  // ── 建书后台规划进度：等待自动开写期间把后端 message/progress 显示出来 ──
  const [planningProgress, setPlanningProgress] = useState<{ message: string; progress: number } | null>(null);
  const setSession = useAssistantStore((s) => s.setSession);
  const [vibeConfirmed, setVibeConfirmed] = useState<boolean>(() => {
    try {
      return localStorage.getItem(`lazilynovel.vibe_confirmed.${story.id}`) === '1';
    } catch {
      return false;
    }
  });
  useEffect(() => {
    const readLocalConfirmed = (): boolean => {
      try {
        return localStorage.getItem(`lazilynovel.vibe_confirmed.${story.id}`) === '1';
      } catch {
        return false;
      }
    };
    const localConfirmed = readLocalConfirmed();
    setVibeConfirmed(localConfirmed);
    setSession({ bookStyleName: undefined });
    let cancelled = false;
    void getStoryStyle(story.id)
      .then((res) => {
        if (cancelled) return;
        const style = res?.constraint;
        // 预设的 tone 是建书时保存的包名；普通描述可能很长，不能直接当作按钮名。
        const bookStyleName = style?.style_pack_id ? style.tone?.trim() || undefined
          : style?.sample_excerpt || style?.style_profile?.recipe ? '样章文风' : undefined;
        setSession({ bookStyleName });
        if (!localConfirmed && style?.vibe_confirmed === true) {
          setVibeConfirmed(true);
          try {
            localStorage.setItem(`lazilynovel.vibe_confirmed.${story.id}`, '1');
          } catch {
            /* ignore storage quota */
          }
        }
      })
      .catch(() => {
        /* ignore fetch error */
      });
    return () => { cancelled = true; };
  }, [story.id, setSession]);
  const handleVibeConfirmed = useCallback(() => {
    setVibeConfirmed(true);
    try {
      localStorage.setItem(`lazilynovel.vibe_confirmed.${story.id}`, '1');
    } catch {
      /* ignore storage quota */
    }
  }, [story.id]);
  const writtenChaptersCount = chapters.filter(
    (c) => String(c.novel_content ?? '').replace(/<[^>]+>/g, '').trim().length >= 100,
  ).length;

  // ── 服务端后台多章连写任务进度（刷新/切页可恢复 + 可随时停止） ──
  const [batchWriteTask, setBatchWriteTask] = useState<{
    taskId: string;
    message: string;
    progress: number;
    writtenCount: number;
    targetCount: number;
    waitingPlanning?: boolean;
    cancelling?: boolean;
  } | null>(null);

  // ── Hooks ──
  const onMissingKey = useCallback(() => setMissingKeyDialog(true), []);

  const { triggerInlineComplete, cleanup: inlineCleanup } = useInlineSuggestion({
    editorRef,
    enabled: inlineCompleteEnabled,
    onMissingKey,
    onDisable: () => setInlineCompleteEnabled(false),
  });

  const aiCard = useAICard({ editorRef, lastPMSelectionRef, aiWriter, storyId: story.id, chapterId: currentId, onMissingKey });

  const { recall: writingRecall, loading: recallLoading, reset: resetRecall } = useWritingRecall({
    editor: editorInstance,
    storyId: story.id,
    // 短篇（<50 章）前文作者都记得，召回只是噪音；长篇才启用边写边召回
    enabled: chapters.length >= 50,
  });

  const onBeforeSwitch = useCallback(() => {
    inlineCleanup();
    aiCard.resetAIState();
    resetRecall();
  }, [inlineCleanup, aiCard.resetAIState, resetRecall]);

  const { debouncedSave, restoreDraft, switchChapter, saveNow, adoptPreview, acceptRestoredVersion } = useChapterSwitch({
    editorRef, currentIdRef, editorContentChapterIdRef, editorScrollRef,
    setCurrentId, setChapters,
    chapters,
    onBeforeSwitch,
    onDraftChange,
    onCurrentChapterChange,
    onSaveStateChange: setSaveState,
    hasAIEditorPreview,
    externalChapterId: initialChapter.id,
  });

  const postWriteNudge = usePostWriteInterviewNudge({
    storyId: story.id,
    chapters,
    currentId,
    activeWordCount: wordCount,
    hasEditor: Boolean(editorInstance),
    setAiAssistantOpen,
  });

  const prevNavChapterIdRef = useRef<number>(currentId);
  useEffect(() => {
    if (prevNavChapterIdRef.current !== currentId) {
      prevNavChapterIdRef.current = currentId;
      postWriteNudge.maybeAutoOpenOnNavigation();
    }
  }, [currentId, postWriteNudge.maybeAutoOpenOnNavigation]);

  const characterPanel = useCharacterPanelState(initialChapter.story_id);
  const characterCRUD = useCharacterCRUD({ characterPanel, setWriteMode, storyId: story.id });

  // ── Load chapters ──
  useEffect(() => {
    if (chaptersProp) return;
    listChapters(story.id).then(setChaptersFallback).catch(() => setChaptersFallback([initialChapter]));
  }, [story.id, initialChapter, chaptersProp]);

  // ── Derived ──
  const currentIndex = chapters.findIndex((c) => c.id === currentId);
  const prevChapter = currentIndex > 0 ? chapters[currentIndex - 1] : null;
  const nextChapter = currentIndex >= 0 && currentIndex < chapters.length - 1 ? chapters[currentIndex + 1] : null;
  const currentChapter = currentIndex >= 0 ? chapters[currentIndex] : initialChapter;
  // ── AI 对话写入当前章节后的编辑器重载 ──
  const [editorReloadKey, setEditorReloadKey] = useState(0);
  // 外部替换信号（目录面板查找替换改到了当前章）：重载编辑器加载服务器最新内容
  const debouncedSaveRef = useRef(debouncedSave);
  useEffect(() => { debouncedSaveRef.current = debouncedSave; }, [debouncedSave]);

  // 写作页内 Cmd+S / Ctrl+S：立即保存，拦截浏览器“保存网页”。
  useEffect(() => {
    const onSaveShortcut = (event: KeyboardEvent) => {
      if (!isSaveShortcut(event)) return;
      event.preventDefault();
      if (!preview) void saveNow();
    };
    window.addEventListener('keydown', onSaveShortcut, true);
    return () => window.removeEventListener('keydown', onSaveShortcut, true);
  }, [saveNow, preview]);
  const firstReloadSignal = useRef(true);
  useEffect(() => {
    if (firstReloadSignal.current) {
      firstReloadSignal.current = false;
      return;
    }
    debouncedSaveRef.current.cancel();
    setEditorReloadKey((k) => k + 1);
  }, [reloadSignal]);
  // 图谱刷新信号：写完章后递增，记忆Tab收到后轮询图谱状态并自动刷新
  const [graphRefreshKey, setGraphRefreshKey] = useState(0);
  const chaptersRef = useRef(chapters);
  useEffect(() => {
    chaptersRef.current = chapters;
  }, [chapters]);

  const handleChaptersChanged = useCallback(async (info?: import('./writePage/AssistantChatPanel').AiWriteInfo) => {
    await onChaptersChanged?.(info);
    // AI 写入的目标正是当前正在编辑的章节：编辑器缓冲区已过期（继续编辑/保存
    // 会把 AI 刚写的内容覆盖掉），丢弃本地缓冲并重挂载编辑器加载服务器最新内容。
    if (info?.chapterNumber == null) return;
    // 写完章 → 通知记忆Tab：图谱抽取是后台异步的，收到信号后轮询直到同步完成再刷新
    setGraphRefreshKey((k) => k + 1);
    const cur = chaptersRef.current.find((c) => c.id === currentIdRef.current);
    if (cur && cur.chapter_number === info.chapterNumber) {
      debouncedSave.cancel();
      setEditorReloadKey((k) => k + 1);
      toast.info(`第 ${info.chapterNumber} 章已被 AI 更新，编辑器已重新加载`);
      return;
    }
    // 新章由 App 在刷新章节列表时同步选中；不要在列表尚未提交渲染时
    // 先把编辑器 currentId 改为新章，否则正文归属与目录/URL 会短暂分叉。
  }, [onChaptersChanged, debouncedSave]);

  // ── 服务端后台连写（batch_write）轮询与刷新恢复 ──
  // 刷新目录会替换父级回调。轮询只随作品切换而重启，否则会反复消费同一批已写章节。
  const batchChapterChangedRef = useRef(handleChaptersChanged);
  useEffect(() => { batchChapterChangedRef.current = handleChaptersChanged; }, [handleChaptersChanged]);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    const seenWritten = new Set<number>();

    const clearPendingForStory = () => {
      const curRaw = lsGetString(LS_KEYS.pendingBatchWrite);
      if (!curRaw) return;
      try {
        const parsed = JSON.parse(curRaw) as { storyId?: number };
        if (parsed.storyId === story.id) lsRemove(LS_KEYS.pendingBatchWrite);
      } catch {
        lsRemove(LS_KEYS.pendingBatchWrite);
      }
    };

    const resolveInitialTask = async (): Promise<{ taskId: string; count: number } | null> => {
      const raw = lsGetString(LS_KEYS.pendingBatchWrite);
      if (raw) {
        try {
          const parsed = JSON.parse(raw) as { storyId?: number; taskId?: string; count?: number };
          if (parsed.storyId === story.id && parsed.taskId) {
            return { taskId: parsed.taskId, count: parsed.count || 1 };
          }
        } catch {
          lsRemove(LS_KEYS.pendingBatchWrite);
        }
      }
      if (typeof listTasks !== 'function') return null;
      try {
        const listed = await listTasks('batch_write', 10);
        const match = (listed?.tasks ?? []).find((t) => {
          const meta = t.metadata as { story_id?: number } | undefined;
          return meta?.story_id === story.id && (t.status === 'pending' || t.status === 'processing');
        });
        if (!match) return null;
        const metaCount = Number((match.metadata as { target_count?: number } | undefined)?.target_count || 1);
        lsSetJSON(LS_KEYS.pendingBatchWrite, {
          storyId: story.id,
          taskId: match.task_id,
          count: metaCount,
        });
        return { taskId: match.task_id, count: metaCount };
      } catch {
        return null;
      }
    };

    const startPolling = async () => {
      const target = await resolveInitialTask();
      if (cancelled || !target || typeof getTaskStatus !== 'function') return;

      const poll = async () => {
        try {
          const state = await getTaskStatus(target.taskId);
          if (cancelled) return;
          failures = 0;
          const detail = (state.progress_detail ?? {}) as {
            written_chapters?: unknown[];
            target_count?: number;
            waiting_planning?: boolean;
          };
          const rawWritten = Array.isArray(detail.written_chapters)
            ? detail.written_chapters
            : Array.isArray((state.result as { written_chapters?: unknown[] } | undefined)?.written_chapters)
              ? ((state.result as { written_chapters?: unknown[] }).written_chapters ?? [])
              : [];
          const writtenNums = rawWritten.filter((n): n is number => typeof n === 'number');
          const targetCount = typeof detail.target_count === 'number' && detail.target_count > 0
            ? detail.target_count
            : target.count;

          let newestChapter: number | null = null;
          for (const n of writtenNums) {
            if (!seenWritten.has(n)) {
              seenWritten.add(n);
              newestChapter = n;
            }
          }
          if (newestChapter != null) {
            const match = chaptersRef.current.find((c) => c.chapter_number === newestChapter);
            void batchChapterChangedRef.current({
              action: 'fill',
              chapterId: match?.id ?? 0,
              chapterNumber: newestChapter,
            });
          }

          if (state.status === 'completed') {
            clearPendingForStory();
            setBatchWriteTask(null);
            toast.success(state.message || `已完成前 ${writtenNums.length || targetCount} 章正文`);
            return;
          }
          if (state.status === 'failed') {
            clearPendingForStory();
            setBatchWriteTask(null);
            const err = state.error || state.message || '';
            if (err.includes('停止') || err.includes('取消')) {
              toast.info(err);
            } else {
              toast.error('后台连写中断', { description: err || '请检查创作设定或模型配置后再试' });
            }
            return;
          }
          setBatchWriteTask({
            taskId: target.taskId,
            message: state.message || '正在后台连写正文…',
            progress: Math.min(99, Math.max(0, state.progress ?? 0)),
            writtenCount: writtenNums.length,
            targetCount,
            waitingPlanning: Boolean(detail.waiting_planning),
          });
        } catch {
          if (cancelled) return;
          failures += 1;
          if (failures >= 4) {
            setBatchWriteTask(null);
            return;
          }
        }
        timer = setTimeout(() => { void poll(); }, 2500);
      };
      void poll();
    };

    void startPolling();
    return () => {
      cancelled = true;
      setBatchWriteTask(null);
      if (timer) clearTimeout(timer);
    };
  }, [story.id]);

  // ── 写引擎流式：正文实时流入编辑器（write_chapter 的 SSE 增量） ──
  // 节流 150ms 整段写入，避免每个 chunk 都重渲染编辑器；
  // 流入期间抑制自动保存，最终内容由工具落库 + 完成后重载接管。
  //
  // ⚠️ 2026-09-22 数据损坏事故（第 3 章整章变成第 4 章的内容）：目标章**还没进
  // 前端章节列表**时（AI 刚建出来的那一章），原先「查不到 id 就不切章」，
  // 但增量照样倒进当前编辑器 → 内容归属与「当前章节」脱钩 → 随后一次自动保存
  // 把它写进当前章。现在用 liveWrite.ts 的判据把关：目标章未知/不是编辑器当前章
  // 就不倒；倒过不属于当前章的内容则写完强制丢弃重载。
  const handleWriteStart = useCallback((chapterNumber: number | null) => {
    if (chapterNumber == null) return;
    const targetId = resolveChapterId(chaptersRef.current, chapterNumber);
    // 切到目标章节，让作者在编辑器里看着正文流出来（查不到就等增量里再解析）
    // 先保存并切走作者原章，再进入“预览不保存”状态。
    if (targetId != null && targetId !== currentIdRef.current) {
      switchChapter(targetId);
    }
    // 同章写作会用流预览替换编辑器内容；先把作者刚敲下、尚在防抖队列里的
    // 正文发出（persist 会先留本地草稿）。与 AI 落库相撞时由双方版本 CAS 拒绝旧版。
    if (targetId != null && targetId === currentIdRef.current && debouncedSave.isPending()) {
      void debouncedSave.flush();
    }
    liveWriteRef.current = {
      active: true, chapterNumber, chapterId: targetId, buffer: '', timer: 0, poured: false,
    };
    if (targetId != null && targetId === currentIdRef.current) lockAIEditor();
  }, [switchChapter, lockAIEditor, debouncedSave]);

  const handleWriteDelta = useCallback((text: string) => {
    const s = liveWriteRef.current;
    if (!s.active) return;
    // 目标章可能刚被 AI 建出来、列表还没刷新：每次都试着再解析一次
    if (s.chapterId == null) {
      s.chapterId = resolveChapterId(chaptersRef.current, s.chapterNumber);
      if (s.chapterId != null && s.chapterId !== currentIdRef.current && !s.poured) {
        // 还没倒过任何内容 → 此刻切章是安全的（编辑器内容仍属于原章）
        switchChapter(s.chapterId);
      }
    }
    if (!canPourDelta(s.chapterId, currentIdRef.current)) return;
    lockAIEditor();
    s.buffer += text;
    s.poured = true;
    if (s.timer) return;
    s.timer = window.setTimeout(() => {
      s.timer = 0;
      const ed = editorRef.current;
      if (s.active && canPourDelta(s.chapterId, currentIdRef.current) && ed && !ed.isDestroyed) {
        ed.commands.setContent(textToHtml(s.buffer), false);
        editorContentChapterIdRef.current = s.chapterId!;
      }
    }, 150);
  }, [switchChapter, lockAIEditor]);

  const handleWriteEnd = useCallback((reload = false) => {
    const s = liveWriteRef.current;
    const { chapterNumber, chapterId, poured } = s;
    s.active = false;
    if (s.timer) {
      clearTimeout(s.timer);
      s.timer = 0;
    }
    s.buffer = '';
    if (!poured) releaseAIEditorLock();
    // 倒进去的内容不属于编辑器当前章（或目标章未知）→ 编辑器里有别章的正文，
    // 必须丢弃重载，否则下一次自动保存就把它存进当前章。
    if (shouldReloadAfterWrite({ failed: reload, poured, streamChapterId: chapterId, editorChapterId: currentIdRef.current })) {
      debouncedSave.cancel();
      setEditorReloadKey((k) => k + 1);
      return;
    }
    // 没倒进去（目标章当时不在列表）：现在列表刷新了，切过去让作者看到成品
    if (!poured) {
      const targetId = resolveChapterId(chaptersRef.current, chapterNumber);
      if (targetId != null && targetId !== currentIdRef.current) switchChapter(targetId);
    }
  }, [debouncedSave, switchChapter, releaseAIEditorLock]);

  // ── Editor callbacks ──
  const handleEditorUpdate = useCallback(({ editor }: { editor: EditorInstance }) => {
    // 重挂载窗口内旧编辑器可能迟发 update，其内容已由 performSwitch 显式保存；
    // 只处理当前活编辑器，避免旧内容被存进新章节。
    if (editor !== editorRef.current) return;
    editorRef.current = editor;
    const html = editor.getHTML();
    const plainText = editor.getText();
    setWordCount(plainText.replace(/\s+/g, '').length);
    // 写引擎实时流入中：不触发自动保存（半截内容不能入库，落库由工具完成后的
    // 重载接管），也不触发内联补全。
    if (hasAIEditorPreview()) return;
    setSaveState('saving');
    debouncedSave(editorContentChapterIdRef.current, html);
    if (aiCard.aiBusy) return;  // L7：AI 续写插入 chunk 时不触发内联补全，避免并发请求
    triggerInlineComplete(editor);
  }, [debouncedSave, triggerInlineComplete, aiCard.aiBusy, hasAIEditorPreview]);

  const handleEditorReady = useCallback((editor: EditorInstance | null) => {
    const prev = editorRef.current;
    if (prev && prev !== editor) { prev.off('selectionUpdate', syncSelectionRef.current); }
    editorRef.current = editor;
    setEditorInstance(editor);
    if (!editor) return;
    if (prev !== editor) {
      editorContentChapterIdRef.current = currentIdRef.current;
      if (!liveWriteRef.current.active) liveWriteRef.current.poured = false;
    }
    if (hasAIEditorPreview()) lockAIEditor();
    else releaseAIEditorLock();
    const initialPlainText = editor.getText();
    setWordCount(initialPlainText.replace(/\s+/g, '').length);
    const syncSelection = () => {
      const { from, to, empty } = editor.state.selection;
      aiCard.setHasSelection(!empty);
      if (!empty) lastPMSelectionRef.current = { from, to };
    };
    syncSelectionRef.current = syncSelection;
    syncSelection();
    editor.on('selectionUpdate', syncSelection);
  }, [aiCard.setHasSelection, hasAIEditorPreview, lockAIEditor, releaseAIEditorLock]);

  // 切章 setContent（emitUpdate=false 不触发 onUpdate）：只重算字数，不触发保存
  const handleContentSwitched = useCallback((chapterId: number) => {
    editorContentChapterIdRef.current = chapterId;
    if (!liveWriteRef.current.active) liveWriteRef.current.poured = false;
    if (hasAIEditorPreview()) lockAIEditor();
    else releaseAIEditorLock();
    const t = editorRef.current?.getText() ?? '';
    setWordCount(t.replace(/\s+/g, '').length);
  }, [hasAIEditorPreview, lockAIEditor, releaseAIEditorLock]);

  // ── 未保存草稿恢复 ──
  // 直接写回当前编辑器（setContent emitUpdate=false，不触发误保存），再走一次正常保存；
  // 草稿本身不在这里删——由 useChapterSwitch 在该次保存被服务端确认后清除，
  // 否则恢复动作自己失败、页面又关掉，内容就没了。
  const handleRestoreDraft = useCallback((html: string, chapterId: number, baseVersion?: number) => {
    const editor = editorRef.current;
    if (editor) {
      try {
        editor.commands.setContent(html, false);
      } catch {
        /* setContent 失败不阻塞：下面的保存仍会把内容落库，重开编辑器即可看到 */
      }
    }
    onDraftChange?.(chapterId, html);
    setChapters((prev) => prev.map((c) => (c.id === chapterId ? { ...c, novel_content: html } : c)));
    restoreDraft(chapterId, html, baseVersion);
    handleContentSwitched(chapterId);
    toast.success('已恢复未保存的草稿');
  }, [onDraftChange, setChapters, handleContentSwitched, restoreDraft]);

  const draftRecovery = useDraftRecovery({
    chapter: currentChapter,
    saveState,
    onRestore: handleRestoreDraft,
  });

  // ── Chapter actions ──
  const handleSwitchChapter = useCallback(async (chapterId: number) => {
    await switchChapter(chapterId);
    postWriteNudge.maybeAutoOpenOnNavigation();
  }, [switchChapter, postWriteNudge.maybeAutoOpenOnNavigation]);

  const handleCreateChapter = async () => {
    if (onCreateNextChapter) {
      const chapter = await onCreateNextChapter();
      if (chapter) {
        await switchChapter(chapter.id);
        postWriteNudge.maybeAutoOpenOnNavigation();
      }
      return;
    }
    try {
      const chapter = await createNextChapter(story.id);
      setChapters((prev) => [...prev, chapter]);
      await switchChapter(chapter.id);
      postWriteNudge.maybeAutoOpenOnNavigation();
    } catch (error: unknown) {
      toast.error('新建章节失败', { description: error instanceof Error ? error.message : '未知错误' });
    }
  };

  const handleTitleCommit = useCallback(async (nextTitle: string) => {
    const cid = currentIdRef.current;
    onTitleChange?.(cid, nextTitle);
    try { await updateChapterMeta(cid, { title: nextTitle }); }
    catch (err: unknown) { toast.error('保存标题失败', { description: err instanceof Error ? err.message : '未知错误' }); }
  }, [onTitleChange]);

  const handleTitleInput = useCallback((nextTitle: string) => {
    const cid = currentIdRef.current;
    onTitleChange?.(cid, nextTitle);
  }, [onTitleChange]);

  const handleChapterNumberCommit = useCallback((nextNumber: number) => {
    const cid = currentIdRef.current;
    const currentChapter = chapters.find((c) => c.id === cid);
    if (!currentChapter || nextNumber === currentChapter.chapter_number) return;
    const sorted = [...chapters].sort((a, b) => a.chapter_number - b.chapter_number);
    const target = sorted.find((c) => c.id === cid);
    if (!target) return;
    const without = sorted.filter((c) => c.id !== cid);
    const insertIdx = Math.max(0, Math.min(nextNumber - 1, without.length));
    without.splice(insertIdx, 0, target);
    const rebased = without.map((c, i) => ({ ...c, chapter_number: i + 1 }));
    onReorderChapters?.(rebased);
  }, [chapters, onReorderChapters]);

  // ── RightPanel props ──
  // getChapterContent 用 useCallback 稳定引用：避免下游（如自动一致性检查 effect）
  // 把它放进依赖数组后，每次按键重渲染都重跑 effect、清掉延时，导致检查永不触发。
  // 只读 editorRef.current（ref），空依赖安全。
  const getChapterContent = useCallback(() => {
    const ed = editorRef.current;
    return ed ? ed.getText() : '';
  }, []);
  // 风格模板：作品当前应用（由风格模板弹窗更改，写引擎注入用）
  const [styleTemplateId, setStyleTemplateId] = useState<number | null>(
    story.style_template_id ?? null,
  );
  useEffect(() => {
    setStyleTemplateId(story.style_template_id ?? null);
  }, [story.id, story.style_template_id]);
  // 右面板信号统一走 assistantStore（session 下行 / actions 上行），
  // 不再向 RightAssistant 拼装 20+ props
  const bindActions = useAssistantStore((s) => s.bindActions);
  const hasText = wordCount > 0;
  const bumpBlueprintRevision = useAssistantStore((s) => s.bumpBlueprintRevision);
  useEffect(() => {
    setSession({ storyId: story.id, getChapterContent, isScript: unit !== '章', hasText });
  }, [story.id, getChapterContent, setSession, unit, hasText]);
  useEffect(() => {
    setSession({
      currentChapterId: currentChapter?.id ?? null,
      currentChapterNumber: currentChapter?.chapter_number ?? null,
    });
  }, [currentChapter?.id, currentChapter?.chapter_number, setSession]);
  useEffect(() => {
    setSession({ recall: writingRecall, recallLoading });
  }, [writingRecall, recallLoading, setSession]);
  useEffect(() => {
    setSession({ graphRefreshKey });
  }, [graphRefreshKey, setSession]);
  useEffect(() => {
    setSession({ currentStyleTemplateId: styleTemplateId });
  }, [styleTemplateId, setSession]);
  useEffect(() => {
    setSession({ postWriteNudge: postWriteNudge.nudge });
  }, [postWriteNudge.nudge, setSession]);
  const blocked = !!(aiCard.aiBusy || batchWriteTask || draftRecovery.draft || saveState === 'saving'
    || saveState === 'error' || saveState === 'conflict');
  const handlePreviewDraft = useCallback((storyId: number, chapterNumber: number) => {
    const id = currentIdRef.current;
    const ed = editorRef.current;
    const version = getVersion(id);
    if (storyId !== story.id || resolveChapterId(chaptersRef.current, chapterNumber) !== id
      || !ed || ed.isDestroyed || editorContentChapterIdRef.current !== id || version == null
      || blocked || hasAIEditorPreview() || debouncedSave.isPending()) {
      toast.info('请先确认本章已加载、已保存，且没有正在执行的写作任务');
      return false;
    }
    try {
      draftPlan(storyId, chapterNumber);
    } catch (err) {
      toast.info((err as Error).message);
      return false;
    }
    setPreview({ storyId, chapterNumber, id, version, original: ed.getText(), html: ed.getHTML() });
    return true;
  }, [story.id, blocked, hasAIEditorPreview, debouncedSave]);
  useEffect(() => { setPreview(null); }, [story.id, currentId, currentChapter.chapter_number]);

  const handleLocateQuote = useCallback((quote: string) => {
    highlightNonceRef.current += 1;
    setHighlightQuote({ text: quote, nonce: highlightNonceRef.current });
  }, []);

  const handleInsertReplyRef = useRef<((text: string) => void) | null>(null);
  handleInsertReplyRef.current = (text: string) => {
    const ed = editorRef.current;
    if (!ed || ed.isDestroyed || !text.trim()) return;
    const paras = text.trim().split(/\n+/).map((p) => p.trim()
      .replace(/^#{1,6}\s+/, '').replace(/^>\s*/, '').replace(/^[-*•]\s+/, '').replace(/^\d+[.、)]\s+/, '')
      .replace(/\*\*/g, '').replace(/`/g, ''))
      .filter((p) => p && !/^(原理|分析|说明|核心|小[结结]|综上)/.test(p) || p.length > 25)
      .map((p) => p.replace(/([。！？!?])\1+/g, '$1'));
    ed.chain().focus().insertContentAt(ed.state.doc.content.size, paras.map((p) => `<p>${p.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')}</p>`).join('')).run();
    void saveNow();
    toast.success('已插入到当前正文末尾并保存');
  };

  const handleApplyParagraphDiff = useCallback((before: string, after: string): boolean => {
    const ed = editorRef.current;
    if (!ed || ed.isDestroyed) return false;
    const needle = before.trim();
    if (!needle) return false;
    const blocks: { pos: number; size: number; text: string }[] = [];
    ed.state.doc.descendants((node, pos) => {
      if (!node.isTextblock) return true;
      blocks.push({ pos, size: node.content.size, text: node.textContent });
      return false;
    });
    const beforeParts = needle.split(/\n\s*\n/).map((s) => s.trim()).filter(Boolean);
    let found: { from: number; to: number } | null = null;
    if (beforeParts.length <= 1) {
      for (const blk of blocks) {
        if (blk.text.trim() === needle) {
          found = { from: blk.pos + 1, to: blk.pos + 1 + blk.size };
          break;
        }
        const idx = blk.text.indexOf(needle);
        if (idx !== -1) {
          found = { from: blk.pos + 1 + idx, to: blk.pos + 1 + idx + needle.length };
          break;
        }
      }
    } else {
      for (let i = 0; i <= blocks.length - beforeParts.length; i += 1) {
        const matched = beforeParts.every((part, offset) => blocks[i + offset].text.trim() === part);
        if (matched) {
          const first = blocks[i];
          const last = blocks[i + beforeParts.length - 1];
          found = { from: first.pos + 1, to: last.pos + 1 + last.size };
          break;
        }
      }
    }
    if (!found) return false;
    const { from, to } = found;
    const afterParts = after.split(/\n\s*\n/).map((s) => s.trim()).filter(Boolean);
    const paraType = ed.state.schema.nodes.paragraph;
    if (afterParts.length > 1 && paraType) {
      const nodes = afterParts.map((part) => paraType.create(null, ed.state.schema.text(part)));
      ed.view.dispatch(ed.state.tr.replaceWith(from - 1, to + 1, nodes));
    } else {
      ed.view.dispatch(ed.state.tr.insertText(after.trim(), from, to));
    }
    const html = ed.getHTML();
    setWordCount(ed.getText().replace(/\s+/g, '').length);
    setSaveState('saving');
    debouncedSave(editorContentChapterIdRef.current, html);
    return true;
  }, [debouncedSave]);

  useEffect(() => {
    bindActions({
      onGoToSettings: onGoToSettingsPage,
      onOpenWorld,
      onRecallCharacter: (name: string) => setSnapshotName(name),
      onChaptersChanged: handleChaptersChanged,
      onAskQuoteConsumed: () => setPendingAskQuote(null),
      onWriteStart: handleWriteStart,
      onWriteDelta: handleWriteDelta,
      onWriteEnd: handleWriteEnd,
      onPreviewDraft: handlePreviewDraft,
      onViewMemoryChapter: (number) => {
        const id = resolveChapterId(chaptersRef.current, number);
        if (id == null) {
          toast.info('未找到伏笔所在章节，请核对章节目录');
          return;
        }
        switchChapter(id);
      },
      onLocateQuote: handleLocateQuote,
      onApplyParagraphDiff: handleApplyParagraphDiff,
      onInsertReply: (text) => { handleInsertReplyRef.current?.(text); },
      onOpenCharacters: characterCRUD.handleOpenCharacterList,
      onMemoryCorrected: () => setGraphRefreshKey((k) => k + 1),
      onStyleTemplateChanged: (id: number | null) => setStyleTemplateId(id),
      onOpenPostInterview: postWriteNudge.openModal,
      onSnoozePostNudge: (nextThreshold: number) => { void postWriteNudge.snoozeToFive(nextThreshold); },
      onDismissPostNudge: () => { void postWriteNudge.dismissNudge(); },
    });
  }, [
    bindActions,
    onGoToSettingsPage,
    onOpenWorld,
    handleChaptersChanged,
    handleWriteStart,
    handleWriteDelta,
    handleWriteEnd,
    handlePreviewDraft,
    switchChapter,
    handleLocateQuote,
    handleApplyParagraphDiff,
    characterCRUD.handleOpenCharacterList,
    setPendingAskQuote,
    postWriteNudge.openModal,
    postWriteNudge.snoozeToFive,
    postWriteNudge.dismissNudge,
  ]);

  const batchStatus = batchWriteTask
    ? {
        label: batchWriteTask.waitingPlanning
          ? (batchWriteTask.targetCount === 1 ? '待开写 · 第 1 章' : `待开写 · 前 ${batchWriteTask.targetCount} 章`)
          : `连写 ${Math.min(batchWriteTask.targetCount, batchWriteTask.writtenCount + 1)}/${batchWriteTask.targetCount}`,
        cancelling: batchWriteTask.cancelling,
        onStop: () => {
          const id = batchWriteTask.taskId;
          setBatchWriteTask((prev) => (prev ? { ...prev, cancelling: true, message: '正在停止后台连写…' } : null));
          if (typeof cancelTask === 'function') {
            void cancelTask(id).catch(() => { /* ignored */ });
          }
        },
      }
    : planningProgress
      ? { label: '准备档案中' }
      : null;

  const inlineWaitText = batchWriteTask
    ? (batchWriteTask.waitingPlanning
        ? batchWriteTask.message
        : `正在准备第 ${currentChapter.chapter_number} ${unit}开场，马上落笔…`)
    : planningProgress
      ? '角色档案后台收尾中，完成后即可开始写作…'
      : null;

  return (
    <div className="h-full text-stone-800 pr-3 pb-3 pl-3 pt-3">
      {preview && preview.id === currentId && preview.storyId === story.id && preview.chapterNumber === currentChapter.chapter_number && (
        <PlanDraft target={preview} onClose={() => setPreview(null)} onAdopt={async text => {
          if (blocked || !text.trim()) throw new Error('暂时不能采纳，请确认本章保存及写作状态');
          const words = await adoptPreview(preview.id, preview.html, preview.version, textToHtml(text));
          setWordCount(words);
          setGraphRefreshKey(k => k + 1);
          bumpBlueprintRevision();
          toast.success('已采纳并保存本章正文');
        }} />
      )}
      <FactExtractionBanner storyId={story.id} />
      <DraftRecoveryBanner
        draft={draftRecovery.draft}
        onRestore={draftRecovery.restore}
        onDiscard={draftRecovery.discard}
      />
      <PanelGroup direction="horizontal" autoSaveId="lazilynovel.write.layout.v2" className="h-full">
        {!focusMode && chapterNav ? (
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
              characters={characterCRUD.characters}
              onAddCharacter={characterCRUD.handleAddCharacter}
              onGenerateCharacter={characterCRUD.handleGenerateCharacter}
              onEditCharacter={characterCRUD.handleEditCharacter}
              onDeleteCharacter={characterCRUD.handleDeleteCharacter}
              onBack={characterCRUD.handleBackToChapter}
              onReload={() => { void characterPanel.reloadCharacters(); }}
              loading={characterPanel.loading}
              saving={characterPanel.saving}
              generatingRole={characterCRUD.generatingRole}
            />
          ) : writeMode === 'characterEdit' && characterCRUD.editingCharacter ? (
            <CharacterEditPanel
              character={characterCRUD.editingCharacter}
              onBack={characterCRUD.handleBackToCharacterList}
              onSave={characterCRUD.handleSaveCharacter}
              saving={characterPanel.saving}
            />
          ) : (
            <>
              <WritePageEditor
                storyId={story.id}
                currentChapter={currentChapter}
                chaptersCount={chapters.length}
                unit={unit}
                aiBusy={aiCard.aiBusy}
              aiCard={aiCard.aiCard}
              hasSelection={aiCard.hasSelection}
              inlineCompleteEnabled={inlineCompleteEnabled}
              wordCount={wordCount}
              saveState={saveState}
              onAI={aiCard.handleAI}
              showChapterPlan={unit === '章'}
              onStartChapter={(chNum) => {
                setAiAssistantOpen(true);
                setAutoSendChat(`请写第${chNum}${unit}正文`);
              }}
              onBatchWriteFirstThree={() => {
                setAiAssistantOpen(true);
                setAutoSendChat(`请写到第3${unit}`);
              }}
              startBusy={Boolean(batchWriteTask)}
              inlineWaitText={inlineWaitText}
              batchStatus={batchStatus}
              vibeVisible={
                unit === '章' && !vibeConfirmed
                && !aiCard.aiBusy
                && writtenChaptersCount <= 3
                && currentChapter.chapter_number === 1
                && wordCount >= 300
              }
              onVibeConfirmed={handleVibeConfirmed}
              onApplyVibeToChapter={(ruleText) => {
                setAiAssistantOpen(true);
                setAutoSendChat(`请按刚记录的微调方向，在不改剧情走线的前提下顺手润色第1章正文：${ruleText}`);
              }}
              onOpenReplace={() => setFindReplaceOpen(true)}
              onAbortAI={aiCard.handleAbortAI}
              onToggleInlineComplete={() => {
                if (!inlineCompleteEnabled && !aiCard.ensureTextApiKey()) return;
                setInlineCompleteEnabled((v) => !v);
              }}
              onEditorReady={handleEditorReady}
              onEditorUpdate={handleEditorUpdate}
              onContentSwitched={handleContentSwitched}
              beforeRestore={async () => {
                if (aiCard.aiBusy || blocked || currentIdRef.current !== currentChapter.id) {
                  toast.info('请先完成本章编辑或处理未保存内容');
                  return false;
                }
                return saveState === 'saved' && !debouncedSave.isPending() || await saveNow();
              }}
              onHistoryRestored={(id, html) => {
                const words = acceptRestoredVersion(id, html);
                if (words !== undefined) {
                  setWordCount(words);
                  setEditorReloadKey(k => k + 1);
                  setGraphRefreshKey(k => k + 1);
                }
              }}
              onAiCardReplace={aiCard.handleAiCardReplace}
              onAiCardInsertAfter={aiCard.handleAiCardInsertAfter}
              onAiCardClose={aiCard.closeAiCard}
              onTitleCommit={handleTitleCommit}
              onTitleInput={handleTitleInput}
              onChapterNumberCommit={handleChapterNumberCommit}
              prevChapter={prevChapter}
              nextChapter={nextChapter}
              onSwitchChapter={handleSwitchChapter}
              onCreateChapter={handleCreateChapter}
              onAskText={(selection) => {
                if (!aiAssistantOpen) setAiAssistantOpen(true);
                setPendingAskQuote({ text: selection.text, from: selection.from, to: selection.to, capturedAt: Date.now() });
              }}
              onCheckCharacter={(name) => setSnapshotName(name)}
              editorInstance={editorInstance}
              editorScrollRef={editorScrollRef}
              reloadKey={editorReloadKey}
              highlightQuote={highlightQuote}
              onHighlightConsumed={() => setHighlightQuote(null)}
            />
            </>
          )}
        </Panel>

        {focusMode ? null : aiAssistantOpen ? (
          <>
            <ResizeBar />
            <Panel defaultSize={24} minSize={18} maxSize={36} className="min-w-0">
              <RightAssistant collapsed={false} onToggle={() => setAiAssistantOpen(false)} />
            </Panel>
          </>
        ) : (
          <RightAssistant collapsed onToggle={() => setAiAssistantOpen(true)} />
        )}
      </PanelGroup>

      {/* Mobile AI overlay */}
      <div className="lg:hidden">
        {!mobileAIOpen && (
          <button
            onClick={() => setMobileAIOpen(true)}
            className="fixed bottom-6 right-6 z-40 flex h-12 w-12 items-center justify-center rounded-full bg-emerald-600 text-white shadow-lg hover:bg-emerald-700 transition"
            title="懒懒"
          >
            <MessageCircle size={22} />
          </button>
        )}
        {mobileAIOpen && (
          <div className="fixed inset-0 z-50 bg-[var(--c-bg)]">
            <RightAssistant collapsed={false} mobile onToggle={() => setMobileAIOpen(false)} />
          </div>
        )}
      </div>

      <ConfirmDialog
        open={Boolean(characterCRUD.pendingDeleteCharacter)}
        title="删除角色"
        message={characterCRUD.pendingDeleteCharacter ? `确认删除角色「${characterCRUD.pendingDeleteCharacter.name}」吗？删除后当前页面不会保留这个角色。` : ''}
        confirmText="删除"
        danger
        onConfirm={characterCRUD.confirmDeleteCharacter}
        onCancel={() => characterCRUD.setPendingDeleteCharacter(null)}
      />
      <ConfirmDialog
        open={missingKeyDialog}
        title="尚未配置模型"
        message={
          <span>
            续写、分析和作品记忆功能需要先在「模型设置」里添加并激活一个模型端点。
            <br />
            支持任何 OpenAI 兼容服务（DeepSeek / 通义千问 / 火山豆包 / 自建网关 / Ollama 等）。
            <br />
            点击「去设置」打开模型设置。
          </span>
        }
        confirmText="去设置"
        cancelText="稍后"
        onConfirm={() => { setMissingKeyDialog(false); onOpenApiKeySettings?.(); }}
        onCancel={() => setMissingKeyDialog(false)}
      />

      {/* 角色现状快照弹层（编辑器选中角色名触发） */}
      {snapshotName && (
        <CharacterSnapshotPopover
          storyId={story.id}
          name={snapshotName}
          onClose={() => setSnapshotName(null)}
        />
      )}

      {/* 章节内查找替换弹窗（顶部「替换」按钮打开） */}
      <FindReplaceDialog
        editor={editorInstance}
        open={findReplaceOpen}
        onClose={() => setFindReplaceOpen(false)}
      />

      {/* 写满 3~5 章后的「读后访谈 -> 定/改大纲」弹窗 */}
      <PostWriteInterviewModal
        open={postWriteNudge.modalOpen}
        storyId={story.id}
        storyTitle={story.title}
        onClose={postWriteNudge.closeModal}
        onSnoozeThreshold={(n) => { void postWriteNudge.snoozeToFive(n); }}
        onCommitted={(nodes) => {
          postWriteNudge.handleCommitted(nodes);
          bumpBlueprintRevision();
          setGraphRefreshKey((k) => k + 1);
        }}
      />
    </div>
  );
}
