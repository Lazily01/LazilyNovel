import { request } from './client';

export interface HealthItem {
  seed?: string;
  setup?: number | null;
  payoff?: number | null;
  level: 'red' | 'yellow' | 'green' | 'blue';
  label: string;
  name?: string;
  last_chapter?: number;
  gap?: number;
  number?: number;
  title?: string;
  chars?: number;
  target?: number;
}

export interface HealthReport {
  foreshadowing: HealthItem[];
  characters: HealthItem[];
  chapters: HealthItem[];
  gaps: number[];
  summary: {
    red: number;
    yellow: number;
    green: number;
    total: number;
    written: number;
    target_words: number;
  };
}

export function getHealthReport(storyId: number): Promise<HealthReport> {
  return request(`/api/stories/${storyId}/health`);
}
