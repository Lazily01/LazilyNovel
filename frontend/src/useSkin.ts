import { useEffect, useLayoutEffect, useState, useCallback, useRef } from 'react';
import { LS_KEYS, lsGetString, lsSetString } from './lib/persist';

export type Skin = 'light' | 'sepia' | 'dark';

export const SKIN_OPTIONS: { value: Skin; label: string; preview: string }[] = [
  { value: 'light', label: '原稿纸', preview: '#f6f2e9' },
  { value: 'sepia', label: '羊皮纸', preview: '#eadfc3' },
  { value: 'dark', label: '夜读黑', preview: '#1a1712' },
];

function readSkin(): Skin {
  const v = lsGetString(LS_KEYS.skin);
  return v === 'sepia' || v === 'dark' ? v : 'light';
}

function applySkin(skin: Skin) {
  // 通过 root data-skin 属性切换全局 CSS 变量。
  document.documentElement.dataset.skin = skin;
  document.documentElement.style.colorScheme = skin === 'dark' ? 'dark' : 'light';
}

/** 写作页皮肤 hook：记住作者选择，但只在写作页生效。 */
export function useSkin(active: boolean): [Skin, (next: Skin) => void] {
  const transitionTimer = useRef<number | null>(null);
  const activeRef = useRef(active);
  activeRef.current = active;
  const [skin, setSkinState] = useState<Skin>(() => {
    const s = readSkin();
    applySkin(active ? s : 'light');
    return s;
  });

  const setSkin = useCallback((next: Skin) => {
    document.documentElement.classList.add('skin-transitioning');
    if (transitionTimer.current !== null) {
      window.clearTimeout(transitionTimer.current);
    }
    transitionTimer.current = window.setTimeout(() => {
      document.documentElement.classList.remove('skin-transitioning');
      transitionTimer.current = null;
    }, 280);

    lsSetString(LS_KEYS.skin, next);
    applySkin(activeRef.current ? next : 'light');
    setSkinState(next);
  }, []);

  useLayoutEffect(() => {
    applySkin(active ? skin : 'light');
  }, [active, skin]);

  // 跨标签页同步
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === LS_KEYS.skin) {
        const next = readSkin();
        applySkin(activeRef.current ? next : 'light');
        setSkinState(next);
      }
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  useEffect(() => () => {
    if (transitionTimer.current !== null) {
      window.clearTimeout(transitionTimer.current);
      document.documentElement.classList.remove('skin-transitioning');
    }
  }, []);

  return [skin, setSkin];
}
