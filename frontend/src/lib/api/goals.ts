/** 写作目标 API。*/
import { request } from './client';

export interface WritingGoalData {
  daily_chars_target: number;
  enabled: boolean;
}

export function getGoals(): Promise<WritingGoalData> {
  return request('/api/goals');
}

export function setGoals(data: WritingGoalData): Promise<WritingGoalData> {
  return request('/api/goals', { method: 'PUT', body: data });
}
