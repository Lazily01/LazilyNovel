import { useEffect, useState, useCallback } from 'react';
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
}

/** 全局皮肤 hook：读取、切换、持久化。 */
export function useSkin(): [Skin, (next: Skin) => void] {
  const [skin, setSkinState] = useState<Skin>(() => {
    const s = readSkin();
    applySkin(s);
    return s;
  });

  const setSkin = useCallback((next: Skin) => {
    lsSetString(LS_KEYS.skin, next);
    applySkin(next);
    setSkinState(next);
  }, []);

  // 跨标签页同步
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === LS_KEYS.skin) {
        const next = readSkin();
        applySkin(next);
        setSkinState(next);
      }
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  return [skin, setSkin];
}
