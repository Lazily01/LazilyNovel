/** 用户自助 API（单用户模式）。LLM 端点 CRUD 在 ./llmEndpoints.ts。 */
import type { AuthUser } from '../auth/authStore';
import { request } from './client';

export interface UpdateMePayload {
  nickname?: string;
  email?: string | null;
}

export function updateMe(payload: UpdateMePayload): Promise<AuthUser> {
  return request<AuthUser>('/api/users/me', { method: 'PUT', body: payload });
}
