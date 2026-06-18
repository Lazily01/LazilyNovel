import { useEffect, useState, useCallback } from 'react';

export type Skin = 'light' | 'sepia' | 'dark';

const STORAGE_KEY = 'lazilynovel.skin';

export const SKIN_OPTIONS: { value: Skin; label: string; preview: string }[] = [
  { value: 'light', label: '默认白', preview: '#ffffff' },
  { value: 'sepia', label: '羊皮纸', preview: '#f5ecd9' },
  { value: 'dark', label: '夜读黑', preview: '#1f1f24' },
];

function readSkin(): Skin {
  const v = localStorage.getItem(STORAGE_KEY);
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
    localStorage.setItem(STORAGE_KEY, next);
    applySkin(next);
    setSkinState(next);
  }, []);

  // 跨标签页同步
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === STORAGE_KEY) {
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
