/**
 * 首页 v2 · 动效原语
 * 入场编排（IntersectionObserver + stagger）、line-mask 标题揭示、
 * 数字滚动、3D tilt。全部零依赖，缓动统一走 --hv2-ease。
 */
import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

export function useInView<T extends HTMLElement>(threshold = 0.15): { ref: RefObject<T | null>; inView: boolean } {
  const ref = useRef<T | null>(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === 'undefined') { setInView(true); return; }
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) { setInView(true); io.disconnect(); }
      },
      { threshold },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [threshold]);
  return { ref, inView };
}

/** 上升入场容器：进入视口后淡入上移，delay 用于 stagger 编排 */
export function Reveal({ delay = 0, className = '', children }: { delay?: number; className?: string; children: ReactNode }) {
  const { ref, inView } = useInView<HTMLDivElement>();
  return (
    <div
      ref={ref}
      className={`hv2-rv ${inView ? 'in' : ''} ${className}`}
      style={delay ? { transitionDelay: `${delay}ms` } : undefined}
    >
      {children}
    </div>
  );
}

/** line-mask 标题揭示：外层裁切，内层上移滑出 */
export function MaskLine({ delay = 0, children }: { delay?: number; children: ReactNode }) {
  const { ref, inView } = useInView<HTMLSpanElement>();
  return (
    <span ref={ref} className={`hv2-mask ${inView ? 'in' : ''}`}>
      <span style={delay ? { transitionDelay: `${delay}ms` } : undefined}>{children}</span>
    </span>
  );
}

/** 数字滚动：进入视口后 rAF easeOutCubic 计数。
 *
 * 未入视口（如页面底部区块、用户没滚动）时直接显示真实值——
 * 绝不能让用户看到 0：数字动画只是装饰，正确性优先。
 * decimals > 0 时按小数位滚动（如累计万字 126.8）。
 */
export function CountUp({ value, duration = 1200, decimals = 0 }: { value: number; duration?: number; decimals?: number }) {
  const { ref, inView } = useInView<HTMLSpanElement>(0.15);
  const [n, setN] = useState(0);
  const factor = 10 ** decimals;
  useEffect(() => {
    if (!inView) return;
    let raf = 0;
    const t0 = performance.now();
    const step = (t: number) => {
      const p = Math.min((t - t0) / duration, 1);
      setN(Math.round(value * factor * (1 - Math.pow(1 - p, 3))));
      if (p < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [inView, value, duration, factor]);
  const fmt = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: decimals });
  const display = inView ? fmt(n / factor) : fmt(value);
  return <span ref={ref} className="hv2-tabular">{display}</span>;
}

/** 3D 精装书鼠标 tilt：追手旋转，离开回正 */
export function useTilt<T extends HTMLElement>(maxDeg = 20): RefObject<T | null> {
  const ref = useRef<T | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const move = (e: MouseEvent) => {
      const r = el.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width - 0.5;
      const y = (e.clientY - r.top) / r.height - 0.5;
      el.style.transform = `rotateY(${-14 + x * maxDeg}deg) rotateX(${4 - y * maxDeg * 0.7}deg)`;
    };
    const leave = () => { el.style.transform = ''; };
    el.addEventListener('mousemove', move);
    el.addEventListener('mouseleave', leave);
    return () => {
      el.removeEventListener('mousemove', move);
      el.removeEventListener('mouseleave', leave);
    };
  }, [maxDeg]);
  return ref;
}
