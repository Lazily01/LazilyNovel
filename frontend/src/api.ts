/**
 * 兼容层 —— 旧组件继续 import 'api'，PR2 完成后可以渐进式删除。
 * 包含：1) 类型重命名 2) 旧返回值形态适配 3) 旧回调式 API 适配
 */
export type { AuthUser } from './lib/auth/authStore';

import {
  aiAssistStream as aiAssistStreamNew,
  aiChatStream as aiChatStreamNew,
  aiInlineCompleteStream as aiInlineCompleteStreamNew,
  chatStream as chatStreamNew,
  fetchAnnouncements,
  fetchDashboardStats,
  getChapterCharacters,
  listChapterRefs,
  saveChapterCharacters,
  uploadChapterRef,
  deleteChapterRef,
  getColorMode as getColorModeNew,
  setColorMode as setColorModeNew,
  getImageCount as getImageCountNew,
  setImageCount as setImageCountNew,
  exportStory as exportStoryNew,
  exportStoryMarkdown as exportStoryMarkdownNew,
  exportStoryTxt as exportStoryTxtNew,
  uploadStoryCover as uploadStoryCoverNew,
  saveChapterContent,
  type AiAssistAction,
  type AnnouncementsResponse,
  type ColorMode,
  type RefImagesResponse,
} from './lib/api';

// 把所有 *新* API 重新导出，但排除将被覆盖的同名（用 type-only re-export 不冲突）
export type {
  Story,
  StoryMeta,
  StoryPerspective,
  StoryAudience,
  StoryLength,
  CreateStoryPayload,
  Volume,
  Chapter,
  ChatMessage,
  ChapterCharacters,
  ColorMode,
  AiAssistAction,
  TrendPoint,
  DashboardStats,
  AnnouncementsResponse,
  RefImage,
  RefImagesResponse,
  AssetGroup,
  AssetGroupsResponse,
  AssetGroupSelectionResponse,
  UpdateChapterMetaPayload,
  SseEvent,
  LLMEndpoint,
  LLMEndpointKind,
  LLMProtocol,
  LLMEndpointCreatePayload,
  LLMEndpointPatchPayload,
  LLMTestResult,
  OutlineNode,
  OutlineResponse,
  DeviationResult,
  OutlineGenerateRequest,
  OutlineGenerateResponse,
  TimelineEvent,
  TimelineResponse,
  MindmapNode,
  MindmapResponse,
  AnalysisRequest,
} from './lib/api';

export {
  // 这些函数与旧名同名 / 不冲突，直接 re-export
  ApiError,
  request,
  requestRaw,
  streamSse,
  // 鉴权
  fetchMe,
  // 用户
  updateMe,
  // LLM 端点
  listLLMEndpoints,
  createLLMEndpoint,
  patchLLMEndpoint,
  deleteLLMEndpoint,
  activateLLMEndpoint,
  testLLMEndpoint,
  // 诊断
  runDiagnostics,
  type DiagnosticsCheck,
  type DiagnosticsResult,
  // 故事
  createStory,
  listStories,
  getStory,
  updateStory,
  deleteStory,
  getStoryCharacters,
  saveStoryCharacters,
  // 知识图谱
  listGraphEntities,
  searchStoryGraph,
  // 卷
  listVolumes,
  createVolume,
  updateVolume,
  deleteVolume,
  reorderVolumes,
  // 章节
  listChapters,
  getChapter,
  createNextChapter,
  deleteChapter,
  updateChapterMeta,
  saveChapterContent,
  reorderChapters,
  resetChapterCharacters,
  // 参考图
  listStoryRefs,
  uploadStoryRef,
  deleteStoryRef,
  listChapterRefs,
  uploadChapterRef,
  deleteChapterRef,
  listAssetGroups,
  createAssetGroup,
  updateAssetGroup,
  deleteAssetGroup,
  listAssetGroupRefs,
  uploadAssetGroupRef,
  deleteAssetGroupRef,
  getChapterAssetGroup,
  setChapterAssetGroup,
  // AI（generator 形式，新代码用）
  generateNovel,
  importNovel,
  // 公告
  fetchAnnouncements,
  fetchDashboardStats,
  importStoryPackage,
  // 大纲
  getOutline,
  saveOutline,
  checkDeviation,
  generateOutline,
  // 分析
  analyzeTimeline,
  analyzeMindmap,
} from './lib/api';

// ─── 类型别名 ───────────────────────────────────────
export type AIAction = AiAssistAction;
export type AnnouncementsPayload = AnnouncementsResponse;
export type RefSource = NonNullable<RefImagesResponse['source']>;
export type CharacterSource = 'chapter' | 'asset_group' | 'story' | 'none';

