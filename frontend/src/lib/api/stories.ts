/** 故事 / 卷 API + 类型。*/
import { request, requestRaw, streamSse } from './client';

export type StoryPerspective = 'first' | 'third';
export type StoryAudience = 'female' | 'male' | 'all';
export type StoryLength = 'long' | 'short';

export interface StoryMeta {
  length_type?: StoryLength;
  perspective?: StoryPerspective;
  audience?: StoryAudience;
  genre?: string;
  plots?: string[];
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
  created_at: string;
}

export interface CreateStoryPayload extends StoryMeta {
  title?: string;
  description?: string;
}

export interface Volume {
  id: number;
  story_id: number;
  volume_number: number;
  title: string;
  created_at: string;
}

export function createStory(
  titleOrPayload: string | CreateStoryPayload = '未命名故事',
  description = '',
): Promise<Story> {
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

export function updateStory(id: number, payload: Partial<StoryMeta & { title: string; description: string }>): Promise<Story> {
  return request(`/api/stories/${id}`, { method: 'PUT', body: payload });
}

export function deleteStory(
  id: number,
): Promise<{ ok: boolean; deleted_story_id: number; cleaned_chapter_files: number }> {
  // 长篇小说章节多、文件多，删除耗时较长，放宽超时
  return request(`/api/stories/${id}`, { method: 'DELETE', timeoutMs: 120_000 });
}

export function uploadStoryCover(id: number, base64Image: string): Promise<{ cover_image: string }> {
  return request(`/api/stories/${id}/upload-cover`, {
    method: 'POST',
    body: { image: base64Image },
  });
}

// 故事级角色
export function getStoryCharacters(id: number): Promise<{ characters: string }> {
  return request(`/api/stories/${id}/characters`);
}

export function saveStoryCharacters(id: number, text: string): Promise<{ ok: true }> {
  return request(`/api/stories/${id}/characters`, { method: 'PUT', body: { characters: text } });
}

// 卷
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

// 仪表盘
export interface TrendPoint {
  date: string;
  chars: number;
}

export interface DashboardStats {
  total_chars: number;
  today_chars: number;
  streak_days: number;
  story_count: number;
  chapter_count: number;
  weekly_trend: TrendPoint[];
  heatmap: TrendPoint[];
  daily_goal: number;
  goal_progress: number;
}

export function fetchDashboardStats(): Promise<DashboardStats> {
  return request('/api/stats/dashboard');
}

// 公告（保留无鉴权版本）
export interface AnnouncementsResponse {
  notices: { id: number; title: string; summary: string; date: string; tag: string }[];
  tips: { id: number; title: string; date: string }[];
  changelog: { id: number; title: string; date: string }[];
}

export function fetchAnnouncements(): Promise<AnnouncementsResponse> {
  return request('/api/announcements');
}

// 导入导出
export async function exportStory(id: number): Promise<Blob> {
  const res = await requestRaw(`/api/stories/${id}/export`, { method: 'GET' });
  return res.blob();
}

export async function exportStoryMarkdown(id: number): Promise<Blob> {
  const res = await requestRaw(`/api/stories/${id}/export/markdown`, { method: 'GET' });
  return res.blob();
}

export async function exportStoryTxt(id: number): Promise<Blob> {
  const res = await requestRaw(`/api/stories/${id}/export/txt`, { method: 'GET' });
  return res.blob();
}

export interface ImportProgress {
  loaded: number;
  total: number;
  percent: number;
  message: string;
}

export async function importStoryPackage(
  blob: Blob,
  onProgress?: (progress: ImportProgress) => void,
): Promise<Story> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/stories/import');
    xhr.setRequestHeader('Content-Type', 'application/zip');
    if (onProgress) {
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          const percent = Math.round((e.loaded / e.total) * 100);
          onProgress({
            loaded: e.loaded,
            total: e.total,
            percent,
            message: percent < 100 ? `正在上传... ${percent}%` : '处理中...',
          });
        }
      };
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText));
        } catch (e) {
          reject(e);
        }
      } else {
        try {
          const err = JSON.parse(xhr.responseText);
          reject(new Error(err?.error?.message || err?.detail || `HTTP ${xhr.status}`));
        } catch {
          reject(new Error(`HTTP ${xhr.status}`));
        }
      }
    };
    xhr.onerror = () => reject(new Error('网络错误'));
    xhr.ontimeout = () => reject(new Error('上传超时'));
    xhr.send(blob);
  });
}

