/** 故事 / 卷 API + 类型（门面模块）。
 *
 * 其余领域已拆到子模块，这里 re-export 保持向后兼容：
 *   graph.ts          - 知识图谱 / 伏笔 / 实体 / 任务
 *   dashboard.ts      - 仪表盘 / 公告
 *   importExport.ts   - 导入导出 / 小说拆书
 *   writingContext.ts - 开写状态卡 / 文风 / 剧本 / 分镜 / 分析结果
 */
import { request, streamSse } from './client';
import type { OutlineNode } from './outlines';

// ─── re-export 子模块 ──────────────────────────────
export type { OutlineNode };
export * from './graph';
export * from './dashboard';
export * from './importExport';
export * from './writingContext';
export type { GraphCharacter } from './types';

// ─── Story 类型 ────────────────────────────────────────

export type StoryPerspective = 'first' | 'third';
export type StoryAudience = 'female' | 'male' | 'all';
export type StoryLength = 'long' | 'medium' | 'short' | 'script';

export interface StoryMeta {
  length_type?: StoryLength;
  perspective?: StoryPerspective;
  audience?: StoryAudience;
  genre?: string;
  /**
   * 结构化大纲树。
   *
   * 注意：历史上这里存过「情节标签」字符串数组，现已统一为大纲树语义
   * （后端 parse_outline 会丢弃非节点项）。手工建书对话框选的情节标签
   * 会作为顶层节点落成大纲，不再以裸字符串写入。
   */
  plots?: OutlineNode[];
  moods?: string[];
  era?: string;
}

export interface Story extends StoryMeta {
  id: number;
  title: string;
  description?: string;
  cover_image?: string | null;
  ref_image?: string | null;
  has_character_profiles?: boolean;
  has_ref_image?: boolean;
  has_style_constraint?: boolean;
  /** 当前应用的风格层模板 id（prompt_templates） */
  style_template_id?: number | null;
  created_at: string;
  /** 非空 = 在回收站；书架默认不返回这类作品 */
  deleted_at?: string | null;
  /** 书架统计（serialize_story 计算）：章节数 / 总字数 / 最近更新时间 / 估算成本（分） */
  chapter_count?: number;
  total_words?: number;
  last_updated?: string;
  /** 估算 LLM 成本（人民币分，usage_logs 聚合；0=无记录） */
  cost_estimate_cents?: number;
}

export interface CreateStoryPayload extends Omit<StoryMeta, 'plots'> {
  title?: string;
  description?: string;
  plots?: Array<string | OutlineNode>;
  bible?: Record<string, string | unknown> | null;
  defer_planning?: boolean;
}

export interface CreationContract {
  contract_version?: number;
  contract_id?: string;
  profile_id?: string;
  full_story?: string;
  mainline?: Record<string, string>;
  characters?: {
    character_id?: string;
    role?: string;
    role_type?: string;
    name?: string;
    aliases?: string[];
    profile?: Record<string, string>;
    initial_state?: string;
    locked_fields?: string[];
    status?: string;
  }[];
  foreshadowing?: {
    foreshadow_id?: string;
    seed?: string;
    scope?: string;
    setup_chapter?: number | null;
    setup_chapter_id?: string;
    echo_chapters?: number[];
    echo_chapter_ids?: string[];
    payoff?: string;
    payoff_chapter?: number | null;
    payoff_chapter_id?: string;
    owner?: string;
    owner_character_id?: string;
    status?: string;
  }[];
  volumes?: {
    volume_id?: string;
    name?: string;
    chapters?: { chapter_id?: string; number?: number; name?: string; summary?: string; story?: string }[];
  }[];
  beats?: Record<string, unknown>[];
  budgets?: Record<string, number>;
}

export interface StoryBible {
  full_story?: string;
  premise?: string;
  mainline?: Record<string, string>;
  protagonist?: Record<string, unknown>;
  supporting_cast?: Record<string, unknown>[];
  emotion_agents?: Record<string, unknown>[];
  world_rules?: string[];
  foreshadowing_plan?: Record<string, unknown>[];
  creation_contract?: CreationContract;
  /** 建书访谈攒的故事圣经：主角 / 动机 / 核心冲突 / 开场钩子 */
  bible?: Record<string, string> | null;
  [key: string]: unknown;
}

// ─── Story CRUD ────────────────────────────────────────

export interface CreateStoryResult extends Story {
  /** 建书后自动排上的后台规划任务；前端用它展示进度 */
  planning_task_id?: string;
}

export function createStory(
  titleOrPayload: string | CreateStoryPayload = '未命名故事',
  description = '',
): Promise<CreateStoryResult> {
  const payload: CreateStoryPayload =
    typeof titleOrPayload === 'string'
      ? { title: titleOrPayload, description }
      : { title: '未命名故事', description: '', ...titleOrPayload };
  return request('/api/stories', { method: 'POST', body: payload });
}

export function listStories(): Promise<Story[]> {
  return request('/api/stories');
}

export function getStory(id: number): Promise<Story> {
  return request(`/api/stories/${id}`);
}

