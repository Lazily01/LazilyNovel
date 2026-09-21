import { describe, expect, it } from 'vitest';

import {
  getMapBgColor,
  isDarkBackground,
  locationColor,
} from '../style';

describe('locationColor', () => {
  it('关键字优先：天界 → 金、地府 → 紫', () => {
    expect(locationColor('城', '天界大门')).toBe('#f59e0b');
    expect(locationColor('洞府', '幽冥地府深处')).toBe('#7c3aed');
  });

  it('类型兜底配色', () => {
    expect(locationColor('王国')).toBe('#3b82f6');
    expect(locationColor('都城')).toBe('#10b981');
    expect(locationColor('山脉')).toBe('#84cc16');
    expect(locationColor('宗门')).toBe('#8b5cf6');
    expect(locationColor('湖泊')).toBe('#06b6d4');
    expect(locationColor('不明')).toBe('#6b7280');
  });

  it('无名字时按类型配色；英文/未知类型兜底灰', () => {
    expect(locationColor('城')).toBe('#10b981');
    expect(locationColor('CITY')).toBe('#6b7280');
    expect(locationColor('')).toBe('#6b7280');
  });
});

describe('getMapBgColor', () => {
  it('hierarchy 恒为深蓝', () => {
    expect(getMapBgColor('hierarchy')).toBe('#1a1a2e');
    expect(getMapBgColor('hierarchy', 'sky')).toBe('#1a1a2e');
  });

  it('各 layerType 底色与未知回退 overworld', () => {
    expect(getMapBgColor('constraint', 'sky')).toBe('#0f172a');
    expect(getMapBgColor('constraint', 'underground')).toBe('#1a0a2e');
    expect(getMapBgColor('constraint', 'overworld')).toBe('#eee5d0');
    expect(getMapBgColor('constraint', '不存在的层')).toBe('#f0ead6');
    expect(getMapBgColor('constraint', undefined)).toBe('#eee5d0');
  });
});

describe('isDarkBackground', () => {
  it('hierarchy / 非 overworld 层为暗色，overworld 与空为亮色', () => {
    expect(isDarkBackground('hierarchy')).toBe(true);
    expect(isDarkBackground('constraint', 'sky')).toBe(true);
    expect(isDarkBackground('constraint', 'overworld')).toBe(false);
    expect(isDarkBackground('constraint', undefined)).toBe(false);
  });
});
