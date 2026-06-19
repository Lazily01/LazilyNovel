/**
 * 角色面板状态 + 删除确认对话状态。
 *
 * 从 WritePage 抽出（D3）：所有"角色管理 UI"相关的局部 state。
 * 不含 AI 调用 / 后端持久化（保留在 WritePage 主体里，避免循环依赖 storyId 等）。
 *
 * 持久化兼容现有 WritePage：用 localStorage + key `characters:${storyId}`，
 * 不动旧用户数据。
 */
import { useEffect, useState } from 'react';
import { CHARACTER_OPTIONS, type CharacterOption } from './types';

function lsKey(storyId: number): string {
  return `characters:${storyId}`;
}

function loadCharacters(storyId: number): CharacterOption[] {
  try {
    const saved = localStorage.getItem(lsKey(storyId));
    if (!saved) return CHARACTER_OPTIONS;
    const parsed = JSON.parse(saved);
    return Array.isArray(parsed) ? parsed : CHARACTER_OPTIONS;
  } catch {
    return CHARACTER_OPTIONS;
  }
}

function saveCharacters(storyId: number, characters: CharacterOption[]) {
  try {
    localStorage.setItem(lsKey(storyId), JSON.stringify(characters));
  } catch {
    /* quota exceeded */
  }
}

export interface CharacterPanelState {
  characters: CharacterOption[];
  setCharacters: React.Dispatch<React.SetStateAction<CharacterOption[]>>;
  editingCharacter: CharacterOption | null;
  setEditingCharacter: (c: CharacterOption | null) => void;
  pendingDeleteCharacter: CharacterOption | null;
  setPendingDeleteCharacter: (c: CharacterOption | null) => void;
}

export function useCharacterPanelState(storyId: number): CharacterPanelState {
  const [characters, setCharacters] = useState<CharacterOption[]>(() => loadCharacters(storyId));
  const [editingCharacter, setEditingCharacter] = useState<CharacterOption | null>(null);
  const [pendingDeleteCharacter, setPendingDeleteCharacter] = useState<CharacterOption | null>(null);

  // characters 变化时同步到 localStorage
  useEffect(() => {
    saveCharacters(storyId, characters);
  }, [storyId, characters]);

  return {
    characters,
    setCharacters,
    editingCharacter,
    setEditingCharacter,
    pendingDeleteCharacter,
    setPendingDeleteCharacter,
  };
}
