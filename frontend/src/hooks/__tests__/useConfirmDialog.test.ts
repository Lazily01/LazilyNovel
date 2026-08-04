import { describe, it, expect, vi } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useConfirmDialog } from '../useConfirmDialog';

describe('useConfirmDialog', () => {
  it('starts with null confirm', () => {
    const { result } = renderHook(() => useConfirmDialog());
    expect(result.current.confirm).toBeNull();
  });

  it('sets confirm state', () => {
    const { result } = renderHook(() => useConfirmDialog());
    const onConfirm = vi.fn();

    act(() => {
      result.current.setConfirm({
        title: '删除',
        message: '确定删除吗？',
        onConfirm,
      });
    });

    expect(result.current.confirm).toEqual({
      title: '删除',
      message: '确定删除吗？',
      onConfirm,
    });
  });

  it('clears confirm state', () => {
    const { result } = renderHook(() => useConfirmDialog());

    act(() => {
      result.current.setConfirm({
        message: 'test',
        onConfirm: vi.fn(),
      });
    });
    expect(result.current.confirm).not.toBeNull();

    act(() => {
      result.current.clearConfirm();
    });
    expect(result.current.confirm).toBeNull();
  });
});