/** 走向预测 / 角色推演 / 角色访谈 / 角色丰富 / Agent 对话。*/
import { request } from './client';

export interface CharacterProfile {
  name: string;
  role_type: string;
  personality: string;
  motivation: string;
  behavior_tendency: string;
  current_state: string;
  relationships: { target: string; type: string }[];
  unsolved_foreshadowing: string[];
}

export interface WorldSnapshot {
  characters: CharacterProfile[];
  recent_events: string[];
  unsolved_foreshadowing: string[];
  conflicts: string[];
  tone_and_pacing: string;
}

export interface PredictionBranch {
  title: string;
  probability: string;
  storyline: string;
  character_decisions: { character: string; decision: string; reason: string }[];
  climax_point: string;
  foreshadowing_resolution: string[];
}

export interface PredictionResult {
  world_snapshot: WorldSnapshot | null;
  branches: PredictionBranch[];
  analysis_summary: string;
  writing_suggestions: string[];
  react_trace?: unknown[];
  mode?: 'fast' | 'deep';
  story_state_summary?: string;
}

export interface SimulationRound {
  round_number: number;
  situation: string;
  character_simulations: {
    character_name: string;
    decision: string;
    reasoning: string;
    emotional_state: string;
    next_action: string;
    dialogue_preview: string;
  }[];
  outcome: string;
}

export interface SimulationResult {
  scenario: string;
  rounds: SimulationRound[];
  climax: string;
  unresolved_tensions: string[];
}

export interface InterviewResult {
  character_name: string;
  question: string;
  answer: string;
}

export interface EnrichedProfile {
  name: string;
  role_type: string;
  personality: string;
  motivation: string;
  behavior_tendency: string;
  current_state: string;
  mbti: string;
  arc: string;
  relationships: { target_name: string; fact: string }[];
  unsolved_foreshadowing: string[];
  dialogue_style: string;
  key_quotes: string[];
}

// ─── 走向预测 ────────────────────────────────────────

export function predictStoryDirection(storyId: number, mode: 'fast' | 'deep' = 'fast'): Promise<PredictionResult> {
  return request(`/api/stories/${storyId}/predict`, { method: 'POST', body: { mode } });
}

// ─── 角色推演 ────────────────────────────────────────

export function simulateCharacters(storyId: number, scenario: string): Promise<SimulationResult> {
  return request(`/api/stories/${storyId}/simulate`, { method: 'POST', body: JSON.stringify({ scenario }) });
}

// ─── 角色访谈 ────────────────────────────────────────

export function interviewCharacter(
  storyId: number,
  characterName: string,
  question: string,
  chatHistory?: { role: string; content: string }[],
): Promise<InterviewResult> {
  return request(`/api/stories/${storyId}/interview`, {
    method: 'POST',
    body: { character_name: characterName, question, chat_history: chatHistory || [] },
  });
}

// ─── 角色档案二次丰富 ────────────────────────────────

export function enrichCharacter(storyId: number, characterName: string, roleType?: string): Promise<EnrichedProfile> {
  return request(`/api/stories/${storyId}/enrich-character`, {
    method: 'POST',
    body: { character_name: characterName, role_type: roleType || '' },
    timeoutMs: 60_000,
  });
}

export function batchEnrichCharacters(
  storyId: number,
  characters: { name: string; role_type?: string }[],
): Promise<{ profiles: EnrichedProfile[] }> {
  return request(`/api/stories/${storyId}/batch-enrich-characters`, {
    method: 'POST',
    body: { characters },
    timeoutMs: 120_000,
  });
}

// ─── ReACT Agent 对话 ──────────────────────────────

export function agentChat(
  storyId: number,
  message: string,
  chatHistory?: { role: string; content: string }[],
): Promise<{ response: string; sources: string }> {
  return request(`/api/stories/${storyId}/agent-chat`, {
    method: 'POST',
    body: { message, chat_history: chatHistory || [] },
    timeoutMs: 60_000,
  });
}
