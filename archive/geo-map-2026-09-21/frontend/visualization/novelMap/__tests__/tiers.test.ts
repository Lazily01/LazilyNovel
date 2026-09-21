import { describe, expect, it } from 'vitest';

import {
  getVisibleTiers,
  TIER_DOT_RADIUS,
  TIER_FONT_WEIGHT,
  TIER_ICON_SIZE,
  TIER_LABELS,
  TIER_MIN_SCALE,
  TIER_TEXT_SIZE,
  TIER_WEIGHT,
  TIERS,
} from '../tiers';

describe('getVisibleTiers', () => {
  it('低于最低阈值时返回空串', () => {
    expect(getVisibleTiers(0.2)).toBe('');
  });

  it('各档位返回对应可见层级集合', () => {
    expect(getVisibleTiers(0.3)).toBe('大洲');
    expect(getVisibleTiers(0.8)).toBe('大洲/国/区域');
    expect(getVisibleTiers(1.2)).toBe('大洲/国/区域/城镇');
    expect(getVisibleTiers(3.0)).toBe('大洲/国/区域/城镇/地点/建筑');
  });

  it('scaleDivisor 放大阈值（大画布 fit-view 时按比例下调）', () => {
    expect(getVisibleTiers(0.6)).toBe('大洲/国');
    expect(getVisibleTiers(0.6, 2)).toBe('大洲/国/区域/城镇');
  });
});

describe('TIER_* 常量一致性', () => {
  it('每个 tier 在所有映射里都有键，且权重与可见阈值排序一致', () => {
    const maps = [
      TIER_MIN_SCALE,
      TIER_WEIGHT,
      TIER_TEXT_SIZE,
      TIER_ICON_SIZE,
      TIER_DOT_RADIUS,
      TIER_FONT_WEIGHT,
      TIER_LABELS,
    ];
    for (const tier of TIERS) {
      for (const map of maps) {
        expect(map, `tier=${tier}`).toHaveProperty(tier);
      }
    }
    // 权重降序 = 出现阈值升序（大层级先出现、更醒目）
    const weights = TIERS.map((t) => TIER_WEIGHT[t]);
    expect([...weights].sort((a, b) => b - a)).toEqual(weights);
  });
});
