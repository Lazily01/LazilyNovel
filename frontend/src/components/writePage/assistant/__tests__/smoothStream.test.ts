import { describe, expect, it } from 'vitest';

import { nextRevealCount } from '../smoothStream';

describe('nextRevealCount', () => {
  it('先露两个字，让人知道回复已经开始', () => {
    expect(nextRevealCount(0, 80, 0, 16)).toBe(2);
    expect(nextRevealCount(0, 1, 0, 16)).toBe(1);
  });

  it('短暂慢起后按积压量加速，并始终连续推进', () => {
    const slow = nextRevealCount(2, 100, 60, 33);
    const fast = nextRevealCount(20, 100, 240, 33);
    expect(slow).toBeGreaterThan(2);
    expect(fast).toBeGreaterThan(20);
    expect(fast).toBeGreaterThan(slow);
  });

  it('不会越过真实流式内容', () => {
    expect(nextRevealCount(48, 50, 500, 33)).toBe(50);
    expect(nextRevealCount(50, 50, 500, 33)).toBe(50);
  });
});
