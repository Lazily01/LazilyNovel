import { useEffect, useState } from 'react';
import { X, ChevronRight, ChevronLeft } from 'lucide-react';
import { toast } from 'sonner';
import {
  PERSPECTIVE_OPTIONS,
  AUDIENCE_OPTIONS,
  GENRES,
  PLOTS,
  MOODS,
  ERAS,
  META_LIMITS,
} from '../storyMeta';
import type { CreateStoryPayload, StoryAudience, StoryPerspective } from '../lib/api';

interface Props {
  open: boolean;
  onClose: () => void;
  onCreate: (payload: CreateStoryPayload) => Promise<void>;
  /** 作品篇幅：长/短篇（默认长篇） */
  lengthType?: 'long' | 'short';
}

type Step = 1 | 2;

interface Draft {
  title: string;
  perspective: StoryPerspective;
  audience: StoryAudience;
  genre: string;
  plots: string[];
  moods: string[];
  era: string;
}

const INITIAL_DRAFT: Draft = {
  title: '',
  perspective: 'third',
  audience: 'female',
  genre: '',
  plots: [],
  moods: [],
  era: '',
};

export default function NewStoryDialog({ open, onClose, onCreate, lengthType = 'long' }: Props) {
  const [step, setStep] = useState<Step>(1);
  const [draft, setDraft] = useState<Draft>(INITIAL_DRAFT);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setStep(1);
      setDraft(INITIAL_DRAFT);
      setBusy(false);
    }
  }, [open]);

  if (!open) return null;

  const canNext = draft.title.trim().length > 0;
  const canSubmit = !!draft.genre && !!draft.era; // 题材和时空必填

  const togglePick = (
    key: 'plots' | 'moods',
    value: string,
  ) => {
    setDraft((d) => {
      const list = d[key];
      if (list.includes(value)) {
        return { ...d, [key]: list.filter((v) => v !== value) };
      }
      if (list.length >= META_LIMITS[key]) return d; // 超限阻止
      return { ...d, [key]: [...list, value] };
    });
  };

  const submit = async () => {
    if (!canSubmit) return;
    setBusy(true);
    try {
      await onCreate({
        title: draft.title.trim() || '未命名故事',
        perspective: draft.perspective,
        audience: draft.audience,
        genre: draft.genre,
        plots: draft.plots,
        moods: draft.moods,
        era: draft.era,
        length_type: lengthType,
      });
      onClose();
    } catch (err: unknown) {
      // M22：创建失败给用户反馈（原 try/finally 无 catch，异常静默吞没）
      toast.error('创建失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-stone-900/30 backdrop-blur-sm p-4 animate-fade-in-up"
      onClick={onClose}
    >
      <div
        className="w-full max-w-3xl surface overflow-hidden flex flex-col max-h-[90vh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 py-4 soft-divider flex items-center justify-between shrink-0">
          <div className="flex items-center gap-3">
            <h3 className="text-sm font-bold text-stone-900">创建小说</h3>
            <span className="text-xs text-stone-400">第 {step} / 2 步</span>
          </div>
          <button onClick={onClose} className="p-1 rounded text-stone-400 hover:text-stone-700 hover:bg-stone-100">
            <X size={16} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-6">
          {step === 1 ? <StepBasic draft={draft} setDraft={setDraft} /> : <StepTags draft={draft} setDraft={setDraft} togglePick={togglePick} />}
        </div>

        <div className="px-5 py-3 soft-divider bg-stone-50 flex justify-between items-center gap-2 shrink-0">
          <div className="text-xs text-stone-400">
            {step === 2 && (
              <>
                题材 {draft.genre ? '1' : '0'}/1 · 情节 {draft.plots.length}/3 · 情绪 {draft.moods.length}/3 · 时空 {draft.era ? '1' : '0'}/1
              </>
            )}
          </div>
          <div className="flex items-center gap-2">
            {step === 2 && (
              <button onClick={() => setStep(1)} className="ghost-button px-3 py-2 text-sm inline-flex items-center gap-1">
                <ChevronLeft size={14} /> 上一步
              </button>
            )}
            <button onClick={onClose} className="ghost-button px-4 py-2 text-sm">取消</button>
            {step === 1 ? (
              <button
                onClick={() => canNext && setStep(2)}
                disabled={!canNext}
                className="brand-button px-5 py-2 text-sm inline-flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                下一步 <ChevronRight size={14} />
              </button>
            ) : (
              <button
                onClick={submit}
                disabled={!canSubmit || busy}
                className="brand-button px-5 py-2 text-sm disabled:opacity-40 disabled:cursor-not-allowed"
              >
                {busy ? '创建中…' : '创建并开始写作'}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

// ─── Step 1：基础 ──────────────────────────────────────

function StepBasic({ draft, setDraft }: { draft: Draft; setDraft: (fn: (d: Draft) => Draft) => void }) {
  return (
    <div className="space-y-5 max-w-xl mx-auto">
      <Field label="故事名称">
        <input
          autoFocus
          value={draft.title}
          onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))}
          placeholder="请输入故事名称"
          className="w-full px-3 py-2 rounded-lg border border-emerald-400 text-sm text-stone-900 placeholder-stone-400 focus:outline-none focus:ring-2 focus:ring-emerald-100"
        />
      </Field>

      <Field label="作品视角">
        <RadioRow
          options={PERSPECTIVE_OPTIONS}
          value={draft.perspective}
          onChange={(v) => setDraft((d) => ({ ...d, perspective: v as StoryPerspective }))}
        />
      </Field>

      <Field label="目标读者">
        <RadioRow
          options={AUDIENCE_OPTIONS}
          value={draft.audience}
          onChange={(v) => setDraft((d) => ({ ...d, audience: v as StoryAudience }))}
        />
      </Field>
    </div>
  );
}

// ─── Step 2：标签 ──────────────────────────────────────

function StepTags({
  draft,
  setDraft,
  togglePick,
}: {
  draft: Draft;
  setDraft: (fn: (d: Draft) => Draft) => void;
  togglePick: (key: 'plots' | 'moods', value: string) => void;
}) {
  return (
    <div className="space-y-6">
      <TagSection title="题材" count={draft.genre ? 1 : 0} max={1}>
        <Tags items={GENRES} active={draft.genre ? [draft.genre] : []} onClick={(v) => setDraft((d) => ({ ...d, genre: d.genre === v ? '' : v }))} />
      </TagSection>

      <TagSection title="情节" count={draft.plots.length} max={3}>
        <Tags items={PLOTS} active={draft.plots} onClick={(v) => togglePick('plots', v)} />
      </TagSection>

      <TagSection title="情绪" count={draft.moods.length} max={3}>
        <Tags items={MOODS} active={draft.moods} onClick={(v) => togglePick('moods', v)} />
      </TagSection>

      <TagSection title="时空" count={draft.era ? 1 : 0} max={1}>
        <Tags items={ERAS} active={draft.era ? [draft.era] : []} onClick={(v) => setDraft((d) => ({ ...d, era: d.era === v ? '' : v }))} />
      </TagSection>
    </div>
  );
}

// ─── 通用小组件 ────────────────────────────────────────

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-4">
      <label className="w-24 shrink-0 pt-2 text-sm text-stone-700">{label}：</label>
      <div className="flex-1 min-w-0">{children}</div>
    </div>
  );
}