// ─── 函数别名（同形态） ──────────────────────────
export const getDashboardStats = fetchDashboardStats;
export const getAnnouncements = fetchAnnouncements;
export const getCharacters = getChapterCharacters;
export const saveCharacters = saveChapterCharacters;
export const getChapterRefImages = listChapterRefs;
export const addChapterRefImage = uploadChapterRef;
export const deleteChapterRefImage = deleteChapterRef;

// ─── 形态适配（解包返回值） ──────────────────────
export async function getColorMode(chapterId: number): Promise<ColorMode> {
  const r = await getColorModeNew(chapterId);
  return r.color_mode;
}
export const setColorMode = setColorModeNew;

export async function getImageCount(chapterId: number): Promise<number> {
  const r = await getImageCountNew(chapterId);
  return r.image_count;
}
export const setImageCount = setImageCountNew;

export async function uploadStoryCover(storyId: number, base64Image: string): Promise<string> {
  const r = await uploadStoryCoverNew(storyId, base64Image);
  return r.cover_image;
}

export async function exportStory(storyOrId: number | { id: number; title?: string }): Promise<void> {
  const id = typeof storyOrId === 'number' ? storyOrId : storyOrId.id;
  const blob = await exportStoryNew(id);
  const safeTitle =
    typeof storyOrId === 'object' && storyOrId.title
      ? storyOrId.title.replace(/[\\/:*?"<>|]/g, '_')
      : `story_${id}`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${safeTitle}_lazilynovel.zip`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // 延迟释放，避免部分浏览器下载尚未启动就撤销URL
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function exportStoryAsMarkdown(storyOrId: number | { id: number; title?: string }): Promise<void> {
  const id = typeof storyOrId === 'number' ? storyOrId : storyOrId.id;
  const blob = await exportStoryMarkdownNew(id);
  const safeTitle =
    typeof storyOrId === 'object' && storyOrId.title
      ? storyOrId.title.replace(/[\\/:*?"<>|]/g, '_')
      : `story_${id}`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${safeTitle}.md`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function exportStoryAsTxt(storyOrId: number | { id: number; title?: string }): Promise<void> {
  const id = typeof storyOrId === 'number' ? storyOrId : storyOrId.id;
  const blob = await exportStoryTxtNew(id);
  const safeTitle =
    typeof storyOrId === 'object' && storyOrId.title
      ? storyOrId.title.replace(/[\\/:*?"<>|]/g, '_')
      : `story_${id}`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${safeTitle}.txt`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function updateChapterContent(
  chapterId: number,
  novelContent: string,
  options: { keepalive?: boolean } = {},
): Promise<void> {
  await saveChapterContent(chapterId, novelContent, undefined, options);
}

// ─── 静态资源 URL 辅助 ────────────────────────
export function mangaImageUrl(imagePath: string | null | undefined): string {
  if (!imagePath) return '';
  if (imagePath.startsWith('http')) return imagePath;
  if (imagePath.startsWith('/static/')) return imagePath;
  let rel = imagePath.replace(/^\/+/, '');
  if (rel.startsWith('manga_outputs/')) rel = rel.slice('manga_outputs/'.length);
  return `/static/manga/${rel}`;
}

export function mangaThumbUrl(
  imagePath: string | null | undefined,
  width: number,
  bust?: number | string,
): string | null {
  if (!imagePath) return null;
  let rel = imagePath;
  if (rel.startsWith('manga_outputs/')) rel = rel.slice('manga_outputs/'.length);
  rel = rel.replace(/^\/+/, '');
  const bustParam = bust ? `&v=${encodeURIComponent(String(bust))}` : '';
  return `/static/manga/_thumb/${rel}?w=${width}${bustParam}`;
}

// ─── 流式 API：旧回调式 ↔ 新 generator 适配 ──────────
export function chatStream(
  chapterId: number,
  content: string,
  onToken: (token: string) => void,
  onDone: (fullContent: string) => void,
  onError: (err: string) => void,
): AbortController {
  const ctrl = new AbortController();
  (async () => {
    try {
      let full = '';
      for await (const ev of chatStreamNew(chapterId, content, ctrl.signal)) {
        if (ev.event === 'token') {
          try {
            const data = JSON.parse(ev.data);
            const token = data.content || '';
            full += token;
            onToken(token);
          } catch {
            // ignore
          }
        } else if (ev.event === 'done') {
          try {
            const data = JSON.parse(ev.data);
            onDone(data.content || full);
          } catch {
            onDone(full);
          }
          return;
        } else if (ev.event === 'error') {
          try {
            const data = JSON.parse(ev.data);
            onError(data.error || '请求失败');
          } catch {
            onError(ev.data);
          }
          return;
        }
      }
    } catch (err) {
      if (ctrl.signal.aborted) return;
      onError(err instanceof Error ? err.message : String(err));
    }
  })();
  return ctrl;
}

export function streamAIAssist(
  payload: {
    action: AIAction;
    text: string;
    context?: string;
    onDelta: (delta: string) => void;
    onDone: () => void;
    onError: (err: string) => void;
  },
): AbortController {
  const ctrl = new AbortController();
  const { action, text, context, onDelta, onDone, onError } = payload;
  const parseError = (raw: string): string => {
    try {
      const obj = JSON.parse(raw);
      return obj.error || obj.message || raw;
    } catch {
      return raw;
    }
  };
  (async () => {
    try {
      for await (const ev of aiAssistStreamNew({ action, text, context, signal: ctrl.signal })) {
        if (ev.event === 'delta') onDelta(ev.data);
        else if (ev.event === 'done') {
          onDone();
          return;
        } else if (ev.event === 'error') {
          onError(parseError(ev.data));
          return;
        }
      }
      onDone();
    } catch (err) {
      if (ctrl.signal.aborted) return;
      // 超时错误给友好提示
      const errName = err instanceof DOMException ? err.name : '';
      if (errName === 'TimeoutError' || (err instanceof Error && err.message?.includes('timeout'))) {
        onError('AI 响应超时，请稍后重试');
      } else {
        onError(err instanceof Error ? err.message : String(err));
      }
    }
  })();
  return ctrl;
}

/** 通用多轮对话流式（写作页 AI 对话 Tab 用）。
 *
 * 与 streamAIAssist 的区别：assist 是文本变换（润色/扩写/重写），
 * chat 是自然多轮对话——不会把用户输入原样吐回来。
 */
export interface AIChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

export function streamAIChat(
  payload: {
    messages: AIChatMessage[];
    chapter_context?: string;
    quote?: string;
    onDelta: (delta: string) => void;
    onDone: () => void;
    onError: (err: string) => void;
  },
): AbortController {
  const ctrl = new AbortController();
  const { messages, chapter_context, quote, onDelta, onDone, onError } = payload;
  const parseError = (raw: string): string => {
    try {
      const obj = JSON.parse(raw);
      return obj.error || obj.message || raw;
    } catch {
      return raw;
    }
  };
  (async () => {
    try {
      for await (const ev of aiChatStreamNew({ messages, chapter_context, quote, signal: ctrl.signal })) {
        if (ev.event === 'delta') onDelta(ev.data);
        else if (ev.event === 'done') {
          onDone();
          return;
        } else if (ev.event === 'error') {
          onError(parseError(ev.data));
          return;
        }
      }
      onDone();
    } catch (err) {
      if (ctrl.signal.aborted) return;
      const errName = err instanceof DOMException ? err.name : '';
      if (errName === 'TimeoutError' || (err instanceof Error && err.message?.includes('timeout'))) {
        onError('AI 响应超时，请稍后重试');
      } else {
        onError(err instanceof Error ? err.message : String(err));
      }
    }
  })();
  return ctrl;
}

export function streamInlineComplete(
  payload: {
    before: string;
    after?: string;
    onDelta: (delta: string) => void;
    onDone: () => void;
    onError: (err: string) => void;
  },
): AbortController {
  const ctrl = new AbortController();
  const { before, after, onDelta, onDone, onError } = payload;
  const parseError = (raw: string): string => {
    try {
      const obj = JSON.parse(raw);
      // 后端 SSE error 事件携带 code（如 MISSING_API_KEY），拼进消息供调用方识别
      const msg = obj.error || obj.message || raw;
      return obj.code ? `[${obj.code}] ${msg}` : msg;
    } catch {
      return raw;
    }
  };
  (async () => {
    try {
      for await (const ev of aiInlineCompleteStreamNew({ before, after, signal: ctrl.signal })) {
        if (ev.event === 'delta') onDelta(ev.data);
        else if (ev.event === 'done') {
          onDone();
          return;
        } else if (ev.event === 'error') {
          onError(parseError(ev.data));
          return;
        }
      }
      onDone();
    } catch (err) {
      if (ctrl.signal.aborted) return;
      const errName = err instanceof DOMException ? err.name : '';
      if (errName === 'TimeoutError' || (err instanceof Error && err.message?.includes('timeout'))) {
        onError('AI 补全超时，请稍后重试');
      } else {
        onError(err instanceof Error ? err.message : String(err));
      }
    }
  })();
  return ctrl;
}

export const DEEPSEEK_USAGE_URL = 'https://platform.deepseek.com/usage';
export const QWEN_CONSOLE_URL = 'https://bailian.console.aliyun.com/';
export const IMAGE2_CONSOLE_URL = 'https://api.duojie.games/console/token';
