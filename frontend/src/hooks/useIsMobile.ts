/**
 * 检测当前是否为移动/触屏设备。
 * 综合判断：触点数 + matchMedia coarse pointer + 视口宽度。
 * 旋转屏幕、缩放窗口、动态切换鼠标/触摸都会自动同步。
 */
import { useEffect, useState } from 'react';

const MOBILE_BREAKPOINT = 1024;

export function useIsMobile(): boolean {
  const read = () =>
    navigator.maxTouchPoints > 0 ||
    window.matchMedia('(any-pointer: coarse)').matches ||
    window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT}px)`).matches ||
    window.matchMedia('(pointer: coarse)').matches;

  const [isMobile, setIsMobile] = useState(read);

  useEffect(() => {
    const widthMq = window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT}px)`);
    const touchMq = window.matchMedia('(pointer: coarse)');
    const anyTouchMq = window.matchMedia('(any-pointer: coarse)');
    let frame = 0;
    const sync = () => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => setIsMobile(read()));
    };
    widthMq.addEventListener('change', sync);
    touchMq.addEventListener('change', sync);
    anyTouchMq.addEventListener('change', sync);
    window.addEventListener('orientationchange', sync);
    window.addEventListener('resize', sync);
    return () => {
      window.cancelAnimationFrame(frame);
      widthMq.removeEventListener('change', sync);
      touchMq.removeEventListener('change', sync);
      anyTouchMq.removeEventListener('change', sync);
      window.removeEventListener('orientationchange', sync);
      window.removeEventListener('resize', sync);
    };
  }, []);

  return isMobile;
}
