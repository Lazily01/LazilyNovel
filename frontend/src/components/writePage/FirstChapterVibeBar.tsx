import { useState } from 'react';
import { Check, Loader2, SlidersHorizontal, X } from 'lucide-react';
import { toast } from 'sonner';
import { tuneStoryStyle, type StyleTunePresetKey } from '../../lib/api/styleSample';

interface FirstChapterVibeBarProps {
  storyId: number;
  visible: boolean;
  onConfirmed: () => void;
  onApplyToFirstChapter?: (ruleText: string) => void;
}

const VIBE_OPTIONS: Array<{ key: StyleTunePresetKey; label: string }> = [
  { key: 'more_colloquial', label: '口语人味再重些' },
  { key: 'faster_conflict', label: '冲突再往前顶' },
  { key: 'more_subtext', label: '多点潜台词留白' },
  { key: 'trim_wordiness', label: '再精炼少啰嗦' },
];

export default function FirstChapterVibeBar({
  storyId,
  visible,
  onConfirmed,
  onApplyToFirstChapter,
}: FirstChapterVibeBarProps) {
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [lastAppliedRule, setLastAppliedRule] = useState('');

  if (!visible) return null;

  const handleSelect = async (presetKey: StyleTunePresetKey, label: string) => {
    setBusyKey(presetKey);
    try {
      const res = await tuneStoryStyle(storyId, { preset_key: presetKey });
      if (presetKey === 'confirm_good') {
        toast.success('已锁定当前文风手感，后续章节会延续这个味道');
        onConfirmed();
        return;
      }
      setLastAppliedRule(res.added_rule || label);
      toast.success(`已记下「${label}」`, {
        description: '从第 2 章起会自动按这个方向调整；你也可以顺手微调第 1 章。',
      });
    } catch (err) {
      toast.error('手感微调保存失败', {
        description: err instanceof Error ? err.message : '请稍后重试',
      });
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div
      className="mb-4 rounded-xl border border-[var(--c-border)] bg-[#fdfbf7] px-3.5 py-2.5 shadow-xs"
      role="region"
      aria-label="第 1 章文风手感校准"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--c-text)]">
          <SlidersHorizontal size={13} className="text-[var(--c-brand)]" />
          <span>第 1 章文风手感对吗？</span>
          <span className="font-normal text-[var(--c-text-mute)]">（点一下立刻校准后续章节）</span>
        </div>
        <button
          type="button"
          onClick={onConfirmed}
          className="text-[var(--c-text-mute)] transition hover:text-[var(--c-text)]"
          title="暂时收起"
          aria-label="收起手感校准"
        >
          <X size={13} />
        </button>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {VIBE_OPTIONS.map((opt) => (
          <button
            key={opt.key}
            type="button"
            disabled={busyKey !== null}
            onClick={() => { void handleSelect(opt.key, opt.label); }}
            className="inline-flex items-center gap-1 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-2.5 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand)] disabled:opacity-50"
          >
            {busyKey === opt.key && <Loader2 size={11} className="animate-spin" />}
            {opt.label}
          </button>
        ))}
        <button
          type="button"
          disabled={busyKey !== null}
          onClick={() => { void handleSelect('confirm_good', '味道很对'); }}
          className="inline-flex items-center gap-1 rounded-full border border-[var(--c-brand)] bg-[var(--c-brand-faint)] px-2.5 py-1 text-[11px] font-semibold text-[var(--c-brand)] transition hover:bg-[var(--c-brand)] hover:text-white disabled:opacity-50"
        >
          {busyKey === 'confirm_good' ? <Loader2 size={11} className="animate-spin" /> : <Check size={11} />}
          味道很对，按这写
        </button>
      </div>

      {lastAppliedRule && (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--c-border)] pt-2 text-[11px] text-[var(--c-text-soft)]">
          <span className="truncate">已记录微调：{lastAppliedRule}</span>
          <div className="flex shrink-0 items-center gap-2">
            {onApplyToFirstChapter && (
              <button
                type="button"
                onClick={() => {
                  onApplyToFirstChapter(lastAppliedRule);
                  onConfirmed();
                }}
                className="font-semibold text-[var(--c-brand)] hover:underline"
              >
                顺手微调第 1 章 →
              </button>
            )}
            <button
              type="button"
              onClick={onConfirmed}
              className="text-[var(--c-text-mute)] hover:text-[var(--c-text)]"
            >
              留到第 2 章再改
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
