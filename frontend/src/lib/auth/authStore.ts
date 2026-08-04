/**
 * 认证 Store（单用户模式，无需登录）。
 * 保留 user 信息从后端 /api/auth/me 拉取（异步填充，不阻塞首屏）。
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
  // 单用户模式不需要登录：首屏不阻塞，/me 数据异步到达后填充
  ready: true,

  hydrate: () => {
    fetchMe()
      .then((me) => set({ user: me }))
      .catch(() => {
        /* 后端不可用时保持匿名（本地单用户仍可用） */
      });
  },

  setUser: (user) => {
    set({ user });
  },
}));
