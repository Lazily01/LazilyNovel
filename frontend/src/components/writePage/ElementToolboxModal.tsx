import { useEffect, useRef, useState } from 'react';
import { Copy, Loader2, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';

/**
 * 要素生成器工具箱（对标白梦/蛙蛙的素材生成器矩阵）。
 *
 * 起名废的救命稻草：书名/人名/地名/道具/势力/场景/梗概/力量体系。
 * 走 /api/ai/gen-element（快槽位、关思考），生成结果可复制或插入输入框。
 */
const KINDS: { key: string; label: string; hint: string }[] = [
  { key: 'book_title', label: '书名', hint: '4~7 字，有记忆点' },
  { key: 'person_name', label: '人名', hint: '男女各半，贴题材' },
  { key: 'place_name', label: '地名', hint: '城市/街区/山头' },
  { key: 'item_name', label: '道具', hint: '关键物件 + 来历' },
  { key: 'faction', label: '势力', hint: '立场与诉求' },
  { key: 'scene', label: '场景', hint: '可直接用的描写' },
  { key: 'premise', label: '梗概', hint: '一句话故事' },
  { key: 'power_system', label: '力量体系', hint: '等级/代价/限制' },
];

export default function ElementToolboxModal({
  storyHint,
  onInsert,
  onClose,
}: {
  storyHint: string;
  onInsert: (text: string) => void;
  onClose: () => void;
}) {
  const [kind, setKind] = useState('book_title');
  const [busy, setBusy] = useState(false);
  const [out, setOut] = useState('');
  const ctrlRef = useRef<AbortController | null>(null);

  useEffect(() => () => ctrlRef.current?.abort(), []);

  const run = async (k: string) => {
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    setKind(k);
    setBusy(true);
    setOut('');
    try {
      const resp = await fetch('/api/ai/gen-element', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: k, hint: storyHint }),
        signal: ctrl.signal,
      });
      if (!resp.ok || !resp.body) throw new Error('生成失败');
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop() || '';
        for (const line of lines) {
          if (!line.startsWith('data:')) continue;
          const raw = line.slice(5).trim();
          if (!raw) continue;
          try {
            setOut((prev) => prev + JSON.parse(raw));
          } catch {
            setOut((prev) => prev + raw);
          }
        }
      }
    } catch (e) {
      if ((e as Error).name !== 'AbortError') toast('生成失败，请重试');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4" role="dialog" aria-modal="true">
      <div className="flex max-h-[80vh] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] shadow-xl">
        <div className="flex shrink-0 items-center gap-2 border-b border-[var(--c-border)] px-4 py-3">
          <Sparkles size={14} className="text-[var(--c-brand)]" />
          <h2 className="m-0 text-[13px] font-bold text-[var(--c-text)]">要素生成器</h2>
          <span className="text-[10px] text-[var(--c-text-mute)]">起名、设定、场景——点一下就有</span>
          <button type="button" onClick={onClose} className="ml-auto text-[var(--c-text-mute)] transition hover:text-[var(--c-text)]" title="关闭">
            <X size={14} />
          </button>
        </div>

        <div className="flex shrink-0 flex-wrap gap-1.5 border-b border-[var(--c-border)] px-3 py-2">
          {KINDS.map((k) => (
            <button
              key={k.key}
              type="button"
              onClick={() => void run(k.key)}
              title={k.hint}
              className={`rounded-full border px-2.5 py-1 text-[11px] transition ${
                kind === k.key
                  ? 'border-[var(--c-brand)] bg-[var(--c-brand-faint)] font-semibold text-[var(--c-brand)]'
                  : 'border-[var(--c-border)] text-[var(--c-text-soft)] hover:border-[var(--c-brand-soft)]'
              }`}
            >
              {k.label}
            </button>
          ))}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
          {busy && !out ? (
            <div className="flex items-center gap-2 text-[11px] text-[var(--c-text-mute)]">
              <Loader2 size={12} className="animate-spin" /> 生成中…
            </div>
          ) : out ? (
            <pre className="whitespace-pre-wrap break-words font-sans text-[12px] leading-6 text-[var(--c-text)]">{out}</pre>
          ) : (
            <p className="text-[11px] text-[var(--c-text-mute)]">选一个类型开始生成。</p>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2 border-t border-[var(--c-border)] px-4 py-2.5">
          <button
            type="button"
            disabled={!out}
            onClick={() => { onInsert(out); onClose(); }}
            className="rounded-md bg-[var(--c-brand)] px-3 py-1 text-[11px] font-semibold text-white transition disabled:opacity-50"
          >
            插入输入框
          </button>
          <button
            type="button"
            disabled={!out}
            onClick={() => { void navigator.clipboard.writeText(out); toast('已复制'); }}
            className="flex items-center gap-1 rounded-md border border-[var(--c-border)] px-3 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:border-[var(--c-brand-soft)] disabled:opacity-50"
          >
            <Copy size={11} /> 复制
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void run(kind)}
            className="ml-auto rounded-md border border-[var(--c-border)] px-3 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:border-[var(--c-brand-soft)] disabled:opacity-50"
          >
            换一批
          </button>
        </div>
      </div>
    </div>
  );
}
