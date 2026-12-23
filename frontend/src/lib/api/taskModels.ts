/** 任务模型路由 API：写作任务槽位 → LLM 端点。 */
import { request } from './client';

export type TaskReasoningEffort = 'off' | 'low' | 'medium' | 'high';

export interface TaskModel {
  task: string;
  label: string;
  endpoint_id: number | null; // null = 跟随激活端点
  reasoning_effort?: TaskReasoningEffort | null; // null = 自动
}

/** 全部任务槽位的路由配置 */
export function listTaskModels(): Promise<TaskModel[]> {
  return request('/api/users/me/task-models');
}

/** 为任务槽位指定端点与可选思考强度；endpoint_id=null 清除路由（跟随激活端点） */
export function setTaskModel(
  task: string,
  endpointId: number | null,
  reasoningEffort: TaskReasoningEffort | null = null,
): Promise<TaskModel> {
  return request('/api/users/me/task-models', {
    method: 'PUT',
    body: { task, endpoint_id: endpointId, reasoning_effort: reasoningEffort },
  });
}