// ─── 走向预测 ──────────────────────────────────────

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
}

export function predictStoryDirection(storyId: number, mode: 'fast' | 'deep' = 'fast'): Promise<PredictionResult> {
  return request(`/api/stories/${storyId}/predict`, { method: 'POST', body: { mode } });
}

// ─── 知识图谱 ────────────────────────────────────────

export interface GraphBuildResult {
  story_id: number;
  chapters_ingested: number;
  total_entities: number;
  total_edges: number;
}

/** 构建图谱接口的即时响应（后台任务已启动，真正结果通过 task 轮询拿） */
export interface GraphBuildTaskStarted {
  task_id?: string | null;
  status?: string;
  message?: string;
}

export interface GraphCharacter {
  uuid: string;
  name: string;
  labels: string[];
  summary: string;
  attributes?: Record<string, string>;
}

export function buildStoryGraph(storyId: number, parallelBatch?: number): Promise<GraphBuildTaskStarted> {
  const query = parallelBatch ? `?parallel_batch=${parallelBatch}` : '';
  return request(`/api/stories/${storyId}/build-graph${query}`, { method: 'POST' });
}

/** 增量构建：只灌入指定章节到图谱 */
export function buildChapterGraph(storyId: number, chapterId: number, parallelBatch?: number): Promise<GraphBuildTaskStarted> {
  const query = parallelBatch ? `?parallel_batch=${parallelBatch}` : '';
  return request(`/api/stories/${storyId}/chapters/${chapterId}/build-graph${query}`, { method: 'POST' });
}

/** 按卷构建：灌入指定卷下的所有章节 */
export function buildVolumeGraph(storyId: number, volumeId: number, parallelBatch?: number): Promise<GraphBuildTaskStarted> {
  const query = parallelBatch ? `?parallel_batch=${parallelBatch}` : '';
  return request(`/api/stories/${storyId}/volumes/${volumeId}/build-graph${query}`, { method: 'POST' });
}

/** 查询该作品进行中的图谱构建任务（刷新/切页后恢复进度用） */
export function getActiveBuildTask(
  storyId: number,
): Promise<{ task_id?: string | null; progress?: number; message?: string; status?: string }> {
  return request(`/api/stories/${storyId}/build-graph-active`);
}

/** 图谱状态（轻量）：是否已构建 + 实体计数，给 UI 状态条用 */
export interface GraphStatus {
  built: boolean;
  character_count: number;
  foreshadowing_count: number;
  total_entities: number;
  /** 业务关系数（排除 MENTIONS 内部边） */
  edge_count: number;
  /** 已同步到图谱的章节号列表（第N章） */
  synced_chapter_numbers: number[];
}

export function getGraphStatus(storyId: number): Promise<GraphStatus> {
  return request(`/api/stories/${storyId}/graph-status`);
}

/** 图洞察：节点度数（中心性），供 G6 关系网络节点大小使用 */
export function getGraphInsight(
  storyId: number,
): Promise<{ degrees: Record<string, number>; top: { name: string; degree: number }[] }> {
  return request(`/api/stories/${storyId}/graph-insight`);
}

/** 两人之间的最短关系链（Cypher shortestPath） */
export function getGraphPath(
  storyId: number,
  source: string,
  target: string,
): Promise<{ found: boolean; path: string[]; edges: { type: string; fact: string }[] }> {
  const query = new URLSearchParams({ source, target });
  return request(`/api/stories/${storyId}/graph-path?${query.toString()}`);
}

/** 中断正在进行的图谱构建 */
export function cancelGraphBuild(storyId: number): Promise<{ ok: boolean }> {
  return request(`/api/stories/${storyId}/cancel-graph-build`, { method: 'POST' });
}

export function listGraphCharacters(storyId: number): Promise<{ characters: GraphCharacter[] }> {
  return request(`/api/stories/${storyId}/graph-characters`);
}

export function listGraphEntities(storyId: number): Promise<Record<string, GraphCharacter[]>> {
  return request(`/api/stories/${storyId}/entities`);
}

