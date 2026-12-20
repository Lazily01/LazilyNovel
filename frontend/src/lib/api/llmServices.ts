import { request } from './client';
import type { LLMEndpoint, LLMEndpointKind } from './llmEndpoints';
export interface LLMService {
  id: number; name: string; kind: LLMEndpointKind; base_url: string;
  has_api_key: boolean; revision: number; models: LLMEndpoint[];
}
export interface ServiceModelInput { id?: number; name: string; model: string }
export interface ServiceInput {
  name: string; kind: LLMEndpointKind; base_url: string; api_key?: string;
  revision: number; models: ServiceModelInput[];
}
export const listLLMServices = () => request<LLMService[]>('/api/users/me/llm-services');
export const getLLMServiceApiKey = (id: number) => request<{ api_key: string }>(`/api/users/me/llm-services/${id}/api-key`);
export const saveLLMService = (id: number | null, body: ServiceInput) => request<LLMService>(
  `/api/users/me/llm-services${id == null ? '' : `/${id}`}`, {method: id == null ? 'POST' : 'PUT', body});
export const deleteLLMService = (id: number, revision: number) => request(`/api/users/me/llm-services/${id}`, {method:'DELETE', query:{revision}});
