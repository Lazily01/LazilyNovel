import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';

import { useSkin } from '../useSkin';
import { LS_KEYS } from '../lib/persist';

describe('useSkin writing-page scope', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute('data-skin');
    document.documentElement.classList.remove('skin-transitioning');
  });

  it('keeps non-writing pages on the default skin', () => {
    localStorage.setItem(LS_KEYS.skin, 'dark');

    const { result, rerender } = renderHook(
      ({ active }) => useSkin(active),
      { initialProps: { active: false } },
    );

    expect(result.current[0]).toBe('dark');
    expect(document.documentElement.dataset.skin).toBe('light');

    rerender({ active: true });
    expect(document.documentElement.dataset.skin).toBe('dark');

    rerender({ active: false });
    expect(document.documentElement.dataset.skin).toBe('light');
  });

  it('persists a writing-page skin without applying it elsewhere', () => {
    const { result } = renderHook(() => useSkin(true));

    act(() => result.current[1]('sepia'));
    expect(result.current[0]).toBe('sepia');
    expect(localStorage.getItem(LS_KEYS.skin)).toBe('sepia');
    expect(document.documentElement.dataset.skin).toBe('sepia');
  });
});
