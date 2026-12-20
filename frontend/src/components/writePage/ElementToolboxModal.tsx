import { useEffect, useRef, useState } from 'react';
import { Copy } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import PandaCompanion, { PopupProgress } from '../shared/PandaCompanion';

/**
 * 要素生成器工具箱（书名/人名/地名/道具/势力/场景/梗概/力量体系素材矩阵）。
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
  const [error, setError] = useState('');
  const ctrlRef = useRef<AbortController | null>(null);

  useEffect(() => () => ctrlRef.current?.abort(), []);

  const selectKind = (next: string) => {
    if (next === kind) return;
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    setKind(next);
    setBusy(false);
    setOut('');
    setError('');
  };

  const run = async (k: string) => {
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    setKind(k);
    setBusy(true);
    setOut('');
    setError('');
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
        if (ctrl.signal.aborted || ctrlRef.current !== ctrl) break;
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
      if (!ctrl.signal.aborted && ctrlRef.current === ctrl && (e as Error).name !== 'AbortError') {
        setError('生成中断，请重试。当前内容尚未插入正文。');
        toast.error('生成失败，请重试');
      }
    } finally {
      if (ctrlRef.current === ctrl) setBusy(false);
    }
  };

  const copyResult = async () => {
    try {
      await navigator.clipboard.writeText(out);
      toast.success('已复制');
    } catch {
      toast.error('复制失败，请手动选择内容复制');
    }
  };

  return (
    <AppModal title="要素生成器" description="选一种素材，给下一段留一点灵感。" mascot size="xl" className="popup-toolbox" onClose={onClose}
      footer={
        <div className="flex items-center gap-2">
          <button disabled={!out || busy || !!error} onClick={() => { onInsert(out); onClose(); }} className="popup-primary">插入输入框</button>
          <button disabled={!out || busy} onClick={() => void copyResult()} className="popup-secondary"><Copy size={14} />复制</button>
          <button disabled={busy} onClick={() => void run(kind)} className="popup-secondary ml-auto">{out ? '换一批' : error ? '重新生成' : '开始生成'}</button>
        </div>
      }
    >
        <div className="flex shrink-0 flex-wrap gap-2 border-b border-[var(--c-border)] px-6 py-4">
          {KINDS.map((k) => (
            <button
              key={k.key}
              type="button"
              onClick={() => selectKind(k.key)}
              aria-pressed={kind === k.key}
              title={k.hint}
              className={`rounded-full border px-2.5 py-1 text-[11px] transition ${
                kind === k.key
                  ? 'border-[var(--popup-accent)] bg-[var(--popup-accent-soft)] font-semibold text-[var(--popup-accent)]'
                  : 'border-[var(--c-border)] text-[var(--c-text-soft)] hover:border-[var(--popup-accent)]'
              }`}
            >
              {k.label}
            </button>
          ))}
        </div>

        <div className="min-h-[220px] px-6 py-5">
          {error && <p role="alert" className="popup-field-error mb-4">{error}</p>}
          {busy && !out ? (
            <PopupProgress label="懒懒正在整理灵感…" />
          ) : out ? (
            <><pre className="whitespace-pre-wrap break-words font-sans text-sm leading-7 text-[var(--c-text)]">{out}</pre>{busy && <PopupProgress label="还在继续生成…" />}</>
          ) : (
            !error && <PandaCompanion scene="welcome" title="一个名字，也能长出故事">先选类型，再点「开始生成」。<br />结果可以复制或插入输入框。</PandaCompanion>
          )}
        </div>
    </AppModal>
  );
}
