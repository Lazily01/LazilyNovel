const FIRST_REVEAL = 2;
const SLOW_PHASE_MS = 90;
const SLOW_CPS = 24;
const BASE_CPS = 80;
const MAX_EXTRA_CPS = 180;
const MIN_FRAME_MS = 15;

/** 首字先露 2 个，随后按积压量加速，追上真实 SSE 内容。 */
export function nextRevealCount(
  current: number,
  target: number,
  elapsedMs: number,
  deltaMs: number,
): number {
  if (current >= target) return target;
  if (current === 0) return Math.min(FIRST_REVEAL, target);

  const backlog = target - current;
  const charsPerSecond = elapsedMs < SLOW_PHASE_MS
    ? SLOW_CPS
    : BASE_CPS + Math.min(MAX_EXTRA_CPS, backlog * 2.4);
  const reveal = Math.max(1, Math.floor(charsPerSecond * Math.max(deltaMs, 16) / 1000));
  return Math.min(target, current + reveal);
}

export interface SmoothStreamRevealer {
  setTarget: (text: string) => void;
  finish: (text?: string) => Promise<void>;
  cancel: () => void;
}

/**
 * 数据层平滑器：SSE/轮询可以一次给一大段，界面仍按 2 字起步、连续追赶。
 * 完成时一次对齐服务端最终文本，后台标签页无动画帧时也能解锁。
 */
export function createSmoothStreamRevealer(
  onRender: (text: string) => void,
  initialText = '',
): SmoothStreamRevealer {
  let target = initialText;
  let visible = initialText;
  let raf: number | null = null;
  let startedAt: number | null = null;
  let lastTick: number | null = null;
  function schedule() {
    if (raf === null) raf = requestAnimationFrame(tick);
  }

  function tick(now: number) {
    raf = null;
    if (!target.startsWith(visible)) {
      visible = '';
      startedAt = null;
      lastTick = null;
      onRender('');
    }
    if (visible.length >= target.length) return;

    if (startedAt === null) {
      startedAt = now;
      lastTick = now;
    }
    const deltaMs = lastTick === null ? 16 : now - lastTick;
    if (deltaMs < MIN_FRAME_MS) {
      schedule();
      return;
    }
    lastTick = now;

    const nextCount = nextRevealCount(visible.length, target.length, now - startedAt, deltaMs);
    visible = target.slice(0, nextCount);
    onRender(visible);

    if (visible.length < target.length) schedule();
  }

  return {
    setTarget(text: string) {
      target = text;
      if (!target.startsWith(visible)) {
        visible = '';
        startedAt = null;
        lastTick = null;
        onRender('');
      }
      schedule();
    },
    finish(text = target) {
      if (raf !== null) cancelAnimationFrame(raf);
      raf = startedAt = lastTick = null;
      target = visible = text;
      onRender(text);
      return Promise.resolve();
    },
    cancel() {
      if (raf !== null) cancelAnimationFrame(raf);
      raf = startedAt = lastTick = null;
    },
  };
}
