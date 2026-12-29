/** 剧本写作 API（后端 /api/scripts）。*/
import { request, streamSse } from './client';
import type { Story } from './stories';

export interface ScriptCreatePayload {
  title?: string;
  prompt: string;
  viewpoint?: string;
  audience?: string;
  platform?: string;
  genre?: string;
  episodes?: number;
  minutes_per_episode?: number;
  /** 改编模式：源长篇作品 id，骨架生成时注入原著原料 */
  source_story_id?: number | null;
}

export interface QualityGate {
  name: string;
  ok: boolean;
  detail: string;
}

export interface ScriptCreateResult {
  story: Story;
  outline: Record<string, unknown>;
}

/** 秒建剧本作品（不调 LLM），骨架五件套随后走 streamScriptOutline。 */
export function createScript(payload: ScriptCreatePayload): Promise<ScriptCreateResult> {
  return request('/api/scripts', { method: 'POST', body: payload });
}

export interface ScriptOutlineResult {
  outline: Record<string, unknown>;
  pending: boolean;
  passed: boolean;
  gates: QualityGate[];
  violations: QualityGate[];
  /** 骨架生成进度 0-100（任务中心进度条用） */
  progress: number;
  /** 服务重启杀掉骨架后台任务后，由启动回收器标记：任务区据此显示失败而非永远转圈 */
  failed?: boolean;
  error?: string | null;
}

export function getScriptOutline(storyId: number): Promise<ScriptOutlineResult> {
  return request(`/api/scripts/${storyId}/outline`);
}

export function validateScriptOutline(storyId: number): Promise<ScriptOutlineResult> {
  return request(`/api/scripts/${storyId}/validate`, { method: 'POST' });
}

export interface ScriptStreamEvent {
  event: string;
  data: unknown;
}

/** 流式生成骨架五件套：stage 进度 / delta 原文 / outline 成品 / gates 质量门 / error。 */
export async function* streamScriptOutline(storyId: number, signal?: AbortSignal, adjust = '') {
  for await (const ev of streamSse(`/api/scripts/${storyId}/outline/stream`, {
    body: { adjust },
    signal,
  })) {
    if (ev.event === 'gates') {
      yield { event: ev.event, data: JSON.parse(ev.data) } as ScriptStreamEvent;
    } else {
      yield ev as ScriptStreamEvent;
    }
  }
}
