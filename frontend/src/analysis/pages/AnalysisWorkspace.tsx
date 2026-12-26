/**
 * AnalysisWorkspace：把作品分析引擎的完整体验嵌进主应用壳。
 *
 * 页面路由（去除了问答，其余保留）：
 *   /analysis/:novelId      分析（提取引擎）
 *   /persons/:novelId       人物（一级页面，核心资产）
 *   /encyclopedia/:novelId  百科（地点/物品/组织/概念）
 *   /foreshadowing/:novelId 伏笔（时间轴）
 *   /conflicts/:novelId     冲突（一致性检查）
 *   /timeline/:novelId      旧时间线链接转入人物经历或章节事件
 *   /graph/:novelId         关系图
 *   /map/:novelId           地图
 *   /factions/:novelId      势力
 * 创作档案（总概和顶部全目录均可直达，仍兼容 /world/:id?tab=xxx）：
 *   /chapmap/:novelId       作品大纲（原「大纲」Tab）
 *   /style/:novelId         文风指纹
 *   /scenes/:novelId        场景库
 * 由 AnalysisLayout（作品身份条 + 全页面目录）包裹。
 *
 * 这里用 MemoryRouter 注入 novelId 路径，AnalysisLayout 从 pathname 提取 novelId。
 * 返回书架：AnalysisLayout 的返回按钮 navigate("/")，由 "/" 路由触发 onBack 回调。
 * 换小说时 key 变化强制 remount。
 */
import { Suspense, lazy } from 'react';
import { Navigate, Route, Routes, useParams, useSearchParams } from 'react-router-dom';
import { WorldActionsProvider } from '@/app/WorldActionsContext';
import type { Skin } from '../../useSkin';
import { Loader2 } from 'lucide-react';

const AnalysisLayout = lazy(() =>
  import('@/app/AnalysisLayout').then((m) => ({ default: m.AnalysisLayout })),
);
const AnalysisPage = lazy(() => import('@/pages/AnalysisPage'));
const OverviewPage = lazy(() => import('@/pages/OverviewPage'));
const EncyclopediaPage = lazy(() => import('@/pages/EncyclopediaPage'));
const PlotHubPage = lazy(() => import('@/pages/PlotHubPage'));
const WorldHubPage = lazy(() => import('@/pages/WorldHubPage'));
const PersonHubPage = lazy(() => import('@/pages/PersonHubPage'));
const RelationsHubPage = lazy(() => import('@/pages/RelationsHubPage'));
const FactionsPage = lazy(() => import('@/pages/FactionsPage'));
const ScenesPage = lazy(() => import('@/pages/ScenesPage'));
const ChapterMapPage = lazy(() => import('@/pages/ChapterMapPage'));
const StylePage = lazy(() => import('@/pages/StylePage'));

function Loading() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 text-muted-foreground">
      <Loader2 size={24} className="animate-spin text-[var(--c-brand)]" />
      <span className="text-sm">加载作品分析…</span>
    </div>
  );
}

function SuspenseWrapper({ children }: { children: React.ReactNode }) {
  return <Suspense fallback={<Loading />}>{children}</Suspense>;
}

interface Props {
  novelId: string;
  onOpenApiKey?: () => void;
  /** 跳转到写作页指定章节（"前往原文" / "回到稿纸"） */
  onOpenChapter?: (storyId: number, chapter: number) => void;
  onGoBookshelf?: () => void;
  skin?: Skin;
  onSkinChange?: (skin: Skin) => void;
  lastChapter?: number | null;
  embeddedInShell?: boolean;
}

