/** LLM 端点（OpenAI 兼容）CRUD API。 */
import { request } from './client';

export type LLMEndpointKind = 'text' | 'image' | 'embedding';
export type LLMProtocol = 'openai';

export interface LLMEndpoint {
  service_id?: number | null;
  service_name?: string | null;
  id: number;
  kind: LLMEndpointKind;
  name: string;
  base_url: string;
  model: string;
  is_active: boolean;
  sort_order: number;
  api_key_masked: string;
  created_at: string;
  updated_at: string;
  extraction_mode: string;
  protocol: LLMProtocol;
  /** 该模型单次最大输出 tokens；null = 未配置（走后端全局兜底上限） */
  max_output_tokens: number | null;
  /** 探测出的模型能力（disable_thinking / thinking_enabled_ok / thinks_by_default /
   *  structured_output / list_models）。由 /probe 自动写入，不需要用户手填。 */
  capabilities: Record<string, unknown> | null;
}

export interface LLMEndpointCreatePayload {
  kind: LLMEndpointKind;
  name: string;
  base_url: string;
  model: string;
  api_key?: string;
  source_endpoint_id?: number;
  is_active?: boolean;
  extraction_mode?: string;
  protocol?: LLMProtocol;
  max_output_tokens?: number | null;
}

export interface LLMEndpointPatchPayload {
  name?: string;
  base_url?: string;
  model?: string;
  /** 空字符串 / 缺失 = 不修改 key（保护：清 key 请走 delete） */
  api_key?: string;
  extraction_mode?: string;
  protocol?: LLMProtocol;
  /** 0 = 清除配置（回退全局兜底上限）；缺失 = 不修改 */
  max_output_tokens?: number | null;
}

export interface LLMProbeResult {
  ok: boolean;
  capabilities: Record<string, unknown>;
  notes: string[];
  max_output_floor: number | null;
  max_output_ceiling: number | null;
  max_output_tokens: number | null;
  endpoint_id: number;
  model: string;
  name: string;
}

export interface LLMTestResult {
  ok: boolean;
  message: string;
  /** 模型是否支持 response_format json_schema（图谱构建高质量模式） */
  json_schema_supported?: boolean | null;
  /** 模型是否支持 reranker 参数 logprobs/top_logprobs/logit_bias（图谱检索重排序） */
  reranker_supported?: boolean | null;
  /** 测试通过但存在警告（如模型不支持 json_schema / reranker） */
  warning?: string | null;
}

export function listLLMEndpoints(kind?: LLMEndpointKind): Promise<LLMEndpoint[]> {
  return request<LLMEndpoint[]>('/api/users/me/llm-endpoints', {
    query: kind ? { kind } : undefined,
  });
}

export function createLLMEndpoint(payload: LLMEndpointCreatePayload): Promise<LLMEndpoint> {
  return request<LLMEndpoint>('/api/users/me/llm-endpoints', { method: 'POST', body: payload });
}

export function patchLLMEndpoint(id: number, payload: LLMEndpointPatchPayload): Promise<LLMEndpoint> {
  return request<LLMEndpoint>(`/api/users/me/llm-endpoints/${id}`, { method: 'PATCH', body: payload });
}

export function deleteLLMEndpoint(id: number): Promise<{ ok: true }> {
  return request(`/api/users/me/llm-endpoints/${id}`, { method: 'DELETE' });
}

export function activateLLMEndpoint(id: number): Promise<LLMEndpoint> {
  return request<LLMEndpoint>(`/api/users/me/llm-endpoints/${id}/activate`, { method: 'POST' });
}

export function testLLMEndpoint(id: number): Promise<LLMTestResult> {
  return request<LLMTestResult>(`/api/users/me/llm-endpoints/${id}/test`, {
    method: 'POST',
    timeoutMs: 150_000,
  });
}

/** 无需保存端点即可测试连接——传入表单数据直接测 */
export function testLLMEndpointInline(params: {
  kind: LLMEndpointKind;
  base_url: string;
  model: string;
  api_key?: string;
  endpoint_id?: number;
  service_id?: number;
  protocol?: LLMProtocol;
}): Promise<LLMTestResult> {
  return request<LLMTestResult>(`/api/users/me/llm-endpoints/test-connection`, {
    method: 'POST',
    body: params,
    timeoutMs: 150_000,
  });
}

/** 拉取服务商下的模型列表（GET /models），key 只走服务端 → 返回模型 id 数组 */
export function listModels(params: {
  base_url: string;
  api_key?: string;
  endpoint_id?: number;
  service_id?: number;
  protocol?: LLMProtocol;
}): Promise<{ ok: boolean; models: string[]; count: number; message?: string }> {
  return request(`/api/users/me/llm-endpoints/list-models`, {
    method: 'POST',
    body: params,
    timeoutMs: 25_000,
  });
}

// ─── 系统诊断 ────────────────────────────────────

export interface DiagnosticsCheck {
  name: string;
  ok: boolean;
  detail: string;
  latency_ms: number;
}

export interface DiagnosticsResult {
  checks: DiagnosticsCheck[];
  overall_ok: boolean;
}

export function runDiagnostics(): Promise<DiagnosticsResult> {
  return request<DiagnosticsResult>('/api/diagnostics', {
    method: 'POST',
    timeoutMs: 60_000,
  });
}

// ─── 思考模式(用户级) ───────────────────────────

export interface ThinkingMode {
  budget: number;
}

/** 当前思考模式预算(0=关闭思考)。 */
export function getThinkingMode(): Promise<ThinkingMode> {
  return request('/api/users/me/llm-endpoints/thinking-mode');
}

/** 设置思考模式预算:0/1024/2048/4096/8192/16384。 */
export function setThinkingMode(budget: number): Promise<ThinkingMode> {
  return request('/api/users/me/llm-endpoints/thinking-mode', { method: 'PUT', body: { budget } });
}

/** 探测该端点的模型能力（能否关思考 / 单次最大输出 / 结构化等级…）并写回 capabilities。
 *  成本：5 个微型请求，约 3~9 秒。 */
export function probeLLMEndpoint(id: number): Promise<LLMProbeResult> {
  return request<LLMProbeResult>(`/api/users/me/llm-endpoints/${id}/probe`, { method: 'POST' });
}

/** 更新该文本端点的专属避坑经验卡（写入 capabilities.writing_notes，换模型自动切换）。 */
export function updateEndpointWritingNotes(id: number, writingNotes: string): Promise<LLMEndpoint> {
  return request<LLMEndpoint>(`/api/users/me/llm-endpoints/${id}/writing-notes`, {
    method: 'PUT',
    body: { writing_notes: writingNotes },
  });
}
