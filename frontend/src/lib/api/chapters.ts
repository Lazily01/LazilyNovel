/** 章节 API。*/
import { request, streamSse } from './client';

export interface ChatMessage {
  id: number;
  chapter_id: number;
  role: string;
  content: string;
  created_at: string;
}

export interface Chapter {
  id: number;
  story_id: number;
  volume_id: number | null;
  chapter_number: number;
  title: string | null;
  novel_content: string | null;
  /**
   * 服务端口径的字数（剥 HTML 标签后的字符长度）。列表的两种模式都带它，所以
   * 任何要显示「N 字」「已写/空章」的地方一律读它，不要在本地再写一套正则——
   * 历史上前后端各有 N 套实现，同一章能显示成两个数。
   */
  word_count?: number;
  content_source?: 'chat' | 'import' | 'manual' | null;
  asset_group_id?: number | null;
  /**
   * 服务端正文版本（乐观锁令牌）。保存正文时回传，服务端发现不一致就 409，
   * 避免过期的一方无声顶掉刚写进去的新内容。
   */
  content_version?: number;
  created_at: string;
  messages: ChatMessage[];
}

/**
 * 章节列表。默认带正文——写作页编辑器正是从这里取 initialContent，不要随意关掉。
 * withContent=false 供「只要目录/只要章节数」的调用方用（如分析页只取 length），
 * 此时后端走列投影、novel_content 恒为 null。
 */
export function listChapters(
  storyId: number,
  opts: { withContent?: boolean } = {},
): Promise<Chapter[]> {
  return request(`/api/stories/${storyId}/chapters`, {
    query: opts.withContent === false ? { with_content: false } : undefined,
  });
}

export interface ChapterSearchResult {
  id: number;
  chapter_number: number;
  title: string;
  hit_count: number;
  snippets: string[];
}

/** 作品内章节搜索（写新章前搜旧章：角色/事件/设定的出处） */
export function searchChapters(storyId: number, q: string): Promise<{ results: ChapterSearchResult[] }> {
  return request(`/api/stories/${storyId}/search`, { query: { q } });
}

// ─── 查找替换 ────────────────────────────────────────

export type ReplaceMode = 'next' | 'all';

export interface ReplaceChapterResult {
  done: boolean;
  total_replaced: number;
  /** next 模式：被替换的章节与全书剩余命中数 */
  chapter_id?: number;
  chapter_number?: number;
  title?: string;
  remaining?: number;
  chapters: { chapter_id: number; chapter_number: number; replaced: number }[];
}

/** 作品章节查找替换：next=逐条替换第一处命中，all=一键全部替换 */
export function replaceInChapters(
  storyId: number,
  q: string,
  replacement: string,
  mode: ReplaceMode,
): Promise<ReplaceChapterResult> {
  return request(`/api/stories/${storyId}/replace`, {
    method: 'POST',
    body: { q, replacement, mode },
  });
}

export interface ChapterUsage {
  chapter_id: number;
  total_tokens: number;
  cost_estimate_cents: number;
  calls: number;
}

export function getChapterUsage(chapterId: number): Promise<ChapterUsage> {
  return request(`/chapters/${chapterId}/usage`);
}

export function getChapter(chapterId: number): Promise<Chapter> {
  return request(`/api/chapters/${chapterId}`);
}

export function createNextChapter(storyId: number, volumeId?: number): Promise<Chapter> {
  return request(`/api/stories/${storyId}/chapters`, {
    method: 'POST',
    query: volumeId ? { volume_id: volumeId } : undefined,
  });
}

export function deleteChapter(chapterId: number): Promise<{ ok: true }> {
  return request(`/api/chapters/${chapterId}`, { method: 'DELETE' });
}

export interface UpdateChapterMetaPayload {
  title?: string;
  volume_id?: number;
}

export function updateChapterMeta(chapterId: number, payload: UpdateChapterMetaPayload): Promise<Chapter> {
  return request(`/api/chapters/${chapterId}`, { method: 'PATCH', body: payload });
}

export interface SaveContentResult {
  ok: true;
  saved_at: string;
  /** 保存后的新版本号，调用方存下来给下一次 base_version 用。 */
  content_version?: number;
}

export function saveChapterContent(
  chapterId: number,
  novelContent: string,
  title?: string,
  options: { keepalive?: boolean; baseVersion?: number } = {},
): Promise<SaveContentResult> {
  return request(`/api/chapters/${chapterId}/content`, {
    method: 'PUT',
    body: {
      novel_content: novelContent,
      title,
      // 不带 baseVersion = 无条件覆盖（显式以本地为准 / 服务端没给过版本）
      base_version: options.baseVersion,
    },
    keepalive: options.keepalive,
  });
}

