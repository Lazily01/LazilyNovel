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
  signal?: AbortSignal;
  query?: Record<string, string | number | boolean | undefined | null>;
  timeoutMs?: number;
  skipAuth?: boolean;
  skipRefresh?: boolean;
  /** 覆盖 BASE 前缀（analysis 子系统用 /api/analysis，Tauri 用 sidecar 地址） */
  baseUrl?: string;
}

function buildUrl(path: string, query?: RequestOptions['query'], baseUrl?: string): string {
  const prefix = baseUrl ?? BASE;
  if (!query) return prefix + path;
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null) usp.set(k, String(v));
  }
  const qs = usp.toString();
  return prefix + path + (qs ? `?${qs}` : '');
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

  const timeoutSignal = AbortSignal.timeout(opts.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  const signal = opts.signal ? AbortSignal.any([opts.signal, timeoutSignal]) : timeoutSignal;

  return fetch(buildUrl(path, opts.query, opts.baseUrl), {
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

/**
 * 解析 SSE error 事件的 data，给出用户可读消息。
 * 后端 safe_sse 发 {"error": "...", "code": "..."} JSON；历史兼容纯文本。
 */
export function parseSseError(raw: string | undefined, fallback = '生成失败'): string {
  if (!raw) return fallback;
  try {
    const obj = JSON.parse(raw) as { error?: string; message?: string; code?: string };
    const msg = obj.error || obj.message || raw;
    return obj.code ? `[${obj.code}] ${msg}` : msg;
  } catch {
    return raw;
  }
}

export interface SseStreamOptions extends Omit<RequestOptions, 'method'> {
  method?: 'GET' | 'POST';
  onEvent?: (ev: SseEvent) => void;
  signal?: AbortSignal;
}

/** 断流重连的最大重试次数与退避（第 1 次等 1s，第 2 次等 2s） */
const SSE_MAX_RETRY = 2;

/**
 * 断流是否值得重试。
 * - 用户主动中止 / 连接超时：不重试（是预期行为）
 * - 4xx：请求本身有问题（未登录、欠费、参数错），重试只会重复报错和重复弹全局 toast
 */
function isRetriableSseError(err: unknown): boolean {
  const name = (err as Error | null)?.name;
  if (name === 'AbortError' || name === 'TimeoutError') return false;
  if (err instanceof ApiError && err.status >= 400 && err.status < 500) return false;
  return true;
}

/**
 * SSE 流（带保守重连）。
 *
 * 重连策略刻意保守：**只在本次调用还没吐出过任何事件时**才重连（最多 2 次，退避 1s/2s）。
 * 一旦已经收到过数据，断流就按原行为直接抛错——服务端不支持 Last-Event-ID 续传，
 * 重连等于从头再生成一遍，正文会重复拼接，宁可报错让用户重试。
 * 所以这里只兜「连上就掉/首字节前就断」这类纯连接抖动。
 */
export async function* streamSse(
  path: string,
  opts: SseStreamOptions = {},
): AsyncGenerator<SseEvent, void, undefined> {
  let received = false;
  for (let attempt = 0; ; attempt++) {
    try {
      for await (const ev of streamSseOnce(path, opts)) {
        received = true;
        yield ev;
      }
      return;
    } catch (err) {
      if (received || attempt >= SSE_MAX_RETRY || opts.signal?.aborted || !isRetriableSseError(err)) {
        throw err;
      }
      await new Promise((r) => setTimeout(r, 1000 * (attempt + 1)));
    }
  }
}

/** 单次 SSE 连接：建连 → 读流 → 按事件边界切块 yield（重连逻辑在 streamSse 里）。 */
async function* streamSseOnce(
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

  // SSE 连接建立超时：5 分钟。连接建立后不再受绝对超时限制
  // （漫画生成/长续写可远超 5 分钟），用户 signal 全程可中止流。
  const connectTimeoutMs = opts.timeoutMs ?? 300_000;
  const controller = new AbortController();
  const onUserAbort = () => controller.abort();
  const timer = setTimeout(() => controller.abort(), connectTimeoutMs);
  if (opts.signal?.aborted) controller.abort();
  else opts.signal?.addEventListener('abort', onUserAbort, { once: true });

  // 外层 try/finally：无论 fetch 失败 / 流中断 / 正常结束，都清理
  // 定时器和用户 signal 监听（避免 fetch 抛错路径下监听器泄漏）。
  try {
    let res: Response;
    try {
      res = await fetch(buildUrl(path, opts.query, opts.baseUrl), {
        method: opts.method ?? 'POST',
        headers,
        body,
        signal: controller.signal,
      });
    } finally {
      // 连接已建立：清除绝对超时定时器（用户 signal 的 abort 监听保留到流结束）
      clearTimeout(timer);
    }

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
  } finally {
    opts.signal?.removeEventListener('abort', onUserAbort);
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
