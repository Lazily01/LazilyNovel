/**
 * 角色 CRUD + 图谱同步 hook。
 *
 * 从 WritePage.tsx 提取：角色增删改查、图谱发现角色同步、模式切换。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { streamAIChat } from '../../lib/api';
import {
  getGraphStatus,
  listGraphCharacters,
  type GraphCharacter,
} from '../../lib/api/stories';
import type { CharacterOption, CharacterRoleType, WriteMode } from './types';
import type { useCharacterPanelState } from './useCharacterPanelState';
import { errorMessage } from "../../lib/errors";

interface Opts {
  characterPanel: ReturnType<typeof useCharacterPanelState>;
  setWriteMode: (mode: WriteMode) => void;
  storyId: number;
}

export function useCharacterCRUD({ characterPanel, setWriteMode, storyId }: Opts) {
  const {
    characters, setCharacters,
    editingCharacter, setEditingCharacter,
    pendingDeleteCharacter, setPendingDeleteCharacter,
  } = characterPanel;
  const [generatingRole, setGeneratingRole] = useState<CharacterRoleType | null>(null);

  // ── 作品记忆角色同步：首次加载时从记忆（事实层）拉已发现角色 ──
  // M25：用 syncedStoryId ref 取代 characters.length 守卫，避免用户删空角色后触发重新导入。
  const syncedStoryId = useRef<number | null>(null);
  useEffect(() => {
    if (!storyId || syncedStoryId.current === storyId) return;
    syncedStoryId.current = storyId;
    let cancelled = false;
    (async () => {
      try {
        // 记忆尚未同步（无分析数据）时不拉取，避免空请求
        const status = await getGraphStatus(storyId);
        if (cancelled || !status.built) return;
        const { characters: discovered } = await listGraphCharacters(storyId);
        if (cancelled || !discovered?.length) return;
        setCharacters((prev) => {
          const existingNames = new Set(prev.map((c) => c.name));
          const newChars: CharacterOption[] = [];
          for (const gc of discovered) {
            if (existingNames.has(gc.name)) continue;
            const attrs = gc.attributes || {};
            newChars.push({
              id: `graph-${gc.uuid || Date.now() + Math.random()}`,
              name: gc.name,
              roleType: attrs.role_type?.includes('主') ? 'main' : 'secondary',
              gender: (attrs.gender === '女' ? '女' : attrs.gender === '男' ? '男' : '未知') as CharacterOption['gender'],
              tag: attrs.personality || gc.labels?.[0] || '',
              personality: attrs.motivation || attrs.personality || gc.summary || '',
            });
          }
          if (newChars.length === 0) return prev;
          return [...prev, ...newChars];
        });
        toast.success(`作品记忆中发现 ${discovered.length} 个角色`, { description: '已添加到设定面板' });
      } catch { /* silent */ }
    })();
    return () => { cancelled = true; };
  }, [storyId, setCharacters]);

  // ── 图谱/AI 发现角色回调 ──
  const handleCharactersDiscovered = useCallback((discovered: GraphCharacter[]) => {
    setCharacters((prev) => {
      const existingNames = new Set(prev.map((c) => c.name));
      const newChars: CharacterOption[] = [];
      for (const gc of discovered) {
        if (existingNames.has(gc.name)) continue;
        const attrs = gc.attributes || {};
        newChars.push({
          id: `graph-${gc.uuid || Date.now() + Math.random()}`, name: gc.name,
          roleType: attrs.role_type?.includes('主') ? 'main' : 'secondary',
          gender: (attrs.gender === '女' ? '女' : attrs.gender === '男' ? '男' : '未知') as CharacterOption['gender'],
          tag: attrs.personality || gc.labels?.[0] || '',
          personality: attrs.motivation || attrs.personality || gc.summary || '',
        });
      }
      if (newChars.length === 0) return prev;
      return [...prev, ...newChars];
    });
    toast.success(`AI 识别出 ${discovered.length} 个角色`, { description: '已添加到设定面板' });
  }, [setCharacters]);

  // ── CRUD handlers ──
  const handleOpenCharacterList = useCallback(() => setWriteMode('characters'), [setWriteMode]);

  const handleAddCharacter = useCallback((roleType: CharacterRoleType) => {
    const newCharacter: CharacterOption = {
      id: `${roleType}-${Date.now()}`, name: '未命名', roleType, gender: '男',
      tag: roleType === 'main' ? '主要角色' : '次要角色', personality: '待补充',
    };
    setCharacters((prev) => [...prev, newCharacter]);
    setEditingCharacter(newCharacter);
    setWriteMode('characterEdit');
    toast.success(`已添加第 ${characters.filter((c) => c.roleType === roleType).length + 1} 个${roleType === 'main' ? '主要角色' : '次要角色'}`);
  }, [characters, setCharacters, setEditingCharacter, setWriteMode]);

  const handleGenerateCharacter = useCallback((roleType: CharacterRoleType) => {
    if (generatingRole) return;
    setGeneratingRole(roleType);
    let collected = '';
    const existingNames = characters.map((character) => character.name).join('、') || '暂无';
    streamAIChat({
      messages: [{
        role: 'user',
        content: [
          `为一部中文小说设计一个${roleType === 'main' ? '主要' : '次要'}角色。`,
          `已有角色：${existingNames}。请避免重名。`,
          '只输出一个 JSON 对象，不要 Markdown，字段为 name、gender（男/女/未知）、tag、personality、background、relationships。',
        ].join('\n'),
      }],
      onDelta: (delta) => { collected += delta; },
      onDone: () => {
        try {
          const jsonText = collected.replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '').trim();
          const parsed = JSON.parse(jsonText) as Record<string, unknown>;
          if (typeof parsed.name !== 'string' || !parsed.name.trim()) throw new Error('缺少角色名');
          const gender = parsed.gender === '男' || parsed.gender === '女' ? parsed.gender : '未知';
          const generatedCharacter: CharacterOption = {
            id: `generated-${roleType}-${Date.now()}`,
            name: parsed.name.trim(),
            roleType,
            gender,
            tag: typeof parsed.tag === 'string' ? parsed.tag : '',
            personality: typeof parsed.personality === 'string' ? parsed.personality : '',
            background: typeof parsed.background === 'string' ? parsed.background : '',
            relationships: typeof parsed.relationships === 'string' ? parsed.relationships : '',
          };
          setCharacters((prev) => [...prev, generatedCharacter]);
          toast.success(`已生成角色「${generatedCharacter.name}」`);
        } catch (error) {
          toast.error('角色生成结果无法解析', {
            description: errorMessage(error, '请重试'),
          });
        } finally {
          setGeneratingRole(null);
        }
      },
      onError: (message) => {
        setGeneratingRole(null);
        toast.error('角色生成失败', { description: message });
      },
    });
  }, [characters, generatingRole, setCharacters]);

  const handleEditCharacter = useCallback((character: CharacterOption) => {
    setEditingCharacter(character);
    setWriteMode('characterEdit');
  }, [setEditingCharacter, setWriteMode]);

  const handleSaveCharacter = useCallback((character: CharacterOption) => {
    setCharacters((prev) => prev.map((item) => (item.id === character.id ? character : item)));
    setEditingCharacter(character);
    setWriteMode('characters');
    toast.success('角色设定已保存');
  }, [setCharacters, setEditingCharacter, setWriteMode]);

  const handleDeleteCharacter = useCallback((characterId: string) => {
    const target = characters.find((c) => c.id === characterId);
    if (target) setPendingDeleteCharacter(target);
  }, [characters, setPendingDeleteCharacter]);

  const confirmDeleteCharacter = useCallback(() => {
    if (!pendingDeleteCharacter) return;
    const characterId = pendingDeleteCharacter.id;
    setCharacters((prev) => prev.filter((c) => c.id !== characterId));
    if (editingCharacter?.id === characterId) { setEditingCharacter(null); setWriteMode('characters'); }
    setPendingDeleteCharacter(null);
    toast.success('角色已删除');
  }, [pendingDeleteCharacter, editingCharacter, setCharacters, setEditingCharacter, setPendingDeleteCharacter, setWriteMode]);

  const handleBackToCharacterList = useCallback(() => setWriteMode('characters'), [setWriteMode]);
  const handleBackToChapter = useCallback(() => setWriteMode('chapter'), [setWriteMode]);

  return {
    characters,
    editingCharacter,
    pendingDeleteCharacter,
    generatingRole,
    setPendingDeleteCharacter,
    handleOpenCharacterList,
    handleCharactersDiscovered,
    handleAddCharacter,
    handleGenerateCharacter,
    handleEditCharacter,
    handleSaveCharacter,
    handleDeleteCharacter,
    confirmDeleteCharacter,
    handleBackToCharacterList,
    handleBackToChapter,
  };
}
