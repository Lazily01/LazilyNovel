/**
 * 智能补全开关：用 localStorage 持久化用户选择。
 *
 * 抽出来理由：
 * - 跨多个 useEffect 的状态读写在主组件里很乱
 * - 后续可能加"按章节默认开启"等行为，集中管理便于扩展
 */
import { useEffect, useState } from 'react';
import { LS_INLINE_COMPLETE } from '../components/writePage/types';

export function useInlineCompleteToggle(): readonly [boolean, React.Dispatch<React.SetStateAction<boolean>>] {
  const [enabled, setEnabled] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false;
    return localStorage.getItem(LS_INLINE_COMPLETE) === '1';
  });

  useEffect(() => {
    localStorage.setItem(LS_INLINE_COMPLETE, enabled ? '1' : '0');
  }, [enabled]);

  return [enabled, setEnabled] as const;
}
