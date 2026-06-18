/** 鉴权 API（单用户模式）。*/
import type { AuthUser } from '../auth/authStore';
import { request } from './client';

export function fetchMe(): Promise<AuthUser> {
  return request<AuthUser>('/api/auth/me', { skipAuth: true });
}
