/** 生成任务账本（长耗时 LLM 生成的可视化：Feed 轮询渲染）。 */
import { request } from './client';

export type GenerationJobKind = 'plan_novel' | 'plan_script' | 'materials';
export type GenerationJobStatus = 'running' | 'succeeded' | 'failed' | 'cancelled';

export interface GenerationJob {
  id: number;
  kind: GenerationJobKind;
  title: string;
  status: GenerationJobStatus;
  chars: number;
  error?: string | null;
  created_at: string;
}

export function listGenerationJobs(limit = 20): Promise<GenerationJob[]> {
  return request<GenerationJob[]>('/api/generation-jobs', { query: { limit } });
}

export function getGenerationJob(jobId: number): Promise<GenerationJob> {
  return request<GenerationJob>(`/api/generation-jobs/${jobId}`);
}
