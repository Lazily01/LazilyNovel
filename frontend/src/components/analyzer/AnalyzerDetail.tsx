/**
 * 作品分析 · 详情页（主应用壳内）。
 *
 * 从书架点进小说后，这里直接嵌入 analyzer 子应用（AI Reader）的完整体验：
 * 参照项目（长篇小说测试）的 NovelLayout 顶部导航 + 全部页面
 * （阅读/分析/时间线/图谱/地图/百科/势力/问答/冲突/导出）。
 *
 * 返回书架：NovelLayout 顶部返回按钮触发 onBack（回到 AnalyzerBookshelf）。
 */
import Sidebar, { type SidebarKey } from '../Sidebar';
import AnalyzerWorkspace from './AnalyzerWorkspace';

interface Props {
  storyId: number;
  onBack: () => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
}

export default function AnalyzerDetail({ storyId, onBack, onNavigate, onOpenApiKey }: Props) {
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[#f1f3ef] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <Sidebar active="settings" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
      <main className="flex-1 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
        <AnalyzerWorkspace novelId={String(storyId)} onBack={onBack} />
      </main>
    </div>
  );
}
