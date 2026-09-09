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
 * 创作档案（总概和顶部全目录均可直达，仍兼容 /world/:id?tab=xxx）：
 *   /chapmap/:novelId       大纲规划（原「大纲」Tab）
 *   /style/:novelId         文风指纹
 *   /scenes/:novelId        场景库
 * 由 AnalysisLayout（作品身份条 + 全页面目录）包裹。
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
import { GroupPage, type GroupTab } from '@/components/overview/GroupPage';

/* 栏目聚合页 Tab 定义（世界观导航 5 大栏目，子视图页内切换） */
const PERSON_TABS: GroupTab[] = [
  { key: 'persons', label: '人物', component: PersonsPage },
  { key: 'graph', label: '关系图', component: GraphPage },
];
const WORLD_TABS: GroupTab[] = [
  { key: 'encyclopedia', label: '百科', component: EncyclopediaPage },
  { key: 'map', label: '地图', component: MapPage },
];
const PLOT_TABS: GroupTab[] = [
  { key: 'foreshadowing', label: '伏笔', component: ForeshadowingPage },
  { key: 'conflicts', label: '冲突', component: ConflictsPage },
  { key: 'timeline', label: '时间线', component: TimelinePage },
];
const ChapterMapPage = lazy(() => import('@/pages/ChapterMapPage'));
const StylePage = lazy(() => import('@/pages/StylePage'));
// OutlinePage/StorylineView 已并入总概页/时间线页，保留文件供复用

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
  /** 实验室直达的实验页（/world/:id?tab=xxx），无则默认 /analysis */
  initialTab?: string | null;
}

export default function AnalysisWorkspace({ novelId, onBack, onOpenChapter, initialTab }: Props) {
  // 默认落在总概页（作者心智第一站）；分析控制台在「数据」组可达
  const initialPath = (TAB_PATHS[initialTab ?? ''] ?? ((id: string) => `/overview/${id}`))(novelId);
  return (
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/" element={<BackToShelf onBack={onBack} />} />
        <Route element={<SuspenseWrapper><AnalysisLayout /></SuspenseWrapper>}>
          <Route path="/analysis/:novelId" element={<SuspenseWrapper><AnalysisPage /></SuspenseWrapper>} />
          <Route path="/overview/:novelId" element={<SuspenseWrapper><OverviewPage /></SuspenseWrapper>} />
          <Route path="/persons/:novelId" element={<SuspenseWrapper><GroupPage tabs={PERSON_TABS} initial="persons" /></SuspenseWrapper>} />
          <Route path="/graph/:novelId" element={<SuspenseWrapper><GroupPage tabs={PERSON_TABS} initial="graph" /></SuspenseWrapper>} />
          <Route path="/encyclopedia/:novelId" element={<SuspenseWrapper><GroupPage tabs={WORLD_TABS} initial="encyclopedia" /></SuspenseWrapper>} />
          <Route path="/map/:novelId" element={<SuspenseWrapper><GroupPage tabs={WORLD_TABS} initial="map" /></SuspenseWrapper>} />
          <Route path="/foreshadowing/:novelId" element={<SuspenseWrapper><GroupPage tabs={PLOT_TABS} initial="foreshadowing" /></SuspenseWrapper>} />
          <Route path="/conflicts/:novelId" element={<SuspenseWrapper><GroupPage tabs={PLOT_TABS} initial="conflicts" /></SuspenseWrapper>} />
          <Route path="/timeline/:novelId" element={<SuspenseWrapper><GroupPage tabs={PLOT_TABS} initial="timeline" /></SuspenseWrapper>} />
          <Route path="/factions/:novelId" element={<SuspenseWrapper><FactionsPage /></SuspenseWrapper>} />
          {/* 创作档案：保留实验室 query 直达，同时纳入世界观全目录。 */}
          <Route path="/chapmap/:novelId" element={<SuspenseWrapper><ChapterMapPage /></SuspenseWrapper>} />
          <Route path="/style/:novelId" element={<SuspenseWrapper><StylePage /></SuspenseWrapper>} />
          <Route path="/scenes/:novelId" element={<SuspenseWrapper><ScenesPage /></SuspenseWrapper>} />
        </Route>
        {/* 通配路由：捕获 read/reading 等主应用路径，桥接到写作页章节跳转 */}
        <Route path="*" element={<ChapterJumpBridge onOpenChapter={onOpenChapter} />} />
      </Routes>
    </MemoryRouter>
  );
}

/** 实验室 tab → 世界观内路由 */
const TAB_PATHS: Record<string, (id: string) => string> = {
  chapmap: (id) => `/chapmap/${id}`,
  style: (id) => `/style/${id}`,
  scenes: (id) => `/scenes/${id}`,
};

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
