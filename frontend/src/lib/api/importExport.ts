/** 导入导出 / 小说拆书。*/
import { request, requestRaw } from './client';
import type { Story } from './stories';

export interface ImportProgress {
  loaded: number;
  total: number;
  percent: number;
  message: string;
}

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

// ─── 导出 ────────────────────────────────────────────
// 底层：取导出 Blob。下载触发版（exportStory 等）在下方。

export async function fetchStoryExportBlob(id: number): Promise<Blob> {
  const res = await requestRaw(`/api/stories/${id}/export`, { method: 'GET' });
  return res.blob();
}

export async function fetchStoryMarkdownBlob(id: number): Promise<Blob> {
  const res = await requestRaw(`/api/stories/${id}/export/markdown`, { method: 'GET' });
  return res.blob();
}

export async function fetchStoryTxtBlob(id: number): Promise<Blob> {
  const res = await requestRaw(`/api/stories/${id}/export/txt`, { method: 'GET' });
  return res.blob();
}

type StoryLike = number | { id: number; title?: string };

function safeFileName(storyOrId: StoryLike): string {
  const id = typeof storyOrId === 'number' ? storyOrId : storyOrId.id;
  return typeof storyOrId === 'object' && storyOrId.title
    ? storyOrId.title.replace(/[\\/:*?"<>|]/g, '_')
    : `story_${id}`;
}

function triggerDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // 延迟释放，避免部分浏览器下载尚未启动就撤销URL
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** 导出故事为 zip 并触发浏览器下载。 */
export async function exportStory(storyOrId: StoryLike): Promise<void> {
  const blob = await fetchStoryExportBlob(typeof storyOrId === 'number' ? storyOrId : storyOrId.id);
  triggerDownload(blob, `${safeFileName(storyOrId)}_懒人写作.zip`);
}

/** 导出故事为 Markdown 并触发浏览器下载。 */
export async function exportStoryAsMarkdown(storyOrId: StoryLike): Promise<void> {
  const id = typeof storyOrId === 'number' ? storyOrId : storyOrId.id;
  const blob = await fetchStoryMarkdownBlob(id);
  triggerDownload(blob, `${safeFileName(storyOrId)}.md`);
}

/** 导出故事为纯文本并触发浏览器下载。 */
export async function exportStoryAsTxt(storyOrId: StoryLike): Promise<void> {
  const id = typeof storyOrId === 'number' ? storyOrId : storyOrId.id;
  const blob = await fetchStoryTxtBlob(id);
  triggerDownload(blob, `${safeFileName(storyOrId)}.txt`);
}

// ─── 导入 ────────────────────────────────────────────

export async function importStoryPackage(
  blob: Blob,
  onProgress?: (progress: ImportProgress) => void,
): Promise<Story> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/stories/import');
    xhr.timeout = 600_000;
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

export function importNovelText(payload: {
  text: string;
  title?: string;
  genre?: string;
  era?: string;
  description?: string;
  build_graph?: boolean;
  outline?: string;
  bible?: Record<string, unknown>;
}): Promise<ImportNovelResult> {
  return request('/api/stories/import-novel', { method: 'POST', body: payload, timeoutMs: 120_000 });
}

export function importNovelFile(
  file: File,
  payload: {
    title?: string;
    genre?: string;
    era?: string;
    description?: string;
    build_graph?: boolean;
    outline?: string;
    bible?: Record<string, unknown>;
  },
): Promise<ImportNovelResult> {
  const form = new FormData();
  form.append('file', file);
  if (payload.title) form.append('title', payload.title);
  if (payload.genre) form.append('genre', payload.genre);
  if (payload.era) form.append('era', payload.era);
  if (payload.description) form.append('description', payload.description);
  if (payload.build_graph) form.append('build_graph', 'true');
  if (payload.outline) form.append('outline', payload.outline);
  if (payload.bible) form.append('bible', JSON.stringify(payload.bible));
  return request('/api/stories/import-novel-file', { method: 'POST', body: form, timeoutMs: 180_000 });
}

export function reformatStoryChapters(
  storyId: number,
): Promise<{ ok: boolean; total: number; reformatted: number }> {
  return request(`/api/stories/${storyId}/reformat`, { method: 'POST', timeoutMs: 120_000 });
}
