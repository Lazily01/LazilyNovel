import { describe, expect, it } from 'vitest';
import { metaLabel } from '../storyMeta';

describe('story metadata labels', () => {
  it('keeps medium distinct from long in the writing header', () => {
    expect(metaLabel('length_type', 'medium')).toBe('中篇');
    expect(metaLabel('length_type', 'long')).toBe('长篇');
  });
});
