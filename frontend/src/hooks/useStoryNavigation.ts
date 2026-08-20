/**
 * 故事导航 hook：URL 驱动的路由式导航。
 *
 * URL 即状态（可分享/刷新不丢/前进后退可用）：
 *   /                   首页（书架 + 一句话建书）
 *   /write              写作中枢
 *   /story/:id?chapter=N  写作页（定位章节）
 *   /market             市场扫榜
 *   /world              世界观书架
 *   /world/:id          世界观详情
 *   /workflow/:id       五阶段创作工作流
 *   /lab                实验室
 *
 * 兼容旧版分享链接：#chapter-N 会被识别并升级为 ?chapter=N。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { listChapters, listStories, listVolumes, type Story, type Chapter, type Volume } from '../api';

const LS_STORY_ID = 'lazilynovel.currentStoryId';
const LS_CHAPTER_ID = 'lazilynovel.currentChapterId';
const LS_CHAPTER_IDX = 'lazilynovel.currentChapterIdx';

export type View =
  | 'home'
  | 'write-hub'
  | 'write'
  | 'analysis'
  | 'analysis-detail'
  | 'market'
  | 'workflow'
  | 'lab';

function viewFromPath(pathname: string): View {
  if (pathname === '/') return 'home';
  if (pathname === '/write') return 'write-hub';
  if (pathname === '/lab') return 'lab';
  if (pathname === '/market') return 'market';
  if (pathname === '/world') return 'analysis';
  if (pathname.startsWith('/world/')) return 'analysis-detail';
  if (pathname.startsWith('/workflow/')) return 'workflow';
  if (pathname.startsWith('/story/')) return 'write';
  return 'home';
}

const VIEW_TO_PATH: Record<View, string> = {
  home: '/',
  'write-hub': '/write',
  write: '/story',
  analysis: '/world',
  'analysis-detail': '/world',
  market: '/market',
  workflow: '/workflow',
  lab: '/lab',
};

/** 旧版分享链接：#chapter-N（兼容，升级为 ?chapter=N） */
export function parseChapterNumberHash(): number | null {
  const raw = window.location.hash.replace(/^#/, '');
  const match = raw.match(/^chapter-(\d+)$/);
  return match ? Number(match[1]) : null;
}

/** 用户发起的页面切换走 View Transitions API，消灭硬切（不支持/减弱动效时直接执行） */
function withViewTransition(fn: () => void) {
  const d = document as Document & { startViewTransition?: (cb: () => void) => unknown };
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (typeof d.startViewTransition === 'function' && !reduced) d.startViewTransition(fn);
  else fn();
}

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
  goHome: () => void;
  /** analysis 详情页当前小说 id（view='analysis-detail' 时有效） */
  analysisStoryId: number | null;
  enterAnalysisDetail: (storyId: number) => void;
  backToAnalysisList: () => void;
  /** 从分析详情页跳转到写作页指定章节 */
  enterStoryFromAnalysis: (storyId: number, chapterNumber?: number) => Promise<void>;
  /** 六阶段创作工作流（故事级） */
  enterWorkflow: (s: Story) => void;
  backToNovelWrite: () => void;
}

