import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  LS_KEYS,
  charactersKey,
  lsGetJSON,
  lsGetString,
  lsRemove,
  lsSetJSON,
  lsSetString,
} from '../persist';

afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe('persist JSON 读写', () => {
  it('lsSetJSON / lsGetJSON 往返', () => {
    lsSetJSON('k', { a: 1, b: [2] });
    expect(lsGetJSON<{ a: number; b: number[] }>('k')).toEqual({ a: 1, b: [2] });
  });

  it('缺失或损坏 JSON 返回 null', () => {
    expect(lsGetJSON('never-set')).toBeNull();
    localStorage.setItem('bad', '{broken');
    expect(lsGetJSON('bad')).toBeNull();
  });
});

describe('persist 字符串读写', () => {
  it('lsSetString / lsGetString 往返，lsRemove 删除', () => {
    lsSetString('s', '值');
    expect(lsGetString('s')).toBe('值');
    lsRemove('s');
    expect(lsGetString('s')).toBeNull();
  });

  it('配额溢出（setItem 抛错）时静默失败不抛出', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('quota', 'QuotaExceededError');
    });
    expect(() => lsSetString('s', 'x')).not.toThrow();
    expect(() => lsSetJSON('j', { big: true })).not.toThrow();
  });

  it('隐私模式（getItem 抛错）时读取返回 null', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('denied', 'SecurityError');
    });
    expect(lsGetString('s')).toBeNull();
    expect(lsGetJSON('j')).toBeNull();
  });
});

describe('LS_KEYS / charactersKey', () => {
  it('所有 key 值唯一且带项目前缀（历史无前缀的除外）', () => {
    const values = Object.values(LS_KEYS);
    expect(new Set(values).size).toBe(values.length);
    for (const v of values) {
      if (v === LS_KEYS.analysisTabsVisited) continue;
      expect(v.startsWith('lazilynovel.')).toBe(true);
    }
  });

  it('charactersKey 按作品区分', () => {
    expect(charactersKey(7)).toBe('characters:7');
  });
});
