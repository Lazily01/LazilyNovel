import { describe, expect, it } from 'vitest';

import { isSaveShortcut } from '../saveShortcut';

const base = {
  key: 's',
  metaKey: false,
  ctrlKey: false,
  altKey: false,
  shiftKey: false,
  repeat: false,
};

describe('isSaveShortcut', () => {
  it('识别 macOS Command+S 和 Windows Ctrl+S', () => {
    expect(isSaveShortcut({ ...base, metaKey: true })).toBe(true);
    expect(isSaveShortcut({ ...base, ctrlKey: true, key: 'S' })).toBe(true);
  });

  it('不拦截其他组合、长按重复或普通 S', () => {
    expect(isSaveShortcut(base)).toBe(false);
    expect(isSaveShortcut({ ...base, metaKey: true, shiftKey: true })).toBe(false);
    expect(isSaveShortcut({ ...base, ctrlKey: true, altKey: true })).toBe(false);
    expect(isSaveShortcut({ ...base, ctrlKey: true, repeat: true })).toBe(false);
  });
});
