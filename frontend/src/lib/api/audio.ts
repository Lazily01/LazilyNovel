/** TTS / 有声书 API。*/
import { request, requestRaw } from './client';

export interface TTSVoice {
  id: string;
  name: string;
  gender: string;
  language: string;
}

export function getVoices(engine: string = 'edge'): Promise<{ voices: TTSVoice[]; engine: string }> {
  return request('/api/tts/voices', { query: { engine } });
}

/** 试听单段 TTS，返回 mp3 Blob URL（调用方负责 revoke）。*/
export async function previewTTS(text: string, voice: string, engine: string = 'edge'): Promise<string> {
  const res = await requestRaw('/api/tts/preview', {
    method: 'POST',
    body: { text, voice, engine },
    timeoutMs: 30_000,
  });
  if (!res.ok) throw new Error(`试听失败 HTTP ${res.status}`);
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export interface AudiobookTaskResponse {
  task_id: string;
  status: 'pending' | 'processing' | 'completed' | 'failed';
  message: string;
  audio_url: string | null;
}

export function startAudiobook(
  storyId: number,
  payload: {
    chapter_ids: number[];
    engine?: string;
    voice_map?: Record<string, string>;
    narrator_voice?: string;
  },
): Promise<AudiobookTaskResponse> {
  return request(`/api/stories/${storyId}/audiobook`, {
    method: 'POST',
    body: payload,
    timeoutMs: 30_000,
  });
}

export function getAudiobookStatus(storyId: number, taskId: string): Promise<AudiobookTaskResponse> {
  return request(`/api/stories/${storyId}/audiobook/${taskId}`);
}
