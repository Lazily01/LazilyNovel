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
 *   /lab                实验室
 *
 * 兼容旧版分享链接：#chapter-N 会被识别并升级为 ?chapter=N。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { listChapters, listStories, listVolumes, type Story, type Chapter, type Volume } from '../lib/api';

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
  | 'lab';

const ANALYSIS_DETAIL_PREFIXES = new Set([
  'world',
  'overview',
  'analysis',
  'persons',
  'graph',
  'encyclopedia',
  'hub',
  'foreshadowing',
  'conflicts',
  'timeline',
  'factions',
  'chapmap',
  'style',
  'scenes',
]);

const TAB_SLUGS: Record<string, string> = {
  overview: 'overview',
  analysis: 'analysis',
  persons: 'persons',
  graph: 'graph',
  encyclopedia: 'encyclopedia',
  hub: 'hub',
  foreshadowing: 'foreshadowing',
  conflicts: 'conflicts',
  timeline: 'timeline',
  factions: 'factions',
  chapmap: 'chapmap',
  style: 'style',
  scenes: 'scenes',
};

export function parseAnalysisStoryId(pathname: string): number | null {
  const m = pathname.match(/^\/([a-z-]+)\/(\d+)$/);
  if (!m || !ANALYSIS_DETAIL_PREFIXES.has(m[1])) return null;
  return Number(m[2]);
}

function parseReadJumpStoryId(pathname: string): number | null {
  const m = pathname.match(/^\/read\/(\d+)$/) ?? pathname.match(/^\/novel\/(\d+)\/reading$/);
  return m ? Number(m[1]) : null;
}

function viewFromPath(pathname: string): View {
  if (pathname === '/') return 'home';
  if (pathname === '/write') return 'write-hub';
  if (pathname === '/lab') return 'lab';
  if (pathname === '/market') return 'market';
  if (pathname === '/world') return 'analysis';
  if (parseAnalysisStoryId(pathname) != null) return 'analysis-detail';
  if (pathname.startsWith('/story/') || parseReadJumpStoryId(pathname) != null) return 'write';
  return 'home';
}

const VIEW_TO_PATH: Record<View, string> = {
  home: '/',
  'write-hub': '/write',
  write: '/story',
  analysis: '/world',
  'analysis-detail': '/world',
  market: '/market',
  lab: '/lab',
};

