import { describe, expect, it } from 'vitest';
import { planHasChapters, shouldWaitForPlanning } from '../autoWrite';
import type { WizardOutline } from '../../../components/homePage/genWizard/types';

const withChapters = {
  outline: [{ volume: '第一卷', chapters: [{ name: '第一章', summary: '开场' }] }],
} as Pick<WizardOutline, 'outline'>;

const empty = { outline: [] } as Pick<WizardOutline, 'outline'>;

describe('planHasChapters', () => {
  it('detects the first chapter already planned', () => {
    expect(planHasChapters(withChapters)).toBe(true);
    expect(planHasChapters(empty)).toBe(false);
    expect(planHasChapters(null)).toBe(false);
  });
});

describe('shouldWaitForPlanning', () => {
  it('does not wait when chapter 1 is already in the confirmed plan', () => {
    expect(shouldWaitForPlanning('pending', 'task-1', withChapters)).toBe(false);
  });

  it('waits only when the plan has no chapters and the task is trackable', () => {
    expect(shouldWaitForPlanning('pending', 'task-1', empty)).toBe(true);
    expect(shouldWaitForPlanning('pending', null, empty)).toBe(false);
    expect(shouldWaitForPlanning('completed', 'task-1', empty)).toBe(false);
    expect(shouldWaitForPlanning('failed', 'task-1', empty)).toBe(false);
  });
});
