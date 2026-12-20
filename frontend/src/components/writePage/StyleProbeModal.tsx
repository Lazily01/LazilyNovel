/**
 * 300 字试笔弹窗：同一作品/章纲用当前声线 + 题材推荐声线各写约 300 字开头，
 * 只预览不写入正文，让作者先选声线再写全章。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Loader2, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { applyStylePack, probeStyles, type StyleProbeCandidate } from '../../lib/api/writingContext';

interface StyleProbeModalProps {
  storyId: number;
  onClose: () => void;
  /** 采用某声线成功后回调（父级可关弹窗/刷最新文风） */
  onApplied?: (stylePackId: string, styleName: string) => void;
}

export default function StyleProbeModal({ storyId, onClose, onApplied }: StyleProbeModalProps) {
  const [loading, setLoading] = useState(true);
  const [candidates, setCandidates] = useState<StyleProbeCandidate[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [applyingId, setApplyingId] = useState<string | null>(null);
  // 请求序号：重新试笔/切换作品/卸载后，旧响应不能覆盖新候选
  const requestSeq = useRef(0);

  const handleApply = useCallback(async (item: StyleProbeCandidate) => {
    setApplyingId(item.style_pack_id);
    try {
      await applyStylePack(storyId, item.style_pack_id);
      toast.success(`已采用「${item.style_name}」声线，下一章生效`);
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('lazilynovel:style-pack-changed', {
          detail: { storyId, stylePackId: item.style_pack_id },
        }));
      }
      onApplied?.(item.style_pack_id, item.style_name);
    } catch (exc) {
      toast.error(exc instanceof Error ? exc.message : '切换声线失败');
    } finally {
      setApplyingId(null);
    }
  }, [onApplied, storyId]);

  const load = useCallback(async () => {
    const seq = ++requestSeq.current;
    setLoading(true);
    setError(null);
    try {
      const res = await probeStyles(storyId, { words: 300 });
      if (seq !== requestSeq.current) return;
      if (!res.ok) {
        setCandidates([]);
        setError(res.error || '试笔失败，请稍后再试');
        return;
      }
      setCandidates(res.candidates || []);
    } catch (exc) {
      if (seq !== requestSeq.current) return;
      setError(exc instanceof Error ? exc.message : '试笔失败，请稍后再试');
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    setCandidates([]);
    void load();
    return () => {
      // 卸载或 storyId 变化：让在途响应失效
      requestSeq.current += 1;
    };
  }, [load]);

  return (
    <AppModal
      title="300 字试笔"
      description="用不同声线写同一章开头，先选你喜欢的味道再写全章（只预览，不写入正文）"
      onClose={onClose}
      size="3xl"
      className="style-probe-modal"
    >
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-2 text-[12px] text-[var(--c-text-soft)]">
          <span>同一段章纲 · 只写开头约 300 字 · 在冲突或悬念处停笔</span>
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 text-[12px] text-[var(--c-text-soft)] transition hover:border-[var(--c-border-strong)] hover:text-[var(--c-text)] disabled:opacity-50"
          >
            {loading ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
            重新试笔
          </button>
        </div>

        {error && (
          <div className="rounded-lg border border-[var(--c-danger-border,var(--c-border))] bg-[var(--c-surface-soft)] px-3 py-2 text-[12px] text-[var(--c-danger,var(--c-text))]">
            {error}
          </div>
        )}

        {loading && !candidates.length ? (
          <div className="flex items-center justify-center gap-2 py-10 text-[13px] text-[var(--c-text-soft)]">
            <Loader2 size={16} className="animate-spin" />
            正在为两种声线各写一段开头…
          </div>
        ) : !loading && !error && !candidates.length ? (
          <div className="py-10 text-center text-[13px] text-[var(--c-text-soft)]">
            暂无可试笔的声线，请确认作品已设置文风
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {candidates.map((item) => (
              <section
                key={item.style_pack_id}
                className="flex min-h-[220px] flex-col rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-3"
              >
                <header className="mb-2 flex items-baseline justify-between gap-2">
                  <h3 className="text-[13px] font-semibold text-[var(--c-text)]">{item.style_name}</h3>
                  <span className="text-[11px] tabular-nums text-[var(--c-text-mute)]">
                    {item.error ? '生成失败' : `${item.chars} 字`}
                  </span>
                </header>
                {item.error ? (
                  <p className="text-[12px] leading-relaxed text-[var(--c-text-soft)]">{item.error}</p>
                ) : (
                  <div className="flex-1 whitespace-pre-wrap text-[13px] leading-7 text-[var(--c-text)]">
                    {item.text}
                  </div>
                )}
                {!item.error && item.text && (
                  <footer className="mt-3 flex justify-end border-t border-[var(--c-border)] pt-2">
                    {item.is_current ? (
                      <span className="inline-flex h-7 items-center rounded-md border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2.5 text-[12px] text-[var(--c-text-soft)]">
                        当前声线
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void handleApply(item)}
                        disabled={applyingId !== null || loading}
                        className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--c-brand)] bg-[var(--c-brand-faint)] px-2.5 text-[12px] font-medium text-[var(--c-brand-hover)] transition hover:bg-[var(--c-brand-soft)] disabled:opacity-50"
                      >
                        {applyingId === item.style_pack_id ? (
                          <Loader2 size={12} className="animate-spin" />
                        ) : (
                          <Check size={12} />
                        )}
                        采用此声线
                      </button>
                    )}
                  </footer>
                )}
              </section>
            ))}
          </div>
        )}
      </div>
    </AppModal>
  );
}
