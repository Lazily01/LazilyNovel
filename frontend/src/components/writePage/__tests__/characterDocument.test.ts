import { describe, expect, it } from 'vitest';

import { parseCharacterDocument, serializeCharacterDocument } from '../characterDocument';

const character = {
  id: 'main-1',
  name: '林澜',
  roleType: 'main' as const,
  gender: '女' as const,
  tag: '记者',
  personality: '冷静、好奇',
  background: '曾调查一起失踪案',
  relationships: '与周深互为竞争对手',
};

describe('character document persistence', () => {
  it('round-trips structured characters', () => {
    const raw = serializeCharacterDocument([character]);
    expect(parseCharacterDocument(raw).characters).toEqual([character]);
  });

  it('preserves legacy free-form profiles during migration', () => {
    const parsed = parseCharacterDocument('林澜：记者，性格冷静。', [character]);
    expect(parsed.characters).toEqual([character]);
    expect(parsed.legacyText).toContain('林澜');
    expect(serializeCharacterDocument(parsed.characters, parsed.legacyText)).toContain('legacyText');
  });

  it('drops malformed structured entries', () => {
    const parsed = parseCharacterDocument(JSON.stringify({ version: 1, characters: [{ name: '缺字段' }] }));
    expect(parsed.characters).toEqual([]);
  });
});
