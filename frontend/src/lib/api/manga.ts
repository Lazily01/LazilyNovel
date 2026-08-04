/** 漫画 / 分镜 API。*/
import { request, streamSse } from './client';

export interface ChatMessage {
  id: number;
  chapter_id: number;
  role: string;
  content: string;
  created_at: string;
}

export interface MangaImage {
  id: number;
  chapter_id: number;
  image_number: number;
  image_path: string;
  prompt: string | null;
  created_at: string;
}

export interface MangaProgress {
  event: string;
  data: Record<string, unknown>;
}

// 分镜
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

// 漫画生成 SSE
export async function* generateMangaStream(
  chapterId: number,
  signal?: AbortSignal,
  options?: { quality?: 'low' | 'medium' | 'high' | 'auto' },
) {
  for await (const ev of streamSse(`/api/chapters/${chapterId}/generate-manga-stream`, {
    method: 'POST',
    signal,
    query: options?.quality ? { quality: options.quality } : undefined,
  })) {
    yield ev;
  }
}

// 单张重绘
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
  options?: { quality?: 'low' | 'medium' | 'high' | 'auto' },
): Promise<RegeneratedImage> {
  return request(`/api/chapters/${chapterId}/regenerate-image/${imageNumber}`, {
    method: 'POST',
    body: { prompt },
    query: options?.quality ? { quality: options.quality } : undefined,
    timeoutMs: 600_000,
  });
}
