/**
 * 作品分析 · 详情页（主应用壳内）。
 *
 * 从书架点进小说后，这里直接嵌入作品分析引擎的完整体验：
 * 参照项目（长篇小说测试）的 AnalysisLayout 顶部导航 + 全部页面
 * （总概/大纲/人物/百科/伏笔/冲突/时间线/图谱/地图/势力/场景）。
 *
 * 返回书架：AnalysisLayout 顶部返回按钮触发 onBack（回到 AnalysisBookshelf）。
 */
import Sidebar, { type SidebarKey } from '../../components/Sidebar';
import AnalysisWorkspace from './AnalysisWorkspace';

interface Props {
  storyId: number;
  onBack: () => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
  /** 跳转到写作页指定章节（"前往原文"） */
  onOpenChapter: (storyId: number, chapter: number) => void;
  /** 实验室直达的实验页（/world/:id?tab=xxx） */
  initialTab?: string | null;
}

export default function AnalysisDetail({ storyId, onBack, onNavigate, onOpenApiKey, onOpenChapter, initialTab }: Props) {
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <Sidebar active="world" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
      <div className="flex-1 min-w-0 relative">
        <main className="h-full rounded-xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
          <AnalysisWorkspace novelId={String(storyId)} onBack={onBack} onOpenChapter={onOpenChapter} initialTab={initialTab} />
        </main>
      </div>
    </div>
  );
}
