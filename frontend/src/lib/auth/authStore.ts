/**
 * 认证 Store（单用户模式，无需登录）。
 * 保留 user 信息从后端 /api/auth/me 拉取。
 */
import { create } from 'zustand';
import { fetchMe } from '../api/auth';

export interface AuthUser {
  id: number;
  username: string;
  email: string | null;
  nickname: string | null;
  avatar_url: string | null;
  role: 'admin' | 'user';
  status: 'active' | 'disabled';
  created_at: string;
  has_active_text_endpoint: boolean;
  has_active_image_endpoint: boolean;
}

interface AuthState {
  user: AuthUser | null;
  ready: boolean;
  hydrate: () => void;
  setUser: (user: AuthUser) => void;
}

export const authStore = create<AuthState>((set) => ({
  user: null,
  ready: false,

  hydrate: () => {
    fetchMe()
      .then((me) => set({ user: me, ready: true }))
      .catch(() => set({ ready: true }));
  },

  setUser: (user) => {
    set({ user });
  },
}));
