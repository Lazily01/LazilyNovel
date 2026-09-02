import { describe, expect, it } from 'vitest';

import { computeLabelLayout, type LabelRect } from '../labelLayout';

function rect(over: Partial<LabelRect> & { name: string }): LabelRect {
  return {
    x: 0, y: 0, w: 0, h: 0,
    priority: 1,
    iconScreenX: 100, iconScreenY: 100,
    labelW: 30, labelH: 10,
    iconSize: 20, fontSize: 10,
    ...over,
  };
}

describe('computeLabelLayout', () => {
  it('互不冲突的标签各自取第一个锚点 bottom', () => {
    const layout = computeLabelLayout([
      rect({ name: 'a', iconScreenX: 100, iconScreenY: 100 }),
      rect({ name: 'b', iconScreenX: 400, iconScreenY: 300 }),
    ]);
    expect(layout.get('a')?.anchor).toBe('bottom');
    expect(layout.get('b')?.anchor).toBe('bottom');
  });

  it('优先级高者先占位，低者退到次选锚点', () => {
    const layout = computeLabelLayout([
      rect({ name: 'high', priority: 5, iconScreenX: 100, iconScreenY: 100 }),
      rect({ name: 'low', priority: 1, iconScreenX: 100, iconScreenY: 100 }),
    ]);
    expect(layout.get('high')?.anchor).toBe('bottom');
    // 同位置 bottom 被占 → right 锚点不碰撞（右移 14px，标签 30 宽错开 y 区间）
    expect(layout.get('low')?.anchor).toBe('right');
  });

  it('8 个锚点全部被遮挡时标签隐藏（无 placement）', () => {
    // 一个大遮罩覆盖受害者 8 个候选锚点的全部落区
    const blocker = rect({
      name: 'blocker',
      priority: 10,
      iconScreenX: 100, iconScreenY: 100,
      labelW: 80, labelH: 60,
      iconSize: 0, fontSize: 0, // 偏移为 0，落区即 icon 周围 80x60
    });
    const victim = rect({
      name: 'victim',
      priority: 1,
      iconScreenX: 100, iconScreenY: 100,
      labelW: 30, labelH: 10,
    });
    const layout = computeLabelLayout([blocker, victim]);
    expect(layout.get('blocker')?.anchor).toBe('bottom');
    expect(layout.has('victim')).toBe(false);
  });
});
