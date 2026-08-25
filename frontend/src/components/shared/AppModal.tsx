import { X } from 'lucide-react';

/**
 * 通用全屏弹窗：所有「详情」类内容的统一容器。
 * 点开人物/伏笔/一致性等详情时，不再挤在右侧栏小空间里，
 * 而是居中弹出大卡片，✕ 或点遮罩关闭。
 */
interface AppModalProps {
  title?: string;
  onClose: () => void;
  children: React.ReactNode;
  /** 卡片最大宽度（Tailwind 类），默认 2xl */
  size?: 'lg' | 'xl' | '2xl' | '3xl';
  /** 头部右侧额外操作（如刷新按钮） */
  actions?: React.ReactNode;
  /** 追加到卡片容器的类（用于主题化，如暖纸蓝图弹窗） */
  className?: string;
}

const SIZE_CLASS: Record<NonNullable<AppModalProps['size']>, string> = {
  lg: 'max-w-lg',
  xl: 'max-w-xl',
  '2xl': 'max-w-2xl',
  '3xl': 'max-w-3xl',
};

export default function AppModal({ title, onClose, children, size = '2xl', actions, className }: AppModalProps) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 backdrop-blur-[2px] p-4"
      onMouseDown={(e) => {
        // 点遮罩关闭；点卡片内部不关闭
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className={`animate-message-in flex max-h-[85vh] w-full ${SIZE_CLASS[size]} flex-col overflow-hidden rounded-xl border border-stone-200 bg-white shadow-2xl ${className ?? ''}`}
      >
        {(title || actions) && (
          <div className="flex shrink-0 items-center gap-2 border-b border-stone-100 px-4 py-3">
            {title && <span className="font-display text-sm font-bold text-stone-800">{title}</span>}
            <div className="ml-auto flex items-center gap-1">
              {actions}
              <button
                onClick={onClose}
                title="关闭"
                className="flex h-7 w-7 items-center justify-center rounded-lg text-stone-400 transition hover:bg-stone-100 hover:text-stone-700"
              >
                <X size={15} />
              </button>
            </div>
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
      </div>
    </div>
  );
}