/** 图谱中的一条业务关系（排除 MENTIONS 内部边） */
export interface GraphRelationship {
  source: string;
  target: string;
  relation_type: string;
  fact: string;
  description?: string;
  source_type?: string;
  target_type?: string;
  mode?: 'direct' | 'cooccurrence';
  chapter_count?: number;
  /** 关系出处章节号（第N章） */
  chapters?: number[];
  /** 是否仍有效（Graphiti 检测到矛盾事实时会把旧边标失效） */
  is_valid?: boolean;
}

export function listGraphRelationships(
  storyId: number,
): Promise<{ relationships: GraphRelationship[]; total: number; source?: 'direct' | 'cooccurrence' | 'unavailable' }> {
  return request(`/api/stories/${storyId}/graph-relationships`);
}

/** 删除一条业务关系（作者校对修正错误关系） */
export function deleteGraphRelationship(
  storyId: number,
  params: { source: string; target: string; relation_type?: string; fact?: string },
): Promise<{ deleted: number; ok: boolean }> {
  const query = new URLSearchParams();
  query.set('source', params.source);
  query.set('target', params.target);
  if (params.relation_type) query.set('relation_type', params.relation_type);
  if (params.fact) query.set('fact', params.fact);
  return request(`/api/stories/${storyId}/graph-relationship?${query.toString()}`, {
    method: 'DELETE',
  });
}

export function searchStoryGraph(storyId: number, query: string): Promise<unknown> {
  return request(`/api/stories/${storyId}/graph-search`, {
    method: 'POST',
    body: JSON.stringify({ query }),
  });
}

// ─── 角色推演 ────────────────────────────────────────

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

export function simulateCharacters(storyId: number, scenario: string): Promise<SimulationResult> {
  return request(`/api/stories/${storyId}/simulate`, {
    method: 'POST',
    body: JSON.stringify({ scenario }),
  });
}

// ─── 角色访谈 ────────────────────────────────────────

export interface InterviewResult {
  character_name: string;
  question: string;
  answer: string;
}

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

// ─── 伏笔追踪 ────────────────────────────────────────

export function listForeshadowing(storyId: number): Promise<{ foreshadowing: GraphCharacter[] }> {
  return request(`/api/stories/${storyId}/foreshadowing`);
}

export interface ForeshadowingTransition {
  id: number;
  foreshadowing_uuid: string;
  summary: string;
  old_status: string;
  new_status: string;
  triggered_by: string;
  chapter_number: number | null;
  transition_reason: string;
  created_at: string;
}

export function listForeshadowingTransitions(storyId: number): Promise<{ transitions: ForeshadowingTransition[] }> {
  return request(`/api/stories/${storyId}/foreshadowing/transitions`);
}

export function updateForeshadowingStatus(
  storyId: number,
  foreshadowingUuid: string,
  status: string,
): Promise<{ ok: boolean; old_status?: string; new_status?: string }> {
  return request(`/api/stories/${storyId}/foreshadowing/${foreshadowingUuid}/status`, {
    method: 'PUT',
    body: { status },
  });
}

// ─── 小说拆书（导入txt） ────────────────────────────────

export interface ImportNovelResult {
  id: number;
  title: string;
  description?: string;
  cover_image?: string | null;
  created_at?: string;
  chapter_count: number;
  volume_count?: number;
  graph_building: boolean;
}

export function importNovelText(payload: {
  text: string;
  title?: string;
  genre?: string;
  era?: string;
  description?: string;
  build_graph?: boolean;
}): Promise<ImportNovelResult> {
  return request('/api/stories/import-novel', {
    method: 'POST',
    body: payload,
    timeoutMs: 120_000,
  });
}

/** 上传电子书文件导入（txt / epub / mobi / azw3），后端按格式结构拆章。 */
export function importNovelFile(
  file: File,
  payload: {
    title?: string;
    genre?: string;
    era?: string;
    description?: string;
    build_graph?: boolean;
  },
): Promise<ImportNovelResult> {
  const form = new FormData();
  form.append('file', file);
  if (payload.title) form.append('title', payload.title);
  if (payload.genre) form.append('genre', payload.genre);
  if (payload.era) form.append('era', payload.era);
  if (payload.description) form.append('description', payload.description);
  if (payload.build_graph) form.append('build_graph', 'true');
  return request('/api/stories/import-novel-file', {
    method: 'POST',
    body: form,
    timeoutMs: 180_000,
  });
}

