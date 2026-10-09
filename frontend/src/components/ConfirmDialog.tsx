import { useRef } from 'react';
import { AlertTriangle } from 'lucide-react';
import AppModal from './shared/AppModal';

interface Props {
  open: boolean;
  title?: string;
  message: React.ReactNode;
  confirmText?: string;
  cancelText?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/**
 * 通用确认弹窗：替代浏览器原生 confirm()，与项目设计语言一致。
 * 骨架复用 AppModal（ESC / 点遮罩关闭 / 背景滚动锁定）；
 * Enter 仅激活当前聚焦的按钮；初始焦点在取消。
 * 使用方式：通过 useConfirm() Hook 或直接受控渲染。
 */
export default function ConfirmDialog({
  open,
  title = '请确认',
  message,
  confirmText = '确定',
  cancelText = '取消',
  danger = false,
  onConfirm,
  onCancel,
}: Props) {
  const cancelRef = useRef<HTMLButtonElement>(null);

  if (!open) return null;

  return (
    <AppModal title={title} onClose={onCancel} size="sm" initialFocusRef={cancelRef}
      footer={
        <div className="flex justify-end gap-2">
          <button ref={cancelRef} type="button" onClick={onCancel} className="popup-secondary">{cancelText}</button>
          <button type="button" onClick={onConfirm} className={danger ? 'popup-danger' : 'popup-primary'}>{confirmText}</button>
        </div>
      }
    >
      <div className="popup-confirm-body">
        <div className={`popup-confirm-icon${danger ? ' danger' : ''}`}>
          <AlertTriangle size={18} />
        </div>
        <div className="flex-1 min-w-0">
          <div className="popup-confirm-message">
            {message}
          </div>
        </div>
      </div>
    </AppModal>
  );
}