/** 保存章节正文（不更新标题）。updateChapterContent 是 saveChapterContent 的单参便捷形态。 */
export function updateChapterContent(
  chapterId: number,
  novelContent: string,
  options: { keepalive?: boolean; baseVersion?: number } = {},
): Promise<SaveContentResult> {
  return saveChapterContent(chapterId, novelContent, undefined, options);
}

/** 重排后的顺序投影：后端只回这三个字段（不回正文，见 ChapterOrderOut）。 */
export interface ChapterOrder {
  id: number;
  volume_id: number | null;
  chapter_number: number;
}

export function reorderChapters(
  storyId: number,
  items: { id: number; volume_id: number; chapter_number: number }[],
): Promise<ChapterOrder[]> {
  return request(`/api/stories/${storyId}/chapters/reorder`, { method: 'POST', body: items });
}

// 章节级角色
export interface ChapterCharacters {
  characters: string;
  source: 'chapter' | 'asset_group' | 'story' | 'none';
  group_id?: number;
  group_name?: string;
}

/** 角色来源（ChapterCharacters.source 的具名别名）。 */
export type CharacterSource = ChapterCharacters['source'];

export function getChapterCharacters(chapterId: number): Promise<ChapterCharacters> {
  return request(`/api/chapters/${chapterId}/characters`);
}

export function saveChapterCharacters(chapterId: number, text: string): Promise<{ ok: true }> {
  return request(`/api/chapters/${chapterId}/characters`, { method: 'PUT', body: { characters: text } });
}

export function resetChapterCharacters(chapterId: number): Promise<{ ok: true }> {
  return request(`/api/chapters/${chapterId}/characters`, { method: 'DELETE' });
}

// 颜色 / 图数
export type ColorMode = 'bw' | 'color';

export function getColorMode(chapterId: number): Promise<{ color_mode: ColorMode }> {
  return request(`/api/chapters/${chapterId}/color-mode`);
}

export function setColorMode(chapterId: number, mode: ColorMode): Promise<{ ok: true }> {
  return request(`/api/chapters/${chapterId}/color-mode`, { method: 'PUT', body: { color_mode: mode } });
}

export function getImageCount(chapterId: number): Promise<{ image_count: number }> {
  return request(`/api/chapters/${chapterId}/image-count`);
}

export function setImageCount(chapterId: number, count: number): Promise<{ ok: true }> {
  return request(`/api/chapters/${chapterId}/image-count`, { method: 'PUT', body: { image_count: count } });
}

// AI 流式接口
export type AiAssistAction = 'continue' | 'polish' | 'rewrite' | 'shorter' | 'longer';
/** 简短别名（历史上前端一直叫 AIAction）。 */
export type AIAction = AiAssistAction;

export async function* aiAssistStream(payload: {
  action: AiAssistAction;
  text: string;
  context?: string;
  story_id?: number;
  signal?: AbortSignal;
}) {
  const { signal, ...body } = payload;
  for await (const ev of streamSse('/api/ai/assist', {
    body,
    signal,
  })) {
    yield ev;
  }
}

export async function* aiInlineCompleteStream(payload: {
  before: string;
  after?: string;
  signal?: AbortSignal;
}) {
  const { signal, ...body } = payload;
  for await (const ev of streamSse('/api/ai/inline-complete', {
    body,
    signal,
  })) {
    yield ev;
  }
}

/** 通用多轮对话流式（写作页 AI 对话 Tab 用，不绑定章节） */
export interface AIChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

export async function* aiChatStream(payload: {
  messages: AIChatMessage[];
  chapter_context?: string;
  quote?: string;
  signal?: AbortSignal;
}) {
  const { signal, ...body } = payload;
  for await (const ev of streamSse('/api/ai/chat', {
    body,
    signal,
  })) {
    yield ev;
  }
}

export async function* chatStream(chapterId: number, content: string, signal?: AbortSignal) {
  for await (const ev of streamSse(`/api/chapters/${chapterId}/chat`, {
    body: { content },
    signal,
  })) {
    yield ev;
  }
}

export function generateNovel(chapterId: number): Promise<Chapter> {
  return request(`/api/chapters/${chapterId}/generate-novel`, { method: 'POST', timeoutMs: 600_000 });
}

export function importNovel(chapterId: number, content: string): Promise<Chapter> {
  return request(`/api/chapters/${chapterId}/import-novel`, { method: 'POST', body: { content } });
}

// ─── 版本历史 ────────────────────────────────────────

export interface Revision {
  id: number;
  word_count: number;
  created_at: string;
}

export interface RevisionDetail extends Revision {
  novel_content: string | null;
}

export function listChapterRevisions(chapterId: number): Promise<Revision[]> {
  return request(`/api/chapters/${chapterId}/revisions`);
}

