import type { ReactNode } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';

interface Props {
  step: string | number;
  direction?: 'forward' | 'back';
  /** 共享布局展开时关闭 layout 动画，避免和父容器的 width 过渡互相追赶。 */
  layout?: boolean;
  className?: string;
  children: ReactNode;
}

const EASE_OUT = [0.23, 1, 0.32, 1] as const;

/** 同一个弹窗内部换步骤时保留外框，只让内容按方向轻推并让高度平滑归位。 */
export default function ModalStepTransition({
  step,
  direction = 'forward',
  layout = true,
  className = '',
  children,
}: Props) {
  const reduced = useReducedMotion();
  const enterX = direction === 'forward' ? 24 : -20;
  const exitX = direction === 'forward' ? -14 : 14;

  return (
    <motion.div
      layout={layout}
      className={`app-modal-step-transition ${className}`.trim()}
      transition={{ layout: { duration: reduced || !layout ? 0 : 0.24, ease: EASE_OUT } }}
    >
      <AnimatePresence initial={false} mode="popLayout" custom={direction}>
        <motion.div
          key={step}
          initial={reduced ? false : { opacity: 0, x: enterX }}
          animate={{ opacity: 1, x: 0 }}
          exit={reduced ? undefined : { opacity: 0, x: exitX }}
          transition={{ duration: reduced ? 0 : 0.18, ease: EASE_OUT }}
        >
          {children}
        </motion.div>
      </AnimatePresence>
    </motion.div>
  );
}
