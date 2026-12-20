/** 任务模型路由 API：写作任务槽位 → LLM 端点。 */
import { request } from './client';

export interface TaskModel {
  task: string;
  label: string;
  endpoint_id: number | null; // null = 跟随激活端点
}

/** 全部任务槽位的路由配置 */
export function listTaskModels(): Promise<TaskModel[]> {
  return request('/api/users/me/task-models');
}

/** 为任务槽位指定端点；endpoint_id=null 清除路由（跟随激活端点） */
export function setTaskModel(task: string, endpointId: number | null): Promise<TaskModel> {
  return request('/api/users/me/task-models', { method: 'PUT', body: { task, endpoint_id: endpointId } });
}