/** 旧版分享链接：#chapter-N（兼容，升级为 ?chapter=N） */
export function parseChapterNumberHash(): number | null {
  const raw = window.location.hash.replace(/^#/, '');
  const match = raw.match(/^chapter-(\d+)$/);
  return match ? Number(match[1]) : null;
}

/** 页面切换直接执行：View Transitions 的整页 crossfade 在懒加载下表现为"闪一下+全屏占位", 弃用 */
function withViewTransition(fn: () => void) {
  fn();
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
  enterAnalysisDetail: (storyId: number, tab?: string) => void;
}

export function useStoryNavigation(): StoryNavigation {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();

  const view = viewFromPath(location.pathname);
  const routeStoryId = (() => {
    const m = location.pathname.match(/^\/story\/(\d+)$/);
    return m ? Number(m[1]) : null;
  })();

  const [story, setStory] = useState<Story | null>(null);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [volumes, setVolumes] = useState<Volume[]>([]);
  const [currentIdx, _setCurrentIdx] = useState(0);
  const [loading, setLoading] = useState(true);
  // 每次进书/直达恢复都拿新序号；旧书的慢请求不得覆盖新书状态。
  const entryRequestRef = useRef(0);
  const restoreStartedIdRef = useRef<number | null>(null);
  const loadedStoryIdRef = useRef<number | null>(null);
  const locationPathRef = useRef(location.pathname);
  locationPathRef.current = location.pathname;

  // 用 ref 存储最新 chapters，避免 setCurrentIdx 闭包陈旧导致竞态
  const chaptersRef = useRef(chapters);
  chaptersRef.current = chapters;
  // 最新 currentIdx（setCurrentIdx 同步计算 next 用，替代在 setState updater 内做副作用）
  const currentIdxRef = useRef(currentIdx);
  currentIdxRef.current = currentIdx;

  // 章节号同步到 URL 查询参数（可分享）；旧 hash 链接升级后清掉 hash
  const persistSelectedChapter = useCallback((chapter: Chapter | null | undefined) => {
    if (!chapter) return;
    // URL 作为展示/分享源（进入作品时恢复章节用），书内不再需要 router 感知：
    // 同步 replaceState 即可，dispatch popstate 会让 React Router 全树重渲染，
    // 连续切章时明显卡顿（且 URL→state 已解耦，popstate 无用途）。
    const nextUrl = `${window.location.pathname}?chapter=${chapter.chapter_number}`;
    window.history.replaceState(null, '', nextUrl);
    localStorage.setItem(LS_CHAPTER_ID, String(chapter.id));
    localStorage.removeItem(LS_CHAPTER_IDX);
  }, []);

  const setCurrentIdx = useCallback((idx: number | ((prev: number) => number)) => {
    const chs = chaptersRef.current;
    if (chs.length === 0) return;
    // 同步计算 next（用 ref 取最新值）。URL 写入不在点击处理器里做——
    // state 先变 / URL 后变的窗口会被 URL 同步 effect 用旧 URL 回写（章节被弹回），
    // 统一由下方 state→URL effect 在渲染后写 URL。
    const rawNext = typeof idx === 'function' ? (idx as (prev: number) => number)(currentIdxRef.current) : idx;
    const next = Math.max(0, Math.min(rawNext, chs.length - 1));
    (window as unknown as { __t2?: unknown }).__t2 = { f: 'next', next, at: Date.now() };
    _setCurrentIdx(next);
  }, []);

  // state→URL：当前章变化时在渲染后同步 URL（可分享/刷新不丢）。
  // 幂等（同章不重复写），与 URL→state 的同步 effect 互不触发。
  const lastPersistedChapter = useRef<string | null>(null);
  useEffect(() => {
    const ch = chapters[currentIdx];
    if (!ch) return;
    const key = String(ch.id) + ':' + ch.chapter_number;
    if (lastPersistedChapter.current === key) return;
    lastPersistedChapter.current = key;
    persistSelectedChapter(ch);
  }, [chapters, currentIdx, persistSelectedChapter]);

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
    const idx = chaptersRef.current.findIndex((chapter) => chapter.id === id);
    if (idx >= 0) {
      pendingSelectId.current = null;
      setCurrentIdx(idx);
    } else {
      // AI 刚建的新章尚未进入列表：等列表刷新后再选择。
      pendingSelectId.current = id;
    }
  }, [setCurrentIdx]);

  const selectChapterNumber = useCallback((chapterNumber: number) => {
    const idx = chapters.findIndex((c) => c.chapter_number === chapterNumber);
    if (idx >= 0) setCurrentIdx(idx);
  }, [chapters, setCurrentIdx]);

  const setView = useCallback((v: View) => {
    // 带参数的路由由 enterStory / enterAnalysisDetail 负责跳转
    if (v === 'write' || v === 'analysis-detail') return;
    const target = VIEW_TO_PATH[v];
    if (location.pathname !== target) withViewTransition(() => navigate(target));
  }, [location.pathname, navigate]);

  const enterStory = useCallback(async (s: Story, chapterNumber?: number, restoreRequestId?: number) => {
    const requestId = restoreRequestId ?? ++entryRequestRef.current;
    const entryPath = location.pathname;
    setLoading(true);
    try {
      setStory(s);
      localStorage.setItem(LS_STORY_ID, String(s.id));
      const [chs, vols] = await Promise.all([listChapters(s.id), listVolumes(s.id)]);
      if (entryRequestRef.current !== requestId || locationPathRef.current !== entryPath) return;
      loadedStoryIdRef.current = s.id;
      setChapters(chs);
      setVolumes(vols);
      const requestedIdx = chapterNumber == null
        ? -1
        : chs.findIndex((chapter) => chapter.chapter_number === chapterNumber);
      const targetIdx = requestedIdx >= 0 ? requestedIdx : Math.max(0, chs.length - 1);
      _setCurrentIdx(targetIdx);
      // URL 保持由 state→URL effect 同步，这里只导航到作品路由
      const sameStoryRoute = location.pathname === `/story/${s.id}`;
      withViewTransition(() => navigate(
        `/story/${s.id}`,
        { replace: sameStoryRoute },
      ));
    } finally {
      if (entryRequestRef.current === requestId) setLoading(false);
    }
  }, [location.pathname, navigate, persistSelectedChapter]);

  const finishLoading = useCallback(() => setLoading(false), []);

  const goHome = useCallback(() => {
    entryRequestRef.current++;
    restoreStartedIdRef.current = null;
    loadedStoryIdRef.current = null;
    setStory(null);
    setChapters([]);
    _setCurrentIdx(0);
    localStorage.removeItem(LS_STORY_ID);
    localStorage.removeItem(LS_CHAPTER_ID);
    localStorage.removeItem(LS_CHAPTER_IDX);
    withViewTransition(() => navigate('/'));
  }, [navigate]);

  const enterAnalysisDetail = useCallback((storyId: number, tab?: string) => {
    const slug = (tab && TAB_SLUGS[tab]) || 'overview';
    withViewTransition(() => navigate(`/${slug}/${storyId}`));
  }, [navigate]);

  // ── /story/:id 直达恢复（刷新/分享链接/旧 hash 链接） ──
  useEffect(() => {
    if (view !== 'write') return;
    if (parseReadJumpStoryId(location.pathname) != null) return;
    if (routeStoryId == null) {
      navigate('/', { replace: true });
      return;
    }
    const paramChapter = searchParams.get('chapter')
      ? Number(searchParams.get('chapter'))
      : parseChapterNumberHash();

    // 已在看这本书：URL 参数不再回写 currentIdx。
    // state→URL（点击写 URL）与 URL→state 双向下发会互相触发产生竞态
    // （曾复现：点击章节被 URL 同步用旧值弹回原章，要点两次）。
    // URL 参数只在「进入作品/刷新」时恢复一次（见下方 restoreStartedRef 分支）。
    if (story?.id === routeStoryId && loadedStoryIdRef.current === routeStoryId) return;
    // 首次进入该书：只触发一次恢复加载（StrictMode 双执行 effect 会重复发起，
    // 两个 enterStory 并发写 URL/状态会造成竞态——有的跑成首页、有的卡兜底）。
    // 注意：不要用 cleanup 的 cancelled 标志做“取消跳首页”——StrictMode 模拟
    // 卸载会把它置 true，导致恢复被误判为失败而被踢回首页（曾复现）。
    if (restoreStartedIdRef.current === routeStoryId) return;
    restoreStartedIdRef.current = routeStoryId;
    const requestId = ++entryRequestRef.current;
    (async () => {
      try {
        const stories = await listStories();
        if (entryRequestRef.current !== requestId || locationPathRef.current !== `/story/${routeStoryId}`) return;
        const target = stories.find((s) => s.id === routeStoryId);
        if (!target) {
          navigate('/', { replace: true });
          return;
        }
        await enterStory(target, paramChapter ?? undefined, requestId);
      } catch (err) {
        if (entryRequestRef.current !== requestId) return;
        console.error('直达恢复失败', err);
        navigate('/', { replace: true });
      }
    })();
    // 依赖不含 currentIdx：URL→state 只在进入每本作品时执行一次（restoreStartedIdRef 守卫），
    // 在书内 URL 参数变化不回写 currentIdx，与 state→URL（persistSelectedChapter）解耦。
  }, [view, routeStoryId, searchParams, story, chapters]);

  useEffect(() => {
    if (view !== 'write' && restoreStartedIdRef.current !== null) {
      entryRequestRef.current++;
      restoreStartedIdRef.current = null;
    }
  }, [view]);

  // 已退役的创作工作流链接统一回工作台，避免旧书签落到空白路由。
  useEffect(() => {
    if (location.pathname.startsWith('/workflow/')) {
      navigate('/', { replace: true });
      return;
    }
    const readId = parseReadJumpStoryId(location.pathname);
    if (readId != null) {
      const chParam = Number(searchParams.get('chapter') ?? 0);
      if (story?.id === readId && loadedStoryIdRef.current === readId && chParam > 0) {
        const idx = chaptersRef.current.findIndex((c) => c.chapter_number === chParam);
        if (idx >= 0) setCurrentIdx(idx);
      }
      navigate(`/story/${readId}${location.search}`, { replace: true });
    }
  }, [location.pathname, location.search, navigate, searchParams, story?.id, setCurrentIdx]);

  // 非写作路由：结束 loading（写作路由由 enterStory 管理）
  useEffect(() => {
    if (view !== 'write') setLoading(false);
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
    enterAnalysisDetail,
  };
}

export { LS_STORY_ID, LS_CHAPTER_ID };
