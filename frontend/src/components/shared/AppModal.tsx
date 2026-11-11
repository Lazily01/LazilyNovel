import { useCallback, useEffect, useId, useRef, useState } from 'react';
import type { ReactNode, RefObject } from 'react';
import { Dialog } from 'radix-ui';
import { X } from 'lucide-react';
import { PandaBlink } from './PandaCompanion';
import './app-modal.css';

interface AppModalProps {
  title?: string;
  description?: string;
  /** 自定义头部的弹窗仍需提供可访问名称。 */
  ariaLabel?: string;
  onClose: () => void;
  children: ReactNode;
  size?: 'sm' | 'lg' | 'xl' | '2xl' | '3xl' | '4xl' | '5xl';
  actions?: ReactNode;
  header?: ReactNode;
  footer?: ReactNode;
  className?: string;
  mascot?: boolean;
  variant?: 'center' | 'drawer';
  initialFocusRef?: RefObject<HTMLElement | null>;
  closeDisabled?: boolean;
  escapeDisabled?: boolean;
}

const EXIT_MS = 200;

/** 复用已有 Radix 的顶层关闭、焦点圈定和滚动锁定。 */
export default function AppModal({
  title, description, ariaLabel, onClose, children, size = '2xl', actions, header,
  footer, className = '', mascot = false, variant = 'center', initialFocusRef,
  closeDisabled = false, escapeDisabled = false,
}: AppModalProps) {
  const [closing, setClosing] = useState(false);
  const closingRef = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const downOnMask = useRef(false);
  const previousFocus = useRef<HTMLElement | null>(document.activeElement as HTMLElement | null);
  const descriptionId = useId();

  const requestClose = useCallback(() => {
    if (closeDisabled || closingRef.current) return;
    closingRef.current = true;
    setClosing(true);
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    timer.current = setTimeout(onClose, reduced ? 0 : EXIT_MS);
  }, [closeDisabled, onClose]);

  useEffect(() => () => {
    if (timer.current !== null) clearTimeout(timer.current);
  }, []);

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) requestClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay
          className={['app-modal-mask', 'app-modal-' + variant, closing && 'closing'].filter(Boolean).join(' ')}
          onMouseDown={(e) => { downOnMask.current = e.target === e.currentTarget; }}
          onMouseUp={(e) => {
            if (downOnMask.current && e.target === e.currentTarget) requestClose();
            downOnMask.current = false;
          }}
        >
          <Dialog.Content
            className={['app-modal-panel', 'app-modal-size-' + size, closing && 'closing', className].filter(Boolean).join(' ')}
            aria-describedby={description ? descriptionId : undefined}
            onEscapeKeyDown={(e) => { e.preventDefault(); if (!escapeDisabled) requestClose(); }}
            onPointerDownOutside={(e) => e.preventDefault()}
            onOpenAutoFocus={(e) => {
              if (initialFocusRef?.current) {
                e.preventDefault();
                initialFocusRef.current.focus();
              }
            }}
            onCloseAutoFocus={(e) => {
              e.preventDefault();
              if (previousFocus.current?.isConnected) previousFocus.current.focus();
            }}
          >
            {header ? <><Dialog.Title className="sr-only">{ariaLabel || title || '详情'}</Dialog.Title>{header}</> : (title || actions) ? (
              <header className="app-modal-header">
                {mascot && <PandaBlink />}
                <div className="app-modal-heading">
                  <Dialog.Title className="app-modal-title">{title || ariaLabel || '详情'}</Dialog.Title>
                  {description && <Dialog.Description id={descriptionId} className="app-modal-description">{description}</Dialog.Description>}
                </div>
                <div className="app-modal-actions">
                  {actions}
                  <button type="button" disabled={closeDisabled || closing} onClick={requestClose} aria-label="关闭" title="关闭 (Esc)" className="app-modal-close">
                    <X size={18} aria-hidden="true" />
                  </button>
                </div>
              </header>
            ) : (
              <Dialog.Title className="sr-only">{ariaLabel || '详情'}</Dialog.Title>
            )}
            <div className="app-modal-content">{children}</div>
            {footer && <footer className="app-modal-footer">{footer}</footer>}
          </Dialog.Content>
        </Dialog.Overlay>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
