/**
 * AnalysisWorkspace：把作品分析引擎的完整体验嵌进主应用壳。
 *
 * 页面路由（去除了问答，其余保留）：
 *   /analysis/:novelId      分析（提取引擎）
 *   /persons/:novelId       人物（一级页面，核心资产）
 *   /encyclopedia/:novelId  百科（地点/物品/组织/概念）
 *   /foreshadowing/:novelId 伏笔（时间轴）
 *   /conflicts/:novelId     冲突（一致性检查）
 *   /timeline/:novelId      时间线（事件流/泳道）
 *   /graph/:novelId         关系图
 *   /map/:novelId           地图
 *   /factions/:novelId      势力
 *   /scenes/:novelId        场景
 * 由 AnalysisLayout（顶部导航：作品身份条 + tab）包裹。
 *
 * 这里用 MemoryRouter 注入 novelId 路径，AnalysisLayout 从 pathname 提取 novelId。
 * 返回书架：AnalysisLayout 的返回按钮 navigate("/")，由 "/" 路由触发 onBack 回调。
 * 换小说时 key 变化强制 remount。
 */
import { Suspense, lazy, useEffect } from 'react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { Loader2 } from 'lucide-react';

const AnalysisLayout = lazy(() =>
  import('@/app/AnalysisLayout').then((m) => ({ default: m.AnalysisLayout })),
);
const AnalysisPage = lazy(() => import('@/pages/AnalysisPage'));
const OverviewPage = lazy(() => import('@/pages/OverviewPage'));
const PersonsPage = lazy(() => import('@/pages/PersonsPage'));
const TimelinePage = lazy(() => import('@/pages/TimelinePage'));
const EncyclopediaPage = lazy(() => import('@/pages/EncyclopediaPage'));
const ForeshadowingPage = lazy(() => import('@/pages/ForeshadowingPage'));
const ConflictsPage = lazy(() => import('@/pages/ConflictsPage'));
const GraphPage = lazy(() => import('@/pages/GraphPage'));
const MapPage = lazy(() => import('@/pages/MapPage'));
const FactionsPage = lazy(() => import('@/pages/FactionsPage'));
const ScenesPage = lazy(() => import('@/pages/ScenesPage'));
const ChapterMapPage = lazy(() => import('@/pages/ChapterMapPage'));
// OutlinePage/StylePage 已并入总概页（OverviewPage），保留文件供写作页 L1/L3 复用

function Loading() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 text-muted-foreground">
      <Loader2 size={24} className="animate-spin text-blue-500" />
      <span className="text-sm">加载作品分析…</span>
    </div>
  );
}

function SuspenseWrapper({ children }: { children: React.ReactNode }) {
  return <Suspense fallback={<Loading />}>{children}</Suspense>;
}

/** AnalysisLayout 顶部「← 返回」会 navigate("/")，这里命中后触发主应用返回书架。 */
function BackToShelf({ onBack }: { onBack: () => void }) {
  useEffect(() => {
    onBack();
  }, [onBack]);
  return null;
}

interface Props {
  novelId: string;
  onBack: () => void;
  /** 跳转到写作页指定章节（"前往原文"） */
  onOpenChapter?: (storyId: number, chapter: number) => void;
}

export default function AnalysisWorkspace({ novelId, onBack, onOpenChapter }: Props) {
  return (
    <MemoryRouter initialEntries={[`/analysis/${novelId}`]}>
      <Routes>
        <Route path="/" element={<BackToShelf onBack={onBack} />} />
        <Route element={<SuspenseWrapper><AnalysisLayout /></SuspenseWrapper>}>
          <Route path="/analysis/:novelId" element={<SuspenseWrapper><AnalysisPage /></SuspenseWrapper>} />
          <Route path="/overview/:novelId" element={<SuspenseWrapper><OverviewPage /></SuspenseWrapper>} />
          <Route path="/persons/:novelId" element={<SuspenseWrapper><PersonsPage /></SuspenseWrapper>} />
          <Route path="/encyclopedia/:novelId" element={<SuspenseWrapper><EncyclopediaPage /></SuspenseWrapper>} />
          <Route path="/foreshadowing/:novelId" element={<SuspenseWrapper><ForeshadowingPage /></SuspenseWrapper>} />
          <Route path="/conflicts/:novelId" element={<SuspenseWrapper><ConflictsPage /></SuspenseWrapper>} />
          <Route path="/timeline/:novelId" element={<SuspenseWrapper><TimelinePage /></SuspenseWrapper>} />
          <Route path="/graph/:novelId" element={<SuspenseWrapper><GraphPage /></SuspenseWrapper>} />
          <Route path="/map/:novelId" element={<SuspenseWrapper><MapPage /></SuspenseWrapper>} />
          <Route path="/factions/:novelId" element={<SuspenseWrapper><FactionsPage /></SuspenseWrapper>} />
          <Route path="/scenes/:novelId" element={<SuspenseWrapper><ScenesPage /></SuspenseWrapper>} />
          <Route path="/outline/:novelId" element={<SuspenseWrapper><ChapterMapPage /></SuspenseWrapper>} />
        </Route>
        {/* 通配路由：捕获 read/reading 等主应用路径，桥接到写作页章节跳转 */}
        <Route path="*" element={<ChapterJumpBridge onOpenChapter={onOpenChapter} />} />
      </Routes>
    </MemoryRouter>
  );
}

/** 解析"前往原文"的 read 路径（如 /read/{novelId}?chapter=N），触发主应用跳转。 */
function ChapterJumpBridge({ onOpenChapter }: { onOpenChapter?: (storyId: number, chapter: number) => void }) {
  const location = useLocation();
  useEffect(() => {
    if (!onOpenChapter) return;
    const segments = location.pathname.split("/").filter(Boolean);
    // 路径形如 /read/{novelId} 或 /novel/{novelId}/reading
    let storyId: number | null = null;
    if (segments[0] === "read" && segments[1]) storyId = Number(segments[1]);
    if (segments[0] === "novel" && segments[2] === "reading" && segments[1]) storyId = Number(segments[1]);
    if (storyId && !Number.isNaN(storyId)) {
      const chapter = Number(new URLSearchParams(location.search).get("chapter") ?? 0);
      onOpenChapter(storyId, chapter || 0);
    }
  }, [location, onOpenChapter]);
  return null;
}
