/**
 * 故事导航 hook。封装故事/章节的加载、进入、退出逻辑。
 *
 * 职责：
 * - session 恢复（localStorage + URL hash）
 * - enterStory / openMangaWorkshop / goHome
 * - 章节导航（currentIdx + hash 同步）
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { listStories, listChapters, listVolumes, type Story, type Chapter, type Volume } from '../api';

const LS_STORY_ID = 'lazilynovel.currentStoryId';
const LS_CHAPTER_ID = 'lazilynovel.currentChapterId';
const LS_CHAPTER_IDX = 'lazilynovel.currentChapterIdx';

function chapterHash(chapterNumber: number) {
  return `chapter-${chapterNumber}`;
}

function parseChapterNumberHash(): number | null {
  const raw = window.location.hash.replace(/^#/, '');
  const match = raw.match(/^chapter-(\d+)$/);
  return match ? Number(match[1]) : null;
}

export function replaceHash(hash: string) {
  const next = `${window.location.pathname}${window.location.search}${hash ? `#${hash}` : ''}`;
  const current = `${window.location.pathname}${window.location.search}${window.location.hash}`;
  if (next !== current) window.history.replaceState(null, '', next);
}

export type View =
  | 'home'
  | 'novel-write'
  | 'lab'
  | 'general-write'
  | 'ai-tools'
  | 'write'
  | 'editor'
  | 'analysis'
  | 'analysis-detail';

export interface StoryNavigation {
  view: View;
  setView: (v: View) => void;
  story: Story | null;
  chapters: Chapter[];
  volumes: Volume[];
  currentIdx: number;
  setChapters: (chs: Chapter[] | ((prev: Chapter[]) => Chapter[])) => void;
  setVolumes: (vols: Volume[] | ((prev: Volume[]) => Volume[])) => void;
  currentChapter: Chapter | null;
  setCurrentIdx: (idx: number | ((prev: number) => number)) => void;
  selectChapterById: (id: number) => void;
  selectChapterNumber: (chapterNumber: number) => void;
  loading: boolean;
  finishLoading: () => void;
  enterStory: (s: Story, chapterNumber?: number) => Promise<void>;
  openMangaWorkshop: (s?: Story) => Promise<void>;
  goHome: () => void;
  /**
   * 漫画模式开关：openMangaWorkshop 进入时为 true，enterStory 进入时为 false。
   * App.tsx 据此决定 WritePage 的 rightPanelOverride 是否传入 MangaPanel。
   * 漫画工坊和写作页底层完全是同一个 view='write'，仅右侧栏不同。
   */
  mangaMode: boolean;
  setMangaMode: (v: boolean) => void;
  /** analysis 详情页当前小说 id（view='analysis-detail' 时有效） */
  analysisStoryId: number | null;
  enterAnalysisDetail: (storyId: number) => void;
  backToAnalysisList: () => void;
}

