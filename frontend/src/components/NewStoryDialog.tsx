import { useEffect, useState } from 'react';
import { ChevronRight, ChevronLeft } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from './shared/AppModal';
import ModalStepTransition from './shared/ModalStepTransition';
import PandaCompanion, { PopupSteps } from './shared/PandaCompanion';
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
  const [stepDirection, setStepDirection] = useState<'forward' | 'back'>('forward');
  const [draft, setDraft] = useState<Draft>(INITIAL_DRAFT);
  const [busy, setBusy] = useState(false);
  const [titleError, setTitleError] = useState(false);

  useEffect(() => {
    if (open) {
      setStep(1);
      setStepDirection('forward');
      setDraft(INITIAL_DRAFT);
      setBusy(false);
      setTitleError(false);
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
    if (!canSubmit || busy) return;
    setBusy(true);
    try {
      await onCreate({
        title: draft.title.trim() || '未命名故事',
        perspective: draft.perspective,
        audience: draft.audience,
        genre: draft.genre,
        // 情节标签 → 大纲树顶层节点：plots 已统一为结构化大纲语义，
        // 裸字符串数组会被后端 parse_outline 丢弃。
        plots: draft.plots.map((text, i) => ({
          id: `n_tag${i}`,
          text,
          order: i,
          parentId: null,
        })),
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
    <AppModal
      title="故事，从这里开始"
      description="先给故事一个名字，再选它的方向。"
      mascot
      size={step === 1 ? '2xl' : '3xl'}
      onClose={onClose}
      closeDisabled={busy}
      actions={<span className="text-xs text-[var(--c-text-soft)]">第 {step} / 2 步</span>}
      footer={
        <div className="flex justify-between items-center gap-2">
          <div className="text-xs text-[var(--c-text-soft)]">
            {step === 2 && (
              <>
                题材 {draft.genre ? '1' : '0'}/1 · 情节 {draft.plots.length}/3 · 情绪 {draft.moods.length}/3 · 时空 {draft.era ? '1' : '0'}/1
              </>
            )}
          </div>
          <div className="flex items-center gap-2">
            {step === 2 && (
              <button
                disabled={busy}
                onClick={() => {
                  setStepDirection('back');
                  setStep(1);
                }}
                className="popup-secondary"
              >
                <ChevronLeft size={14} /> 上一步
              </button>
            )}
            <button disabled={busy} onClick={onClose} className="popup-secondary">取消</button>
            {step === 1 ? (
              <button
                onClick={() => {
                  if (canNext) {
                    setStepDirection('forward');
                    setStep(2);
                  } else {
                    setTitleError(true);
                  }
                }}
                className="popup-primary"
              >
                下一步 <ChevronRight size={14} />
              </button>
            ) : (
              <button
                onClick={submit}
                disabled={!canSubmit || busy}
                className="popup-primary"
              >
                {busy ? '创建中…' : '创建并开始写作'}
              </button>
            )}
          </div>
        </div>
      }
    >
      <ModalStepTransition step={step} direction={stepDirection}>
        <div className="popup-compose">
          <PandaCompanion scene="welcome" title="先写下一个开始">
            名字和方向慢慢想。<br />懒懒陪你把故事写下去。
          </PandaCompanion>
          <div className="popup-form">
            <PopupSteps step={step} labels={['基本信息', '故事方向']} />
            {step === 1 ? <StepBasic draft={draft} setDraft={setDraft} titleError={titleError} /> : <StepTags draft={draft} setDraft={setDraft} togglePick={togglePick} />}
            {step === 2 && <p className="mt-5 text-xs leading-6 text-stone-500">题材和时空必选；情节与情绪各可选 3 项。</p>}
          </div>
        </div>
      </ModalStepTransition>
    </AppModal>
  );
}

// ─── Step 1：基础 ──────────────────────────────────────

function StepBasic({ draft, setDraft, titleError }: { draft: Draft; setDraft: (fn: (d: Draft) => Draft) => void; titleError: boolean }) {
  return (
    <div className="space-y-5 max-w-xl mx-auto">
      <Field label="故事名称" htmlFor="new-story-title">
        <input
          id="new-story-title"
          autoFocus
          maxLength={120}
          value={draft.title}
          onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))}
          placeholder="请输入故事名称"
          aria-invalid={titleError && !draft.title.trim()}
          aria-describedby={titleError && !draft.title.trim() ? 'new-story-title-error' : undefined}
          className="w-full px-3 py-2 rounded-lg border border-stone-300 text-sm text-stone-900 placeholder-stone-400"
        />
        {titleError && !draft.title.trim() && <p id="new-story-title-error" className="popup-field-error" role="alert">先给故事起个名字。</p>}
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

function Field({ label, children, htmlFor }: { label: string; children: React.ReactNode; htmlFor?: string }) {
  return (
    <div className="flex items-start gap-4">
      <label htmlFor={htmlFor} className="w-24 shrink-0 pt-2 text-sm text-stone-700">{label}：</label>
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
            aria-pressed={active}
            onClick={() => onChange(opt.value)}
            className="inline-flex items-center gap-2 text-sm text-stone-700"
          >
            <span
              className={`w-4 h-4 rounded-full border-2 flex items-center justify-center transition ${
                active ? 'border-[var(--popup-accent)]' : 'border-stone-300'
              }`}
            >
              {active && <span className="w-2 h-2 rounded-full bg-[var(--popup-accent)]" />}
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
        <span className={`text-xs ${reached ? 'text-[var(--popup-accent)]' : 'text-stone-500'}`}>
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
            aria-pressed={isActive}
            onClick={() => onClick(tag)}
            className={`px-3.5 py-1.5 rounded-full text-xs font-medium transition border ${
              isActive
                ? 'bg-[var(--popup-accent-soft)] text-[var(--popup-accent)] border-[var(--popup-accent)]'
                : 'bg-white text-stone-600 border-stone-200 hover:border-stone-400'
            }`}
          >
            {tag}
          </button>
        );
      })}
    </div>
  );
}
