import { describe, expect, it } from 'vitest';
import { finalizeBible } from '../bible';
import type { WizardOutline } from '../../../components/homePage/genWizard/types';

describe('finalizeBible', () => {
  it('keeps the long-term chapter target distinct from the initial outline', () => {
    const outline = {
      title: '千章规划',
      bible: { core_conflict: '旧站谜团' },
      outline: [{ volume: '第一卷', chapters: [{ name: '第一章', summary: '开场' }] }],
    } as WizardOutline;

    const finalized = finalizeBible(outline, { totalChapters: 1000, wordsPerChapter: 2000 });

    expect(finalized.bible).toMatchObject({ total_chapters: 1000, word_count: 2000 });
    expect(finalized.outline).toHaveLength(1);
    expect(outline.bible).not.toHaveProperty('total_chapters');
  });
});