export function useStoryNavigation(): StoryNavigation {
  const [view, setView] = useState<View>('home');
  const [story, setStory] = useState<Story | null>(null);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [volumes, setVolumes] = useState<Volume[]>([]);
  const [currentIdx, _setCurrentIdx] = useState(0);
  const [loading, setLoading] = useState(true);
  const [mangaMode, setMangaMode] = useState(false);
  const [analysisStoryId, setAnalysisStoryId] = useState<number | null>(null);

  // 用 ref 存储最新 chapters，避免 setCurrentIdx 闭包陈旧导致竞态
  const chaptersRef = useRef(chapters);
  chaptersRef.current = chapters;

  const persistSelectedChapter = useCallback((chapter: Chapter | null | undefined) => {
    if (!chapter) return;
    replaceHash(chapterHash(chapter.chapter_number));
    localStorage.setItem(LS_CHAPTER_ID, String(chapter.id));
    localStorage.removeItem(LS_CHAPTER_IDX);
  }, []);

  const setCurrentIdx = useCallback((idx: number | ((prev: number) => number)) => {
    _setCurrentIdx((prev) => {
      const chs = chaptersRef.current;
      if (chs.length === 0) return 0;
      const rawNext = typeof idx === 'function' ? (idx as (prev: number) => number)(prev) : idx;
      const next = Math.max(0, Math.min(rawNext, chs.length - 1));
      persistSelectedChapter(chs[next]);
      return next;
    });
  }, [persistSelectedChapter]);

  // 延迟选中：记录待选 chapter id，chapters 更新后在 effect 中选中
  // （H15：新建章节后立即 setCurrentIdx 会因 chaptersRef 未更新被 clamp 到旧最后一章）
  const pendingSelectId = useRef<number | null>(null);
  useEffect(() => {
    const id = pendingSelectId.current;
    if (id == null) return;
    const idx = chapters.findIndex((c) => c.id === id);
    if (idx >= 0) {
      pendingSelectId.current = null;
      setCurrentIdx(idx);
    }
  }, [chapters, setCurrentIdx]);

  const selectChapterById = useCallback((id: number) => {
    pendingSelectId.current = id;
  }, []);

  const selectChapterNumber = useCallback((chapterNumber: number) => {
    const idx = chapters.findIndex((c) => c.chapter_number === chapterNumber);
    if (idx >= 0) setCurrentIdx(idx);
  }, [chapters, setCurrentIdx]);

  const currentChapter = chapters[currentIdx] ?? null;

  // ── session 恢复 ──
  // 在 App 中通过 useEffect 调用 restoreSession，此处不自动调用
  // 提供 enterStory / openMangaWorkshop / goHome 即可

  const enterStory = useCallback(async (s: Story, chapterNumber?: number) => {
    setLoading(true);
    try {
      setStory(s);
      localStorage.setItem(LS_STORY_ID, String(s.id));
      const [chs, vols] = await Promise.all([listChapters(s.id), listVolumes(s.id)]);
      setChapters(chs);
      setVolumes(vols);
      const requestedIdx = chapterNumber == null
        ? -1
        : chs.findIndex((chapter) => chapter.chapter_number === chapterNumber);
      const targetIdx = requestedIdx >= 0 ? requestedIdx : Math.max(0, chs.length - 1);
      _setCurrentIdx(targetIdx);
      persistSelectedChapter(chs[targetIdx]);
      setMangaMode(false);
      setView('write');
    } finally {
      setLoading(false);
    }
  }, [persistSelectedChapter]);

  const openMangaWorkshop = useCallback(async (s?: Story) => {
    setLoading(true);
    try {
      let targetStory = s;
      if (!targetStory) {
        const stories = await listStories();
        targetStory = stories[0];
      }
      if (!targetStory) {
        // 没有故事时回到小说写作页提示用户先建一个
        setMangaMode(false);
        setView('novel-write');
        return;
      }
      setStory(targetStory);
      localStorage.setItem(LS_STORY_ID, String(targetStory.id));
      const [chs, vols] = await Promise.all([listChapters(targetStory.id), listVolumes(targetStory.id)]);
      setChapters(chs);
      setVolumes(vols);
      _setCurrentIdx(Math.max(0, chs.length - 1));
      persistSelectedChapter(chs[chs.length - 1]);
      // 漫画工坊和写作页用同一个 view='write'，仅 mangaMode 区分右侧栏。
      // 老的 'editor' view 已废弃；改造前那个用 ChatPanel + MangaPanel 拼起来的中间栏被删除。
      setMangaMode(true);
      setView('write');
    } finally {
      setLoading(false);
    }
  }, [persistSelectedChapter]);

  const finishLoading = useCallback(() => setLoading(false), []);

  const goHome = useCallback(() => {
    setView('home');
    setStory(null);
    setChapters([]);
    _setCurrentIdx(0);
    setMangaMode(false);
    replaceHash('');
    localStorage.removeItem(LS_STORY_ID);
    localStorage.removeItem(LS_CHAPTER_ID);
    localStorage.removeItem(LS_CHAPTER_IDX);
  }, []);

  const enterAnalysisDetail = useCallback((storyId: number) => {
    setAnalysisStoryId(storyId);
    setView('analysis-detail');
  }, []);

  const backToAnalysisList = useCallback(() => {
    setAnalysisStoryId(null);
    setView('analysis');
  }, []);

  return {
    view, setView,
    story, chapters, volumes, currentIdx,
    setChapters, setVolumes,
    currentChapter, setCurrentIdx, selectChapterById, selectChapterNumber,
    loading,
    finishLoading,
    enterStory, openMangaWorkshop, goHome,
    mangaMode, setMangaMode,
    analysisStoryId, enterAnalysisDetail, backToAnalysisList,
  };
}

export { LS_STORY_ID, LS_CHAPTER_ID, parseChapterNumberHash };
