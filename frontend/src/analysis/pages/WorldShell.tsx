/**
 * 世界观外壳：/world/:id 时挂载，位于主应用 BrowserRouter 之外。
 *
 * 背景：react-router v7 禁止 Router 嵌套。主应用在 main.tsx 挂了 BrowserRouter，
 * 而世界观内部分析引擎自带 MemoryRouter——嵌套会抛
 * "You cannot render a <Router> inside another <Router>"。
 * 解法：/world/:id 整棵树挪到 BrowserRouter 外渲染（此时 MemoryRouter 是唯一 Router）。
 *
 * 主应用是 URL 驱动状态机：这里的回调只需改写 URL，Root 会切回主应用。
 */
import { useState } from 'react';
import AnalysisDetail from './AnalysisDetail';
import ApiKeySettingsModal from '../../components/ApiKeySettingsModal';
import { goPath } from '../../analysis/lib/mainBridge';
import type { SidebarKey } from '../../components/Sidebar';
// 世界观样式：此壳挂载于 /world/:id（可能直达 URL），
// 不能依赖 AnalysisBookshelf 的 import 顺带加载
import '../world-v2.css';

const SIDEBAR_URLS: Record<string, string> = {
  home: '/',
  write: '/write',
  market: '/market',
  lab: '/lab',
  world: '/world',
};

export function parseWorldStoryId(): number | null {
  const m = window.location.pathname.match(/^\/world\/(\d+)/);
  return m ? Number(m[1]) : null;
}

/** 实验室直达：/world/:id?tab=chapmap|style|scenes */
export function parseWorldTab(): string | null {
  return new URLSearchParams(window.location.search).get('tab');
}

import FactExtractionBanner from '../../components/shared/FactExtractionBanner';

export default function WorldShell() {
  const [apiKeyOpen, setApiKeyOpen] = useState(false);
  const storyId = parseWorldStoryId();
  const tab = parseWorldTab();

  if (storyId == null) {
    return (
      <div className="flex h-screen items-center justify-center text-sm text-stone-400">
        世界观地址无效
      </div>
    );
  }

  return (
    <>
      <FactExtractionBanner storyId={storyId} />
      <AnalysisDetail
        storyId={storyId}
        initialTab={tab}
        onBack={() => goPath('/world')}
        onNavigate={(key: SidebarKey) => goPath(SIDEBAR_URLS[key] ?? '/')}
        onOpenApiKey={() => setApiKeyOpen(true)}
        onOpenChapter={(sid, chapter) =>
          goPath(`/story/${sid}?chapter=${chapter ?? 1}`)
        }
      />
      <ApiKeySettingsModal open={apiKeyOpen} onClose={() => setApiKeyOpen(false)} />
    </>
  );
}