export default function AnalysisWorkspace({
  novelId,
  onOpenApiKey,
  onOpenChapter,
  onGoBookshelf,
  skin,
  onSkinChange,
  lastChapter,
  embeddedInShell,
}: Props) {
  return (
    <WorldActionsProvider
      onOpenApiKey={onOpenApiKey}
      onOpenChapter={onOpenChapter}
      onGoBookshelf={onGoBookshelf}
      skin={skin}
      onSkinChange={onSkinChange}
      lastChapter={lastChapter}
      embeddedInShell={embeddedInShell}
    >
      <Routes>
        <Route path="/world/:novelId" element={<WorldTabRedirect />} />
        <Route element={<SuspenseWrapper><AnalysisLayout /></SuspenseWrapper>}>
          <Route path="/analysis/:novelId" element={<SuspenseWrapper><AnalysisPage /></SuspenseWrapper>} />
          <Route path="/overview/:novelId" element={<SuspenseWrapper><OverviewPage /></SuspenseWrapper>} />
          <Route path="/persons/:novelId" element={<SuspenseWrapper><PersonHubPage /></SuspenseWrapper>} />
          <Route path="/graph/:novelId" element={<SuspenseWrapper><RelationsHubPage /></SuspenseWrapper>} />
          <Route path="/encyclopedia/:novelId" element={<SuspenseWrapper><EncyclopediaPage /></SuspenseWrapper>} />
          {/* 旧地图链接指向百科的地点目录 */}
          <Route path="/hub/:novelId" element={<SuspenseWrapper><WorldHubPage /></SuspenseWrapper>} />
          {/* 剧情与伏笔共用档案，兼容旧链接 */}
          <Route path="/foreshadowing/:novelId" element={<SuspenseWrapper><PlotHubPage /></SuspenseWrapper>} />
          <Route path="/conflicts/:novelId" element={<SuspenseWrapper><PlotHubPage /></SuspenseWrapper>} />
          <Route path="/timeline/:novelId" element={<LegacyTimeline />} />
          <Route path="/factions/:novelId" element={<SuspenseWrapper><FactionsPage /></SuspenseWrapper>} />
          {/* 创作档案：保留实验室 query 直达，同时纳入世界观全目录。 */}
          <Route path="/chapmap/:novelId" element={<SuspenseWrapper><ChapterMapPage /></SuspenseWrapper>} />
          <Route path="/style/:novelId" element={<SuspenseWrapper><StylePage /></SuspenseWrapper>} />
          <Route path="/scenes/:novelId" element={<SuspenseWrapper><ScenesPage /></SuspenseWrapper>} />
        </Route>
        <Route path="*" element={<Navigate to={`/overview/${novelId}`} replace />} />
      </Routes>
    </WorldActionsProvider>
  );
}

/** 实验室 / 外部链接 query tab → 世界观子路由 */
const TAB_PATHS: Record<string, (id: string) => string> = {
  overview: (id) => `/overview/${id}`,
  analysis: (id) => `/analysis/${id}`,
  persons: (id) => `/persons/${id}`,
  graph: (id) => `/graph/${id}`,
  hub: (id) => `/hub/${id}`,
  encyclopedia: (id) => `/encyclopedia/${id}`,
  foreshadowing: (id) => `/foreshadowing/${id}`,
  conflicts: (id) => `/conflicts/${id}`,
  timeline: (id) => `/timeline/${id}`,
  factions: (id) => `/factions/${id}`,
  chapmap: (id) => `/chapmap/${id}`,
  style: (id) => `/style/${id}`,
  scenes: (id) => `/scenes/${id}`,
};

function WorldTabRedirect() {
  const { novelId = '' } = useParams<{ novelId: string }>();
  const [searchParams] = useSearchParams();
  const tab = searchParams.get('tab') ?? '';
  const target = (TAB_PATHS[tab] ?? ((id: string) => `/overview/${id}`))(novelId);
  return <Navigate to={target} replace />;
}

function LegacyTimeline() {
  const { novelId } = useParams();
  const [params] = useSearchParams();
  const person = params.get('focus');
  const to = person
    ? `/persons/${novelId}?person=${encodeURIComponent(person)}&section=history`
    : `/foreshadowing/${novelId}?events=open`;
  return <Navigate to={to} replace />;
}
