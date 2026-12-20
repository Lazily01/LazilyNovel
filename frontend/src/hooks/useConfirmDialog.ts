/**
 * 确认弹窗 hook。替代浏览器 confirm()。
 */
import { useCallback, useState } from 'react';

export interface ConfirmState {
  title?: string;
  message: React.ReactNode;
  confirmText?: string;
  danger?: boolean;
  onConfirm: () => void;
}

export function useConfirmDialog() {
  const [confirm, setConfirm] = useState<ConfirmState | null>(null);

  const clearConfirm = useCallback(() => setConfirm(null), []);

  return { confirm, setConfirm, clearConfirm };
}