/** 对已导入的小说重新排版（修复旧数据无分段问题，不消耗 token）。 */
export function reformatStoryChapters(
  storyId: number,
): Promise<{ ok: boolean; total: number; reformatted: number }> {
  return request(`/api/stories/${storyId}/reformat`, {
    method: 'POST',
    timeoutMs: 120_000,
  });
}

// ─── InsightForge 深度洞察检索 ────────────────────────

export interface InsightForgeResult {
  query: string;
  sub_queries: string[];
  all_facts: string[];
  all_entities: GraphCharacter[];
  total_facts: number;
  total_entities: number;
  total_relationships: number;
  text: string;
}

export function insightForge(storyId: number, query: string, context?: string): Promise<InsightForgeResult> {
  return request(`/api/stories/${storyId}/insight-forge`, {
    method: 'POST',
    body: { query, context: context || '' },
    timeoutMs: 60_000,
  });
}

// ─── Panorama 广度搜索 ────────────────────────────────

export function panoramaSearch(storyId: number, query: string): Promise<{
  nodes: GraphCharacter[];
  edges: { uuid: string; name: string; fact: string }[];
  total_nodes: number;
  total_edges: number;
  active_facts: string[];
}> {
  return request(`/api/stories/${storyId}/panorama-search`, {
    method: 'POST',
    body: { query },
    timeoutMs: 30_000,
  });
}

// ─── 角色档案二次丰富 ────────────────────────────────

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

export function enrichCharacter(storyId: number, characterName: string, roleType?: string): Promise<EnrichedProfile> {
  return request(`/api/stories/${storyId}/enrich-character`, {
    method: 'POST',
    body: { character_name: characterName, role_type: roleType || '' },
    timeoutMs: 60_000,
  });
}

export function batchEnrichCharacters(storyId: number, characters: { name: string; role_type?: string }[]): Promise<{ profiles: EnrichedProfile[] }> {
  return request(`/api/stories/${storyId}/batch-enrich-characters`, {
    method: 'POST',
    body: { characters },
    timeoutMs: 120_000,
  });
}

// ─── 异步任务查询 ──────────────────────────────────────

export interface AsyncTask {
  task_id: string;
  task_type: string;
  status: 'pending' | 'processing' | 'completed' | 'failed';
  progress: number;
  message: string;
  result?: Record<string, unknown>;
  error?: string;
  progress_detail?: Record<string, unknown>;
}

export function getTaskStatus(taskId: string): Promise<AsyncTask> {
  return request(`/api/tasks/${taskId}`);
}

// ─── 图谱重置 ──────────────────────────────────────

