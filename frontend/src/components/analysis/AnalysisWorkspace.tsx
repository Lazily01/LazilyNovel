/**
 * AnalysisWorkspace：把作品分析引擎的完整体验嵌进主应用壳。
 *
 * 参照项目（长篇小说测试）web 模式路由结构：
 *   /analysis/:novelId  /read/:novelId  /graph/:novelId  /map/:novelId
 *   /timeline/:novelId /factions/:novelId /encyclopedia/:novelId
 *   /chat/:novelId /conflicts/:novelId /export/:novelId
 * 由 AnalysisLayout（顶部导航：原文/分析/时间线/图谱/地图/百科/势力/问答/冲突/导出）包裹。
 *
 * 这里用 MemoryRouter 注入 novelId 路径，AnalysisLayout 从 pathname 提取 novelId。
 * 返回书架：AnalysisLayout 的返回按钮 navigate("/")，由 "/" 路由触发 onBack 回调。
 * 换小说时 key 变化强制 remount。
 */
import { Suspense, lazy, useEffect } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { Loader2 } from 'lucide-react';

const AnalysisLayout = lazy(() =>
  import('@/app/AnalysisLayout').then((m) => ({ default: m.AnalysisLayout })),
);
const AnalysisPage = lazy(() => import('@/pages/AnalysisPage'));
const ReadingPage = lazy(() => import('@/pages/ReadingPage'));
const GraphPage = lazy(() => import('@/pages/GraphPage'));
const MapPage = lazy(() => import('@/pages/MapPage'));
const TimelinePage = lazy(() => import('@/pages/TimelinePage'));
const FactionsPage = lazy(() => import('@/pages/FactionsPage'));
const EncyclopediaPage = lazy(() => import('@/pages/EncyclopediaPage'));
const ForeshadowingPage = lazy(() => import('@/pages/ForeshadowingPage'));
const ChatPage = lazy(() => import('@/pages/ChatPage'));
const ConflictsPage = lazy(() => import('@/pages/ConflictsPage'));
const ExportPage = lazy(() => import('@/pages/ExportPage'));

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
}

export default function AnalysisWorkspace({ novelId, onBack }: Props) {
  return (
    <MemoryRouter initialEntries={[`/analysis/${novelId}`]}>
      <Routes>
        <Route path="/" element={<BackToShelf onBack={onBack} />} />
        <Route element={<SuspenseWrapper><AnalysisLayout /></SuspenseWrapper>}>
          <Route path="/analysis/:novelId" element={<SuspenseWrapper><AnalysisPage /></SuspenseWrapper>} />
          <Route path="/read/:novelId" element={<SuspenseWrapper><ReadingPage /></SuspenseWrapper>} />
          <Route path="/graph/:novelId" element={<SuspenseWrapper><GraphPage /></SuspenseWrapper>} />
          <Route path="/map/:novelId" element={<SuspenseWrapper><MapPage /></SuspenseWrapper>} />
          <Route path="/timeline/:novelId" element={<SuspenseWrapper><TimelinePage /></SuspenseWrapper>} />
          <Route path="/factions/:novelId" element={<SuspenseWrapper><FactionsPage /></SuspenseWrapper>} />
          <Route path="/encyclopedia/:novelId" element={<SuspenseWrapper><EncyclopediaPage /></SuspenseWrapper>} />
          <Route path="/foreshadowing/:novelId" element={<SuspenseWrapper><ForeshadowingPage /></SuspenseWrapper>} />
          <Route path="/chat/:novelId" element={<SuspenseWrapper><ChatPage /></SuspenseWrapper>} />
          <Route path="/conflicts/:novelId" element={<SuspenseWrapper><ConflictsPage /></SuspenseWrapper>} />
          <Route path="/export/:novelId" element={<SuspenseWrapper><ExportPage /></SuspenseWrapper>} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}
