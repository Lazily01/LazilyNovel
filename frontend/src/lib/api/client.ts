/**
 * 统一 HTTP 客户端
 * - 统一错误格式（后端 {error: {code, message, detail}} → 抛带 code 的 ApiError）
 * - 超时控制（AbortSignal.timeout）
 * - SSE 解析器
 */

const BASE = '';
const DEFAULT_TIMEOUT_MS = 60_000;

export class ApiError extends Error {
  status: number;
  code: string;
  detail: Record<string, unknown>;

  constructor(status: number, code: string, message: string, detail: Record<string, unknown> = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

type ApiErrorListener = (err: ApiError) => void;
const errorListeners = new Set<ApiErrorListener>();

export function subscribeApiError(fn: ApiErrorListener): () => void {
  errorListeners.add(fn);
  return () => errorListeners.delete(fn);
}

function emitGlobalError(err: ApiError): void {
  if (err.status === 401) {
    // 401：提示用户需要重新设置认证信息
    for (const fn of errorListeners) {
      try { fn(err); } catch { /* ignore */ }
    }
    return;
  }
  if (err.status === 429 || err.status === 503 || err.code === 'DB_UNAVAILABLE') {
    for (const fn of errorListeners) {
      try { fn(err); } catch { /* ignore */ }
    }
  }
}

interface RequestOptions extends Omit<RequestInit, 'body' | 'signal'> {
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  timeoutMs?: number;
  skipAuth?: boolean;
  skipRefresh?: boolean;
}

function buildUrl(path: string, query?: RequestOptions['query']): string {
  if (!query) return BASE + path;
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null) usp.set(k, String(v));
  }
  const qs = usp.toString();
  return BASE + path + (qs ? `?${qs}` : '');
}

async function parseError(res: Response): Promise<ApiError> {
  let code = 'HTTP_ERROR';
  let message = `HTTP ${res.status}`;
  let detail: Record<string, unknown> = {};
  try {
    const data = await res.json();
    if (data?.error && typeof data.error === 'object') {
      code = data.error.code || code;
      message = data.error.message || message;
      detail = data.error.detail || {};
    } else if (data?.detail) {
      message = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
    }
  } catch {
    try {
      message = (await res.text()) || message;
    } catch {
      // ignore
    }
  }
  const err = new ApiError(res.status, code, message, detail);
  emitGlobalError(err);
  return err;
}

async function rawRequest(path: string, opts: RequestOptions): Promise<Response> {
  const headers = new Headers(opts.headers);
  const isFormData = opts.body instanceof FormData;
  const isBlob = opts.body instanceof Blob || opts.body instanceof ArrayBuffer;
  if (opts.body !== undefined && !isFormData && !isBlob && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const body =
    opts.body === undefined
      ? undefined
      : isFormData || isBlob
        ? (opts.body as BodyInit)
        : typeof opts.body === 'string'
          ? opts.body
          : JSON.stringify(opts.body);

  const signal = AbortSignal.timeout(opts.timeoutMs ?? DEFAULT_TIMEOUT_MS);

  return fetch(buildUrl(path, opts.query), {
    ...opts,
    headers,
    body,
    signal,
  });
}

export async function request<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
  const res = await rawRequest(path, opts);
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('application/json')) {
    return (await res.json()) as T;
  }
  return (await res.text()) as unknown as T;
}

export async function requestRaw(path: string, opts: RequestOptions = {}): Promise<Response> {
  const res = await rawRequest(path, opts);
  if (!res.ok) throw await parseError(res);
  return res;
}

// ─── SSE 解析 ──────────────────────────────────────────
export interface SseEvent {
  event: string;
  data: string;
}

export interface SseStreamOptions extends Omit<RequestOptions, 'method'> {
  method?: 'GET' | 'POST';
  onEvent?: (ev: SseEvent) => void;
  signal?: AbortSignal;
}

export async function* streamSse(
  path: string,
  opts: SseStreamOptions = {},
): AsyncGenerator<SseEvent, void, undefined> {
  const headers = new Headers(opts.headers);
  const isFormData = opts.body instanceof FormData;
  if (opts.body !== undefined && !isFormData && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  headers.set('Accept', 'text/event-stream');

  const body =
    opts.body === undefined
      ? undefined
      : isFormData
        ? (opts.body as BodyInit)
        : typeof opts.body === 'string'
          ? opts.body
          : JSON.stringify(opts.body);

  // SSE 连接建立超时：5 分钟。流式响应建立后不会超时（靠 reader.read() 驱动）。
  // 用 AbortSignal.any 合并用户 signal 和超时 signal，任一触发都中止。
  const connectTimeoutMs = opts.timeoutMs ?? 300_000;
  const timeoutSignal = AbortSignal.timeout(connectTimeoutMs);
  const combinedSignal = opts.signal
    ? AbortSignal.any([opts.signal, timeoutSignal])
    : timeoutSignal;

  const res = await fetch(buildUrl(path, opts.query), {
    method: opts.method ?? 'POST',
    headers,
    body,
    signal: combinedSignal,
  });

  if (!res.ok || !res.body) {
    throw await parseError(res);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  // SSE 事件边界：规范允许 \n\n / \r\n\r\n / \r\r 三种。
  const findBoundary = (buf: string): { idx: number; len: number } | null => {
    let best: { idx: number; len: number } | null = null;
    for (const sep of ['\r\n\r\n', '\n\n', '\r\r']) {
      const idx = buf.indexOf(sep);
      if (idx === -1) continue;
      if (!best || idx < best.idx) best = { idx, len: sep.length };
    }
    return best;
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let bnd;
      while ((bnd = findBoundary(buffer)) !== null) {
        const chunk = buffer.slice(0, bnd.idx);
        buffer = buffer.slice(bnd.idx + bnd.len);
        const ev = parseSseChunk(chunk);
        if (ev) yield ev;
      }
    }
    if (buffer.trim()) {
      const ev = parseSseChunk(buffer);
      if (ev) yield ev;
    }
  } finally {
    reader.releaseLock();
  }
}

function parseSseChunk(chunk: string): SseEvent | null {
  let event = 'message';
  const dataLines: string[] = [];
  for (const line of chunk.split(/\r\n|\n|\r/)) {
    if (!line || line.startsWith(':')) continue;
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    const value = colon === -1 ? '' : line.slice(colon + 1).replace(/^ /, '');
    if (field === 'event') event = value;
    else if (field === 'data') dataLines.push(value);
  }
  if (dataLines.length === 0 && event === 'message') return null;
  return { event, data: dataLines.join('\n') };
}
