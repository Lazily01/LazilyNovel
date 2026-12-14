import { createContext, useContext, type ReactNode } from 'react';
import type { Skin } from '../../useSkin';

export interface WorldActionsValue {
  onOpenApiKey?: () => void;
  onOpenChapter?: (storyId: number, chapter: number) => void;
  onGoBookshelf?: () => void;
  skin?: Skin;
  onSkinChange?: (skin: Skin) => void;
  lastChapter?: number | null;
  /** 嵌在主应用 Sidebar 壳内时为 true：顶栏隐藏与左侧栏重复的皮肤/模型入口 */
  embeddedInShell?: boolean;
}

const WorldActionsContext = createContext<WorldActionsValue>({});

interface ProviderProps extends WorldActionsValue {
  children: ReactNode;
}

export function WorldActionsProvider({
  onOpenApiKey,
  onOpenChapter,
  onGoBookshelf,
  skin,
  onSkinChange,
  lastChapter,
  embeddedInShell,
  children,
}: ProviderProps) {
  return (
    <WorldActionsContext.Provider
      value={{
        onOpenApiKey,
        onOpenChapter,
        onGoBookshelf,
        skin,
        onSkinChange,
        lastChapter,
        embeddedInShell,
      }}
    >
      {children}
    </WorldActionsContext.Provider>
  );
}

export function useWorldActions(): WorldActionsValue {
  return useContext(WorldActionsContext);
}
