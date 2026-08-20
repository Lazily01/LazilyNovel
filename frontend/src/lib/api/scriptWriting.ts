/** 剧本写作 API（后端 /api/scripts）。*/
import { request, streamSse } from './client';
import type { Story } from './stories';

export interface ScriptCreatePayload {
  title?: string;
  prompt: string;
  genre?: string;
  episodes?: number;
  minutes_per_episode?: number;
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
export async function* streamScriptOutline(storyId: number, signal?: AbortSignal) {
  for await (const ev of streamSse(`/api/scripts/${storyId}/outline/stream`, {
    body: {},
    signal,
  })) {
    yield ev as ScriptStreamEvent;
  }
}
