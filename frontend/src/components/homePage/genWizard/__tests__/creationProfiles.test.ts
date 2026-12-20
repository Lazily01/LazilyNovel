import { describe, expect, it } from 'vitest';
import { getCreationProfile } from '../creationProfiles';

describe('creation profiles', () => {
  it('keeps short, medium, long and script distinct', () => {
    expect(getCreationProfile('短篇').id).toBe('short');
    expect(getCreationProfile('中篇').id).toBe('medium');
    expect(getCreationProfile('长篇').id).toBe('long');
    expect(getCreationProfile('短剧').id).toBe('script');
  });

  it('uses different planning labels and targets', () => {
    expect(getCreationProfile('短篇').planTitle).toContain('短篇');
    expect(getCreationProfile('中篇').defaultChapters).toBe(60);
    expect(getCreationProfile('长篇').defaultChapters).toBe(1000);
    expect(getCreationProfile('短剧').unit).toBe('集');
  });

  it('scales character and foreshadow budgets with the story form', () => {
    expect(getCreationProfile('短篇').budgets.coreCharacters).toBeLessThan(
      getCreationProfile('长篇').budgets.coreCharacters,
    );
    expect(getCreationProfile('中篇').budgets.foreshadowingPlan).toBeGreaterThan(
      getCreationProfile('短篇').budgets.foreshadowingPlan,
    );
  });
});
