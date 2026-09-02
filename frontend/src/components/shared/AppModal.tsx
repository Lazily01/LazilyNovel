import { useCallback, useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';

/**
 * 通用全屏弹窗：所有「详情」类内容的统一容器。
 * 点开人物/伏笔/一致性等详情时，不再挤在右侧栏小空间里，
 * 而是居中弹出大卡片，✕ / ESC / 点遮罩关闭。
 *
 * 交互契约：
 * - ESC 关闭；点遮罩关闭（mousedown 在遮罩、mouseup 也在遮罩才算，拖选文字不误关）
 * - 打开锁定背景滚动；关闭还原
 * - 出入场动画（mask 淡入淡出 + 卡片上浮），尊重 prefers-reduced-motion
 * - role="dialog" + aria-modal，打开时焦点移入卡片
 */
interface AppModalProps {
  title?: string;
  onClose: () => void;
  children: React.ReactNode;
  /** 卡片最大宽度（Tailwind 类），默认 2xl */
  size?: 'sm' | 'lg' | 'xl' | '2xl' | '3xl' | '4xl';
  /** 头部右侧额外操作（如刷新按钮） */
  actions?: React.ReactNode;
  /** 底部固定操作条（不受内容滚动影响，如 取消/确定 按钮组） */
  footer?: React.ReactNode;
  /** 追加到卡片容器的类（用于主题化，如暖纸蓝图弹窗） */
  className?: string;
}

const SIZE_CLASS: Record<NonNullable<AppModalProps['size']>, string> = {
  sm: 'max-w-sm',
  lg: 'max-w-lg',
  xl: 'max-w-xl',
  '2xl': 'max-w-2xl',
  '3xl': 'max-w-3xl',
  '4xl': 'max-w-4xl',
};

export default function AppModal({ title, onClose, children, size = '2xl', actions, footer, className }: AppModalProps) {
  // 出场动画：先标记 closing，播完动画再真正卸载
  const [closing, setClosing] = useState(false);
  const panelRef = useRef<HTMLDivElement>(null);
  const downOnMask = useRef(false);
  const prevFocus = useRef<HTMLElement | null>(null);

  const requestClose = useCallback(() => {
    setClosing(true);
    window.setTimeout(onClose, 180);
  }, [onClose]);

  // ESC 关闭
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') requestClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [requestClose]);

  // 打开：锁定背景滚动 + 焦点移入卡片；关闭：还原
  useEffect(() => {
    const prevOverflow = document.body.style.overflow;
    prevFocus.current = document.activeElement as HTMLElement | null;
    document.body.style.overflow = 'hidden';
    panelRef.current?.focus();
    return () => {
      document.body.style.overflow = prevOverflow;
      prevFocus.current?.focus?.();
    };
  }, []);

  return (
    <div
      className={`app-modal-mask ${closing ? 'closing' : ''}`}
      onMouseDown={(e) => {
        // 按下时记录是否落在遮罩上（卡片内按下不算）
        downOnMask.current = e.target === e.currentTarget;
      }}
      onMouseUp={(e) => {
        // 按下、抬起都在遮罩 → 真·点遮罩关闭；拖选文字跨出卡片不误关
        if (downOnMask.current && e.target === e.currentTarget) requestClose();
        downOnMask.current = false;
      }}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        className={`app-modal-panel ${closing ? 'closing' : ''} flex max-h-[85vh] w-full ${SIZE_CLASS[size]} flex-col overflow-hidden rounded-xl border border-stone-200 bg-white shadow-2xl outline-none ${className ?? ''}`}
      >
        {(title || actions) && (
          <div className="flex shrink-0 items-center gap-2 border-b border-stone-100 px-4 py-3">
            {title && <span className="font-display text-sm font-bold text-stone-800">{title}</span>}
            <div className="ml-auto flex items-center gap-1">
              {actions}
              <button
                onClick={requestClose}
                title="关闭 (Esc)"
                className="flex h-7 w-7 items-center justify-center rounded-lg text-stone-400 transition hover:bg-stone-100 hover:text-stone-700"
              >
                <X size={15} />
              </button>
            </div>
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
        {footer && (
          <div className="shrink-0 border-t border-stone-100 bg-stone-50/60 px-4 py-3">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}