export function getStoryBible(id: number): Promise<{ bible: StoryBible; contract: CreationContract }> {
  return request(`/api/stories/${id}/story-bible`);
}

export function saveStoryBible(
  id: number,
  bible: StoryBible,
): Promise<{ ok: true; bible: StoryBible; contract: CreationContract }> {
  return request(`/api/stories/${id}/story-bible`, { method: 'PUT', body: { bible } });
}

export function updateStory(id: number, payload: Partial<StoryMeta & { title: string; description: string }>): Promise<Story> {
  return request(`/api/stories/${id}`, { method: 'PUT', body: payload });
}

// ─── 每章目标字数（单一事实源：故事圣经 word_count） ──

export function getChapterWordCount(storyId: number): Promise<{ word_count: number | null }> {
  return request(`/api/stories/${storyId}/chapter-word-count`);
}

export function updateChapterWordCount(storyId: number, wordCount: number): Promise<{ word_count: number }> {
  return request(`/api/stories/${storyId}/chapter-word-count`, {
    method: 'PUT',
    body: { word_count: wordCount },
  });
}

export function deleteStory(
  id: number,
): Promise<{ ok: boolean; deleted_story_id: number; cleaned_chapter_files: number; trashed?: boolean }> {
  return request(`/api/stories/${id}`, { method: 'DELETE', timeoutMs: 120_000 });
}

export function listTrashedStories(): Promise<Story[]> {
  return request('/api/stories/trash');
}

export function restoreStory(id: number): Promise<Story> {
  return request(`/api/stories/${id}/restore`, { method: 'POST' });
}

export function purgeStory(id: number): Promise<{ ok: boolean; deleted_story_id: number; cleaned_chapter_files: number }> {
  return request(`/api/stories/${id}/purge`, { method: 'DELETE', timeoutMs: 120_000 });
}

export function uploadStoryCover(id: number, base64Image: string): Promise<{ cover_image: string }> {
  return request(`/api/stories/${id}/upload-cover`, { method: 'POST', body: { image: base64Image } });
}

// ─── 故事级角色 ────────────────────────────────────────

export function getStoryCharacters(id: number): Promise<{ characters: string }> {
  return request(`/api/stories/${id}/characters`);
}

export function saveStoryCharacters(id: number, text: string): Promise<{ ok: true }> {
  return request(`/api/stories/${id}/characters`, { method: 'PUT', body: { characters: text } });
}

// ─── 卷 ────────────────────────────────────────────────

export interface Volume {
  id: number;
  story_id: number;
  volume_number: number;
  title: string;
  created_at: string;
}

export function listVolumes(storyId: number): Promise<Volume[]> {
  return request(`/api/stories/${storyId}/volumes`);
}

export function createVolume(storyId: number, title?: string): Promise<Volume> {
  return request(`/api/stories/${storyId}/volumes`, { method: 'POST', body: { title: title ?? null } });
}

export function updateVolume(volumeId: number, title: string): Promise<Volume> {
  return request(`/api/volumes/${volumeId}`, { method: 'PUT', body: { title } });
}

export function deleteVolume(volumeId: number): Promise<{ ok: true; moved_to_volume_id: number }> {
  return request(`/api/volumes/${volumeId}`, { method: 'DELETE' });
}

export function reorderVolumes(storyId: number, items: { id: number; volume_number: number }[]): Promise<Volume[]> {
  return request(`/api/stories/${storyId}/volumes/reorder`, { method: 'POST', body: items });
}

// ─── 建书访谈 ──────────────────────────────────────────
// 访谈发生在建书之前，后端不落库：每轮把完整 history 带上去，
// 落地时由前端把攒下的 bible 拼进 description 一起提交。

export interface InterviewOption {
  text: string;
  hint: string;
}

export interface InterviewTurnPayload {
  tags: {
    title?: string;
    description?: string;
    genre?: string;
    era?: string;
    plots?: string[];
    moods?: string[];
    length_type?: string;
    perspective?: string;
    audience?: string;
  };
  /** 之前所有轮次（含懒懒的回复），不含本轮 message */
  history: { role: 'user' | 'assistant'; content: string }[];
  message: string;
  stage: string;
  /** 已定下来的字段，回灌给模型防止重复追问 */
  settled: Record<string, string>;
}

export interface InterviewTurnResult {
  reply: string;
  options: InterviewOption[];
  stage: string;
  bible_patch: Record<string, string>;
  missing: string[];
  done: boolean;
}

export function interviewTurn(payload: InterviewTurnPayload): Promise<InterviewTurnResult> {
  return request('/api/stories/interview/turn', { method: 'POST', body: payload });
}

/** 流式访谈：reply 事件是逐步长出来的正文，done 事件带最终选项/补丁/缺项。 */
export function interviewTurnStream(
  payload: InterviewTurnPayload,
): AsyncGenerator<{ event: string; data: string }> {
  return streamSse('/api/stories/interview/stream', {
    body: payload,
    timeoutMs: 120_000,
  });
}
