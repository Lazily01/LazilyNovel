/** 分阶段纯提示词写作技能 API（仅存纯文本指引，后端自动剥离任何脚本/工具声明）。 */
import { request } from './client';

export type SkillStage = 'planning' | 'drafting' | 'review' | 'refine';

export interface WritingSkill {
  id: string;
  name: string;
  description: string;
  stages: SkillStage[];
  content: string;
  enabled: boolean;
}

export interface ValidateSkillResponse {
  ok: boolean;
  id: string;
  name: string;
  description: string;
  stages: SkillStage[];
  content: string;
  enabled: boolean;
  stripped_fields: string[];
  truncated: boolean;
}

export interface StorySkillsResponse {
  story_id: number;
  valid_stages: SkillStage[];
  skills: WritingSkill[];
}

export const SKILL_STAGE_META: Record<SkillStage, { label: string; hint: string }> = {
  planning: { label: '规划', hint: '生成写前短细纲时注入' },
  drafting: { label: '起草', hint: '单次直出正文时注入（不改事实）' },
  review: { label: '审稿', hint: '举证审稿时补充核查项' },
  refine: { label: '修稿', hint: '生成单段/邻段 Diff 时注入' },
};

export function getStorySkills(storyId: number): Promise<StorySkillsResponse> {
  return request<StorySkillsResponse>(`/api/stories/${storyId}/skills`);
}

export function validatePromptSkill(
  storyId: number,
  payload: { markdown: string; name?: string; stages?: SkillStage[] },
): Promise<ValidateSkillResponse> {
  return request<ValidateSkillResponse>(`/api/stories/${storyId}/skills/validate`, {
    method: 'POST',
    body: payload,
  });
}

export function saveStorySkills(
  storyId: number,
  skills: WritingSkill[],
): Promise<{ ok: boolean; skills: WritingSkill[] }> {
  return request(`/api/stories/${storyId}/skills`, {
    method: 'PUT',
    body: { skills },
  });
}
