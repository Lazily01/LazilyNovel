import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';

import { getStoryCharacters, saveStoryCharacters } from '../../lib/api';
import { parseCharacterDocument, serializeCharacterDocument } from './characterDocument';
import type { CharacterOption } from './types';
import { errorMessage } from "../../lib/errors";

function lsKey(storyId: number): string {
  return `characters:${storyId}`;
}

function loadLocalCharacters(storyId: number): CharacterOption[] {
  try {
    const saved = localStorage.getItem(lsKey(storyId));
    if (!saved) return [];
    const parsed = JSON.parse(saved) as unknown;
    return Array.isArray(parsed) ? parseCharacterDocument(saved).characters : [];
  } catch {
    return [];
  }
}

function saveLocalCharacters(storyId: number, characters: CharacterOption[]) {
  try {
    localStorage.setItem(lsKey(storyId), JSON.stringify(characters));
  } catch {
    // Backend persistence remains the source of truth when storage quota is exhausted.
  }
}

export interface CharacterPanelState {
  characters: CharacterOption[];
  setCharacters: React.Dispatch<React.SetStateAction<CharacterOption[]>>;
  editingCharacter: CharacterOption | null;
  setEditingCharacter: (character: CharacterOption | null) => void;
  pendingDeleteCharacter: CharacterOption | null;
  setPendingDeleteCharacter: (character: CharacterOption | null) => void;
  loading: boolean;
  saving: boolean;
  reloadCharacters: () => Promise<void>;
}

export function useCharacterPanelState(storyId: number): CharacterPanelState {
  const [characters, setCharactersState] = useState<CharacterOption[]>(() => loadLocalCharacters(storyId));
  const [editingCharacter, setEditingCharacter] = useState<CharacterOption | null>(null);
  const [pendingDeleteCharacter, setPendingDeleteCharacter] = useState<CharacterOption | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const charactersRef = useRef(characters);
  const legacyTextRef = useRef('');
  const persistTimerRef = useRef<number | null>(null);
  const activeStoryRef = useRef(storyId);

  const applyCharacters = useCallback((next: CharacterOption[]) => {
    charactersRef.current = next;
    setCharactersState(next);
  }, []);

  const reloadCharacters = useCallback(async () => {
    const targetStoryId = storyId;
    setLoading(true);
    try {
      const local = loadLocalCharacters(targetStoryId);
      const response = await getStoryCharacters(targetStoryId);
      if (activeStoryRef.current !== targetStoryId) return;
      const parsed = parseCharacterDocument(response.characters, local);
      legacyTextRef.current = parsed.legacyText;
      applyCharacters(parsed.characters);
      saveLocalCharacters(targetStoryId, parsed.characters);
    } catch (error) {
      if (activeStoryRef.current !== targetStoryId) return;
      applyCharacters(loadLocalCharacters(targetStoryId));
      toast.error('角色设定加载失败', {
        description: errorMessage(error, '已使用本机备份'),
      });
    } finally {
      if (activeStoryRef.current === targetStoryId) setLoading(false);
    }
  }, [applyCharacters, storyId]);

  useEffect(() => {
    activeStoryRef.current = storyId;
    legacyTextRef.current = '';
    setEditingCharacter(null);
    setPendingDeleteCharacter(null);
    applyCharacters(loadLocalCharacters(storyId));
    void reloadCharacters();
  }, [applyCharacters, reloadCharacters, storyId]);

  useEffect(() => () => {
    if (persistTimerRef.current !== null) window.clearTimeout(persistTimerRef.current);
  }, []);

  const setCharacters = useCallback<React.Dispatch<React.SetStateAction<CharacterOption[]>>>((action) => {
    const next = typeof action === 'function' ? action(charactersRef.current) : action;
    applyCharacters(next);
    saveLocalCharacters(storyId, next);

    if (persistTimerRef.current !== null) window.clearTimeout(persistTimerRef.current);
    const targetStoryId = storyId;
    const payload = serializeCharacterDocument(next, legacyTextRef.current);
    persistTimerRef.current = window.setTimeout(async () => {
      setSaving(true);
      try {
        await saveStoryCharacters(targetStoryId, payload);
      } catch (error) {
        toast.error('角色设定保存失败', {
          description: error instanceof Error ? error.message : '请稍后重试',
        });
      } finally {
        if (activeStoryRef.current === targetStoryId) setSaving(false);
      }
    }, 400);
  }, [applyCharacters, storyId]);

  return {
    characters,
    setCharacters,
    editingCharacter,
    setEditingCharacter,
    pendingDeleteCharacter,
    setPendingDeleteCharacter,
    loading,
    saving,
    reloadCharacters,
  };
}
