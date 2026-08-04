import { describe, it, expect, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useInlineCompleteToggle } from '../useInlineCompleteToggle';

const LS_KEY = 'lazilynovel.inlineComplete';

describe('useInlineCompleteToggle', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('defaults to false when localStorage is empty', () => {
    const { result } = renderHook(() => useInlineCompleteToggle());
    const [enabled] = result.current;
    expect(enabled).toBe(false);
  });

  it('reads enabled state from localStorage', () => {
    localStorage.setItem(LS_KEY, '1');
    const { result } = renderHook(() => useInlineCompleteToggle());
    const [enabled] = result.current;
    expect(enabled).toBe(true);
  });

  it('persists to localStorage when toggled', () => {
    const { result } = renderHook(() => useInlineCompleteToggle());
    const [, setEnabled] = result.current;

    act(() => {
      setEnabled(true);
    });

    expect(localStorage.getItem(LS_KEY)).toBe('1');
  });

  it('persists false to localStorage when toggled off', () => {
    localStorage.setItem(LS_KEY, '1');
    const { result } = renderHook(() => useInlineCompleteToggle());
    const [, setEnabled] = result.current;

    act(() => {
      setEnabled(false);
    });

    expect(localStorage.getItem(LS_KEY)).toBe('0');
  });
});