export function resetGraph(storyId: number): Promise<{ ok: boolean; message: string }> {
  return request(`/api/stories/${storyId}/reset-graph`, { method: 'POST' });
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

// ─── 实体详情 ──────────────────────────────────────

export interface EntityDetail {
  entity: GraphCharacter | null;
  relationships: {
    target_name: string;
    target_type?: string;
    relation_type?: string;
    fact: string;
    description?: string;
    mode?: 'direct' | 'cooccurrence';
  }[];
  events: { name: string; summary: string; chapter: string }[];
  total_relationships: number;
  total_events: number;
}

export function getEntityDetail(storyId: number, entityName: string): Promise<EntityDetail> {
  return request(`/api/stories/${storyId}/entity/${encodeURIComponent(entityName)}`);
}

// ─── 一致性检查（D1 杀手 demo） ────────────────────────
export interface ConsistencyFinding {
  sentence: string;
  issue: string;
  severity: 'high' | 'medium' | 'low';
  evidence?: string;
}

export interface ConsistencyResponse {
  findings: ConsistencyFinding[];
  chapter_id: number;
  chapter_title: string;
  has_world_state: boolean;
  can_check: boolean;
  skipped_reason?: string | null;
}

export function consistencyCheck(chapterId: number): Promise<ConsistencyResponse> {
  return request(`/api/chapters/${chapterId}/consistency-check`, { method: 'POST' });
}

// ─── 修稿建议 ──────────────────────────────────────
export interface RevisePayload {
  sentence: string;
  issue: string;
  context_before?: string;
  context_after?: string;
}

export interface ReviseResult {
  original: string;
  suggestion: string;
  explanation: string;
}

export function reviseSentence(chapterId: number, payload: RevisePayload): Promise<ReviseResult> {
  return request(`/api/chapters/${chapterId}/revise`, { method: 'POST', body: payload });
}

// ─── 文风约束 ──────────────────────────────────────
export interface StyleConstraint {
  tone?: string;
  pacing?: string;
  pov?: string;
  dialogue_style?: string;
  description_density?: string;
  sentence_rhythm?: string;
  taboos?: string[];
  [key: string]: unknown;
}

export function getStyleConstraint(storyId: number): Promise<{ constraint: StyleConstraint | null }> {
  return request(`/api/stories/${storyId}/style-constraint`);
}

export function setStyleConstraint(
  storyId: number,
  payload: { text?: string; constraint?: StyleConstraint },
): Promise<{ ok: boolean; constraint?: StyleConstraint; error?: string }> {
  return request(`/api/stories/${storyId}/style-constraint`, { method: 'PUT', body: payload, timeoutMs: 60_000 });
}

export function deleteStyleConstraint(storyId: number): Promise<{ ok: boolean }> {
  return request(`/api/stories/${storyId}/style-constraint`, { method: 'DELETE' });
}

// ─── 短剧剧本转换 ──────────────────────────────
export function convertScript(
  storyId: number,
  payload: { chapter_ids: number[]; style?: string; max_episodes?: number },
  onDelta: (delta: string) => void,
  onDone: () => void,
  onError: (err: string) => void,
): AbortController {
  const ctrl = new AbortController();
  (async () => {
    try {
      for await (const ev of streamSse(`/api/stories/${storyId}/convert-script`, {
        body: payload,
        signal: ctrl.signal,
      })) {
        if (ev.event === 'delta') {
          onDelta(ev.data);
        } else if (ev.event === 'done') {
          onDone();
          return;
        } else if (ev.event === 'error') {
          let msg = ev.data;
          try { msg = JSON.parse(ev.data)?.error || ev.data; } catch { /* keep raw */ }
          onError(msg);
          return;
        }
      }
      onDone();
    } catch (e) {
      if (!ctrl.signal.aborted) onError(e instanceof Error ? e.message : String(e));
    }
  })();
  return ctrl;
}

// ─── 分镜脚本导出 ──────────────────────────────
export interface StoryboardShot {
  scene: number;
  shot: number;
  scene_description: string;
  camera: string;
  action: string;
  dialogue: string;
  speaker: string;
  emotion: string;
  duration_sec: number;
  image_prompt: string;
  video_prompt: string;
  sfx: string;
}

export interface StoryboardResult {
  shots: StoryboardShot[];
  markdown: string;
  total_duration_sec: number;
}

export function generateStoryboardScript(
  chapterId: number,
  payload: { style?: string; shots_per_scene?: number },
): Promise<StoryboardResult> {
  return request(`/api/chapters/${chapterId}/storyboard-script`, {
    method: 'POST',
    body: payload,
    timeoutMs: 120_000,
  });
}

// ─── 分析结果持久化（右侧栏「最近分析结果」区） ──────────────────────
export type AnalysisType = 'consistency' | 'foreshadowing' | 'outline' | 'timeline' | 'mindmap' | 'graph';

export interface AnalysisResult {
  id: number;
  analysis_type: AnalysisType;
  chapter_id: number | null;
  chapter_title: string;
  summary: string;
  findings_count: number;
  created_at: string;
}

export function listAnalysisResults(
  storyId: number,
  limit = 20,
): Promise<{ results: AnalysisResult[] }> {
  return request(`/api/stories/${storyId}/analysis-results?limit=${limit}`);
}

export interface AnalysisResultDetail extends AnalysisResult {
  payload: unknown;
}

export function getAnalysisResult(
  storyId: number,
  resultId: number,
): Promise<AnalysisResultDetail> {
  return request(`/api/stories/${storyId}/analysis-results/${resultId}`);
}

export function saveAnalysisResult(
  storyId: number,
  payload: {
    analysis_type: AnalysisType;
    chapter_id?: number | null;
    summary?: string;
    payload?: unknown;
    findings_count?: number;
  },
): Promise<AnalysisResult> {
  return request(`/api/stories/${storyId}/analysis-results`, {
    method: 'POST',
    body: payload,
  });
}
