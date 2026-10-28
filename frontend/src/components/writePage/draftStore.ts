/**
 * 未保存正文的本地兜底草稿（localStorage）。
 *
 * 定位是"最后一道网"：只在保存请求可能失败或被中断时留下内容，服务器确认落库后立刻删除。
 * 因此正常使用时这里最多只留一个章节的条目，不会长期占用配额。
 *
 * 所有存取都吞掉异常：Safari 无痕模式访问 localStorage 会直接抛错，
 * 配额满时 setItem 也会抛——兜底手段绝不能反过来拖垮编辑和保存主流程。
 */
const PREFIX = 'novel:draft:';
/** 单章草稿上限：超过就不写（localStorage 总量约 5MB，宁可少一层兜底也不能写爆） */
const MAX_HTML_CHARS = 400_000;
const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_ENTRIES = 20;

export interface Draft {
  html: string;
  at: number;
  /** 写下这份草稿时的服务端版本；旧格式草稿没有此字段。 */
  baseVersion?: number;
}

function storage(): Storage | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

export function draftKey(chapterId: number): string {
  return `${PREFIX}${chapterId}`;
}

/** 写入兜底草稿。调用点在发起保存请求之前，确保请求被中断也有本地副本。 */
export function writeDraft(chapterId: number, html: string, baseVersion?: number): void {
  const store = storage();
  if (!store || !html || html.length > MAX_HTML_CHARS) return;
  const entry: Draft = { html, at: Date.now() };
  if (typeof baseVersion === 'number' && Number.isInteger(baseVersion) && baseVersion >= 0) entry.baseVersion = baseVersion;
  try {
    store.setItem(draftKey(chapterId), JSON.stringify(entry));
    prune(store, chapterId);
  } catch {
    /* 配额满或存储禁用：放弃兜底，不影响主流程 */
  }
}

export function readDraft(chapterId: number): Draft | null {
  const store = storage();
  if (!store) return null;
  try {
    const raw = store.getItem(draftKey(chapterId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<Draft>;
    if (typeof parsed?.html !== 'string' || typeof parsed?.at !== 'number') return null;
    if (Date.now() - parsed.at > MAX_AGE_MS) {
      store.removeItem(draftKey(chapterId));
      return null;
    }
    const draft: Draft = { html: parsed.html, at: parsed.at };
    if (typeof parsed.baseVersion === 'number' && Number.isInteger(parsed.baseVersion) && parsed.baseVersion >= 0) {
      draft.baseVersion = parsed.baseVersion;
    }
    return draft;
  } catch {
    return null;
  }
}

/** 自动保存只可清除已确认的内容；显式丢弃草稿时省略 expectedHtml。 */
export function clearDraft(chapterId: number, expectedHtml?: string): void {
  const store = storage();
  if (!store) return;
  try {
    if (expectedHtml !== undefined && readDraft(chapterId)?.html !== expectedHtml) return;
    store.removeItem(draftKey(chapterId));
  } catch {
    /* 忽略：删不掉最多留个过期条目，读的时候还有时效检查 */
  }
}

/** 清理过期条目，并把总数压到 MAX_ENTRIES 以内（保留最新的）。 */
function prune(store: Storage, keepChapterId: number): void {
  const keepKey = draftKey(keepChapterId);
  const others: { key: string; at: number }[] = [];
  // 先收集再删除：删的过程中 store.length / key(i) 会变
  for (let i = 0; i < store.length; i += 1) {
    const key = store.key(i);
    if (!key || !key.startsWith(PREFIX) || key === keepKey) continue;
    let at: number;
    try {
      const parsed = JSON.parse(store.getItem(key) ?? '{}') as Partial<Draft>;
      at = typeof parsed?.at === 'number' ? parsed.at : 0;
    } catch {
      at = 0;
    }
    others.push({ key, at });
  }
  const now = Date.now();
  const alive = others.filter((e) => e.at > 0 && now - e.at <= MAX_AGE_MS);
  for (const e of others.filter((e) => !alive.includes(e))) store.removeItem(e.key);
  alive.sort((a, b) => b.at - a.at);
  for (const e of alive.slice(MAX_ENTRIES - 1)) store.removeItem(e.key);
}
