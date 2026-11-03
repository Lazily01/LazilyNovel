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
 * finish 会加速吃完剩余缓冲，再允许上层把消息切到最终态。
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
  let finishing = false;
  let finishResolve: (() => void) | null = null;

  function resolveIfFinished() {
    if (!finishing || visible.length < target.length) return;
    const resolve = finishResolve;
    finishResolve = null;
    finishing = false;
    startedAt = null;
    lastTick = null;
    resolve?.();
  }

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
    if (visible.length >= target.length) {
      resolveIfFinished();
      return;
    }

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

    const backlog = target.length - visible.length;
    const nextCount = finishing
      ? Math.min(target.length, visible.length + Math.max(2, Math.min(6, Math.ceil(backlog / 30))))
      : nextRevealCount(visible.length, target.length, now - startedAt, deltaMs);
    visible = target.slice(0, nextCount);
    onRender(visible);

    if (visible.length < target.length) schedule();
    else resolveIfFinished();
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
      target = text;
      finishing = true;
      if (!target.startsWith(visible)) {
        visible = '';
        startedAt = null;
        lastTick = null;
        onRender('');
      }
      if (visible.length >= target.length) {
        onRender(target);
        finishing = false;
        return Promise.resolve();
      }
      return new Promise<void>((resolve) => {
        finishResolve = resolve;
        schedule();
      });
    },
    cancel() {
      if (raf !== null) cancelAnimationFrame(raf);
      raf = null;
      finishing = false;
      startedAt = null;
      lastTick = null;
      const resolve = finishResolve;
      finishResolve = null;
      resolve?.();
    },
  };
}
