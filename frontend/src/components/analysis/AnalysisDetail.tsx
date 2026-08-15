/**
 * 作品分析 · 详情页（主应用壳内）。
 *
 * 从书架点进小说后，这里直接嵌入作品分析引擎的完整体验：
 * 参照项目（长篇小说测试）的 AnalysisLayout 顶部导航 + 全部页面
 * （阅读/分析/时间线/图谱/地图/百科/势力/问答/冲突/导出）。
 *
 * 返回书架：AnalysisLayout 顶部返回按钮触发 onBack（回到 AnalysisBookshelf）。
 */
import Sidebar, { type SidebarKey } from '../Sidebar';
import AnalysisWorkspace from './AnalysisWorkspace';

interface Props {
  storyId: number;
  onBack: () => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
  /** 跳转到写作页指定章节（"前往原文"） */
  onOpenChapter: (storyId: number, chapter: number) => void;
}

export default function AnalysisDetail({ storyId, onBack, onNavigate, onOpenApiKey, onOpenChapter }: Props) {
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <Sidebar active="settings" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
      <main className="flex-1 min-w-0 rounded-xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
        <AnalysisWorkspace novelId={String(storyId)} onBack={onBack} onOpenChapter={onOpenChapter} />
      </main>
    </div>
  );
}
