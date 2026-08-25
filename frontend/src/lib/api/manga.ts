/** 漫画工坊 / 分镜 API。*/
import { request, streamSse } from './client';

export const ALLOWED_IMAGE_COUNTS = [4, 6, 8, 10, 12, 15, 20] as const;
export const DEFAULT_IMAGE_COUNT = 10;

export interface MangaImage {
  id: number;
  image_number: number;
  image_path: string;
  prompt: string | null;
}

/** 图片 URL：manga_outputs 相对路径 → /static/manga 静态挂载 */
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

// ─── 分镜 ─────────────────────────────────────
export function generateScenes(chapterId: number, signal?: AbortSignal): Promise<{ scenes?: string[]; cancelled?: boolean }> {
  return request(`/api/chapters/${chapterId}/generate-scenes`, {
    method: 'POST',
    timeoutMs: 300_000,
    signal,
  });
}

export function getScenes(chapterId: number): Promise<{ scenes: string[] }> {
  return request(`/api/chapters/${chapterId}/scenes`);
}

export function updateScenes(chapterId: number, scenes: string[]): Promise<{ ok: true }> {
  return request(`/api/chapters/${chapterId}/scenes`, { method: 'PUT', body: { scenes } });
}

// ─── 漫画生成 SSE ─────────────────────────────
// 事件：scenes / progress(current,total,prompt) / image(id,image_number,image_path,prompt) / done / error
export async function* generateMangaStream(chapterId: number, signal?: AbortSignal) {
  for await (const ev of streamSse(`/api/chapters/${chapterId}/generate-manga-stream`, {
    method: 'POST',
    signal,
  })) {
    yield ev;
  }
}

// ─── 单张重绘 ─────────────────────────────────
export interface RegeneratedImage {
  id: number;
  image_number: number;
  image_path: string;
  prompt: string;
}

export function regenerateImage(
  chapterId: number,
  imageNumber: number,
  prompt: string,
): Promise<RegeneratedImage> {
  return request(`/api/chapters/${chapterId}/regenerate-image/${imageNumber}`, {
    method: 'POST',
    body: { prompt },
    timeoutMs: 600_000,
  });
}