function RadioRow({
  options,
  value,
  onChange,
}: {
  options: readonly { value: string; label: string }[];
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-6 pt-1.5">
      {options.map((opt) => {
        const active = value === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            onClick={() => onChange(opt.value)}
            className="inline-flex items-center gap-2 text-sm text-stone-700"
          >
            <span
              className={`w-4 h-4 rounded-full border-2 flex items-center justify-center transition ${
                active ? 'border-emerald-500' : 'border-stone-300'
              }`}
            >
              {active && <span className="w-2 h-2 rounded-full bg-emerald-500" />}
            </span>
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

function TagSection({
  title,
  count,
  max,
  children,
}: {
  title: string;
  count: number;
  max: number;
  children: React.ReactNode;
}) {
  const reached = count >= max;
  return (
    <div>
      <div className="flex items-baseline gap-2 mb-2.5">
        <span className="text-sm font-bold text-stone-800">{title}</span>
        <span className={`text-xs ${reached ? 'text-emerald-600' : 'text-stone-400'}`}>
          {count} / {max}
        </span>
      </div>
      {children}
    </div>
  );
}

function Tags({
  items,
  active,
  onClick,
}: {
  items: string[];
  active: string[];
  onClick: (v: string) => void;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      {items.map((tag) => {
        const isActive = active.includes(tag);
        return (
          <button
            key={tag}
            type="button"
            onClick={() => onClick(tag)}
            className={`px-3.5 py-1.5 rounded-full text-xs font-medium transition border ${
              isActive
                ? 'bg-emerald-500 text-white border-emerald-500 shadow-sm'
                : 'bg-white text-stone-600 border-stone-200 hover:border-emerald-300 hover:text-emerald-700'
            }`}
          >
            {tag}
          </button>
        );
      })}
    </div>
  );
}
