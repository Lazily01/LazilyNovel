/** 仪表盘 / 公告。*/
import { request } from './client';

export interface TrendPoint {
  date: string;
  chars: number;
}

export interface DashboardStats {
  total_chars: number;
  today_chars: number;
  streak_days: number;
  story_count: number;
  chapter_count: number;
  weekly_trend: TrendPoint[];
  heatmap: TrendPoint[];
  daily_goal: number;
  goal_progress: number;
}

export interface AnnouncementsResponse {
  notices: { id: number; title: string; summary: string; date: string; tag: string }[];
  tips: { id: number; title: string; date: string }[];
  changelog: { id: number; title: string; date: string }[];
}

export function fetchDashboardStats(): Promise<DashboardStats> {
  return request('/api/stats/dashboard');
}

export function fetchAnnouncements(): Promise<AnnouncementsResponse> {
  return request('/api/announcements');
}
