import { describe, expect, it } from 'vitest';
import { finalizeBible, mergeInterviewBible } from '../bible';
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

describe('mergeInterviewBible', () => {
  it('keeps the interview hard constraints while preserving richer model fields', () => {
    const outline = {
      title: '夜班',
      premise: '模型概要',
      bible: {
        protagonist: { personality: '冷静', arc: '从怀疑到直面' },
        core_conflict: '模型自己写的冲突',
        mainline: { midpoint: '中段转折' },
      },
      outline: [{ volume: '第一卷', chapters: [{ name: '第一章', summary: '开场' }] }],
    } as WizardOutline;

    const merged = mergeInterviewBible(outline, {
      protagonist: '夜班急诊科医生',
      protagonist_name: '陈默',
      motivation: '想证明自己还能救人',
      core_conflict: '救活的人本不该活，家属追责',
      opening_hook: '值班表上名字被划掉',
      pronoun: '他',
    });

    expect(merged.bible?.protagonist).toMatchObject({
      name: '陈默',
      identity: '夜班急诊科医生',
      motivation: '想证明自己还能救人',
      pronoun: '他',
      personality: '冷静',
      arc: '从怀疑到直面',
    });
    expect(merged.bible?.core_conflict).toBe('救活的人本不该活，家属追责');
    expect(merged.bible?.mainline?.opening).toBe('值班表上名字被划掉');
    expect(merged.bible?.mainline?.midpoint).toBe('中段转折');
    expect(merged.bible?.interview?.pronoun).toBe('他');
    expect(outline.bible?.core_conflict).toBe('模型自己写的冲突');
  });
});