export function useStoryNavigation(): StoryNavigation {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();

  const view = viewFromPath(location.pathname);
  const routeStoryId = (() => {
    const m = location.pathname.match(/^\/story\/(\d+)/);
    return m ? Number(m[1]) : null;
  })();
  const analysisStoryId = (() => {
    const m = location.pathname.match(/^\/world\/(\d+)/);
    return m ? Number(m[1]) : null;
  })();
  const workflowStoryId = (() => {
    const m = location.pathname.match(/^\/workflow\/(\d+)/);
    return m ? Number(m[1]) : null;
  })();

  const [story, setStory] = useState<Story | null>(null);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [volumes, setVolumes] = useState<Volume[]>([]);
  const [currentIdx, _setCurrentIdx] = useState(0);
  const [loading, setLoading] = useState(true);

  // 用 ref 存储最新 chapters，避免 setCurrentIdx 闭包陈旧导致竞态
  const chaptersRef = useRef(chapters);
  chaptersRef.current = chapters;

  // 章节号同步到 URL 查询参数（可分享）；旧 hash 链接升级后清掉 hash
  const persistSelectedChapter = useCallback((chapter: Chapter | null | undefined) => {
    if (!chapter) return;
    setSearchParams({ chapter: String(chapter.chapter_number) }, { replace: true });
    if (window.location.hash) {
      const clean = `${window.location.pathname}${window.location.search}`;
      window.history.replaceState(null, '', clean);
    }
    localStorage.setItem(LS_CHAPTER_ID, String(chapter.id));
    localStorage.removeItem(LS_CHAPTER_IDX);
  }, [setSearchParams]);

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

  const setView = useCallback((v: View) => {
    // 带参数的路由由 enterStory / enterAnalysisDetail / enterWorkflow 负责跳转
    if (v === 'write' || v === 'analysis-detail' || v === 'workflow') return;
    const target = VIEW_TO_PATH[v];
    if (location.pathname !== target) withViewTransition(() => navigate(target));
  }, [location.pathname, navigate]);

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
      // 已在同一作品路由（刷新/直达恢复）时 replace，避免历史堆积
      const sameStoryRoute = location.pathname === `/story/${s.id}`;
      withViewTransition(() => navigate(
        `/story/${s.id}${chs[targetIdx] ? `?chapter=${chs[targetIdx].chapter_number}` : ''}`,
        { replace: sameStoryRoute },
      ));
    } finally {
      setLoading(false);
    }
  }, [location.pathname, navigate, persistSelectedChapter]);

  const finishLoading = useCallback(() => setLoading(false), []);

  const goHome = useCallback(() => {
    setStory(null);
    setChapters([]);
    _setCurrentIdx(0);
    localStorage.removeItem(LS_STORY_ID);
    localStorage.removeItem(LS_CHAPTER_ID);
    localStorage.removeItem(LS_CHAPTER_IDX);
    withViewTransition(() => navigate('/'));
  }, [navigate]);

  const enterAnalysisDetail = useCallback((storyId: number) => {
    withViewTransition(() => navigate(`/world/${storyId}`));
  }, [navigate]);

  /** 从分析详情页跳转到写作页指定章节（"前往原文"）。 */
  const enterStoryFromAnalysis = useCallback(async (storyId: number, chapterNumber?: number) => {
    try {
      const stories = await listStories();
      const target = stories.find((s) => s.id === storyId);
      if (target) {
        await enterStory(target, chapterNumber);
      }
    } catch {
      // 找不到故事则留在分析页
    }
  }, [enterStory]);

  const backToAnalysisList = useCallback(() => {
    withViewTransition(() => navigate('/world'));
  }, [navigate]);

  const enterWorkflow = useCallback((s: Story) => {
    setStory(s);
    withViewTransition(() => navigate(`/workflow/${s.id}`));
  }, [navigate]);

  const backToNovelWrite = useCallback(() => {
    setStory(null);
    withViewTransition(() => navigate('/write'));
  }, [navigate]);

  // ── /story/:id 直达恢复（刷新/分享链接/旧 hash 链接） ──
  useEffect(() => {
    if (view !== 'write') return;
    if (routeStoryId == null) {
      navigate('/', { replace: true });
      return;
    }
    const paramChapter = searchParams.get('chapter')
      ? Number(searchParams.get('chapter'))
      : parseChapterNumberHash();

    // 已在看这本书：仅按 URL 参数切换章节
    if (story && story.id === routeStoryId) {
      if (paramChapter != null && chapters.length > 0) {
        const idx = chapters.findIndex((c) => c.chapter_number === paramChapter);
        if (idx >= 0 && idx !== currentIdx) _setCurrentIdx(idx);
      }
      return;
    }

    let cancelled = false;
    (async () => {
      try {
        const stories = await listStories();
        const target = stories.find((s) => s.id === routeStoryId);
        if (!target || cancelled) {
          navigate('/', { replace: true });
          return;
        }
        await enterStory(target, paramChapter ?? undefined);
      } catch {
        if (!cancelled) navigate('/', { replace: true });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [view, routeStoryId, searchParams]);

  // ── /workflow/:id 直达恢复 ──
  useEffect(() => {
    if (view !== 'workflow') return;
    if (workflowStoryId == null) {
      navigate('/write', { replace: true });
      return;
    }
    if (story && story.id === workflowStoryId) return;
    let cancelled = false;
    (async () => {
      try {
        const stories = await listStories();
        const target = stories.find((s) => s.id === workflowStoryId);
        if (!target || cancelled) {
          navigate('/write', { replace: true });
          return;
        }
        setStory(target);
        setLoading(false);
      } catch {
        if (!cancelled) navigate('/write', { replace: true });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [view, workflowStoryId, story, navigate]);

  // 非写作路由：结束 loading（写作路由由 enterStory 管理）
  useEffect(() => {
    if (view !== 'write' && view !== 'workflow') setLoading(false);
  }, [view]);

  const currentChapter = chapters[currentIdx] ?? null;

  return {
    view, setView,
    story, chapters, volumes, currentIdx,
    setChapters, setVolumes,
    currentChapter, setCurrentIdx, selectChapterById, selectChapterNumber,
    loading,
    finishLoading,
    enterStory, goHome,
    analysisStoryId, enterAnalysisDetail, backToAnalysisList,
    enterStoryFromAnalysis,
    enterWorkflow, backToNovelWrite,
  };
}

export { LS_STORY_ID, LS_CHAPTER_ID };
