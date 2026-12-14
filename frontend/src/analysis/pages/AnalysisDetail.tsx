/**
 * 作品分析 · 详情页（主应用壳内）。
 *
 * 从书架点进小说后，这里直接嵌入作品分析引擎的完整体验：
 * 参照项目（长篇小说测试）的 AnalysisLayout 顶部导航 + 全部页面
 * （总概/大纲/人物/百科/伏笔/冲突/时间线/图谱/地图/势力/场景）。
 *
 * 返回书架：AnalysisLayout 顶部返回按钮触发 onBack（回到 AnalysisBookshelf）。
 */
import AnalysisWorkspace from './AnalysisWorkspace';
import type { Skin } from '../../useSkin';
import '../world-v2.css';

interface Props {
  storyId: number;
  onOpenApiKey?: () => void;
  /** 跳转到写作页指定章节（"前往原文" / "回到稿纸"） */
  onOpenChapter: (storyId: number, chapter: number) => void;
  onGoBookshelf?: () => void;
  skin?: Skin;
  onSkinChange?: (skin: Skin) => void;
  lastChapter?: number | null;
  embeddedInShell?: boolean;
}

export default function AnalysisDetail({
  storyId,
  onOpenApiKey,
  onOpenChapter,
  onGoBookshelf,
  skin,
  onSkinChange,
  lastChapter,
  embeddedInShell,
}: Props) {
  return (
    <div className="flex-1 min-w-0 min-h-0 h-full overflow-hidden bg-[var(--c-bg)]">
      <AnalysisWorkspace
        novelId={String(storyId)}
        onOpenApiKey={onOpenApiKey}
        onOpenChapter={onOpenChapter}
        onGoBookshelf={onGoBookshelf}
        skin={skin}
        onSkinChange={onSkinChange}
        lastChapter={lastChapter}
        embeddedInShell={embeddedInShell}
      />
    </div>
  );
}