export function getChapterRevision(chapterId: number, revisionId: number): Promise<RevisionDetail> {
  return request(`/api/chapters/${chapterId}/revisions/${revisionId}`);
}

export function restoreChapterRevision(
  chapterId: number,
  revisionId: number,
): Promise<{ ok: boolean; restored_from: number; content_version?: number }> {
  return request(`/api/chapters/${chapterId}/revisions/${revisionId}/restore`, { method: 'POST' });
}

// ─── AI 写作（大纲生成 / 逐章写 / 改稿）──────────────────
export interface GenOutlinePayload {
  prompt: string;
  genre: string;
  audience: string;
  length: string;
  style: string;
  protagonist: string;
  opening: string;
  title: string;
  viewpoint: string;
  word_count: number;
  adjust: string;
  previous_plan?: object;
  platform: string;
  golden_finger: string;
  reference_work: string;
  total_chapters: number;
  /** 写作包 id：让规划阶段也拿到完整规则与可核对参数。 */
  style_pack_id?: string;
  platform_pack_id?: string;
  /** 建书访谈已确定的四项素材：规划必须遵循，不得改写。 */
  interview?: Record<string, string>;
}

/** 从圣经+大纲生成创作材料（角色DNA档案+情绪节拍表），供向导预览确认 */
/** 生成创作材料（SSE）：progress(done/total/label) → done({dna, beats})，真实进度 */
export async function* genMaterialsStream(payload: {
  title: string;
  bible: object;
  style?: string;
  platform?: string;
  style_pack_id?: string;
  platform_pack_id?: string;
  outline: {
    volume: string;
    goal?: string;
    opponents?: string;
    cost?: string;
    climax?: string;
    next_entry?: string;
    chapters: { name: string; summary: string }[];
  }[];
  signal?: AbortSignal;
}): AsyncGenerator<{ event: string; data: string }> {
  const { signal, ...body } = payload;
  for await (const ev of streamSse('/api/ai/gen-materials', { body, signal })) {
    yield ev;
  }
}

export async function* genOutlineStream(payload: GenOutlinePayload & { signal?: AbortSignal }) {
  const { signal, ...body } = payload;
  for await (const ev of streamSse('/api/ai/gen-outline', { body, signal })) {
    yield ev;
  }
}

export async function* genChapterStream(payload: {
  title: string;
  style_note: string;
  outline_json: string;
  chapter_index: number;
  audience: string;
  genre: string;
  signal?: AbortSignal;
}) {
  const { signal, ...body } = payload;
  for await (const ev of streamSse('/api/ai/gen-chapter', { body, signal })) {
    yield ev;
  }
}

export async function* genReviseStream(payload: {
  title: string;
  content: string;
  instruction: string;
  history?: { role: string; content: string }[];
  signal?: AbortSignal;
}) {
  const { signal, ...body } = payload;
  for await (const ev of streamSse('/api/ai/gen-revise', { body, signal })) {
    yield ev;
  }
}

/** 向导确认后：按大纲创建真实作品（卷章结构 + 故事圣经落库），返回 story_id。 */
export function applyOutline(payload: {
  title: string;
  style_note: string;
  /** 文风包 id（/api/writing-packs 的 styles[].id）。传了才落成可核对参数。 */
  style_pack_id?: string;
  /** 平台包 id（platforms[].id）。 */
  platform_pack_id?: string;
  /** 叙事视角：'第一人称' | '第三人称' | 'first' | 'third'。 */
  perspective?: string;
  premise: string;
  genre: string;
  audience: string;
  length: string;
  outline: { volume: string; chapters: { name: string; summary: string }[] }[];
  bible?: object;
  /** 规划参数显式兜底；bible 里也有一份，但接口契约不依赖调用方记得。 */
  total_chapters?: number;
  word_count?: number;
  dna?: string;
  beats?: string;
  author_prompt?: string;
  /**
   * 建书来源的创作快照 id。一句话向导草稿与作品同事务标记为 created；
   * 市场候选草稿可能含多本书，不能作为单本书的幂等键，仅保留状态标记。
   * 不再依赖前端二次 PATCH（那条路要靠 localStorage 记住 id，丢了快照就永久卡 pending）。
   */
  draft_id?: number | null;
  /** 是否在建书同时由服务端后台连写前 N 章（0..5，0 = 仅建书）。 */
  auto_write_chapters?: number;
  /** 作者贴样章提取的自定义文风配方（随建书一并落入 story.style_constraint）。 */
  custom_style_constraint?: Record<string, unknown> | null;
}): Promise<{
  story_id: number;
  chapter_count: number;
  planning_status: 'pending' | 'completed' | 'failed';
  planning_task_id: string | null;
  batch_write_task_id?: string | null;
}> {
  return request('/api/ai/apply-outline', { method: 'POST', body: payload });
}
