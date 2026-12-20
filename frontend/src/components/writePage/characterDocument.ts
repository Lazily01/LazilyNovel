import type { CharacterOption } from './types';

interface CharacterDocument {
  version: 1;
  characters: CharacterOption[];
  legacyText?: string;
}

function isCharacter(value: unknown): value is CharacterOption {
  if (!value || typeof value !== 'object') return false;
  const item = value as Record<string, unknown>;
  return (
    typeof item.id === 'string'
    && typeof item.name === 'string'
    && (item.roleType === 'main' || item.roleType === 'secondary')
    && (item.gender === '男' || item.gender === '女' || item.gender === '未知')
    && typeof item.tag === 'string'
    && typeof item.personality === 'string'
  );
}

export function parseCharacterDocument(
  raw: string,
  fallback: CharacterOption[] = [],
): { characters: CharacterOption[]; legacyText: string } {
  const text = raw.trim();
  if (!text) return { characters: fallback, legacyText: '' };

  try {
    const parsed = JSON.parse(text) as unknown;
    if (Array.isArray(parsed)) {
      const characters = parsed.filter(isCharacter);
      return { characters: characters.length > 0 ? characters : fallback, legacyText: '' };
    }
    if (parsed && typeof parsed === 'object') {
      const doc = parsed as Partial<CharacterDocument>;
      const characters = Array.isArray(doc.characters) ? doc.characters.filter(isCharacter) : [];
      return {
        characters: characters.length > 0 ? characters : fallback,
        legacyText: typeof doc.legacyText === 'string' ? doc.legacyText : '',
      };
    }
  } catch {
    // Existing free-form profiles remain available to AI after structured edits are saved.
  }

  return { characters: fallback, legacyText: text };
}

export function serializeCharacterDocument(characters: CharacterOption[], legacyText = ''): string {
  const document: CharacterDocument = {
    version: 1,
    characters,
    ...(legacyText.trim() ? { legacyText: legacyText.trim() } : {}),
  };
  return JSON.stringify(document, null, 2);
}
