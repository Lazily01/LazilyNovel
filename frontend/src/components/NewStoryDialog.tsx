import { useEffect, useState } from 'react';
import { ChevronRight, ChevronLeft, Loader2 } from 'lucide-react';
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
import type { InterviewBrief } from '../lib/plan/interviewBrief';
import { errorMessage } from '../lib/errors';
import StoryInterviewPanel from './newStory/StoryInterviewPanel';

interface Props {
  open: boolean;
  onClose: () => void;
  /** 访谈收集完提交：交给全书规划弹窗并自动开跑，不再让用户重填表单。 */
  onPlan: (brief: InterviewBrief) => void;
  /** 直建作品：跳过 AI 大纲向导，秒建落库并直接进入第 1 章编辑器。 */
  onDirectCreate?: (payload: CreateStoryPayload) => Promise<void> | void;
  /** 作品篇幅：长/短篇（默认长篇） */
  lengthType?: 'long' | 'short';
}

type Step = 1 | 2;

interface Draft {
  title: string;
  description: string;
  perspective: StoryPerspective;
  audience: StoryAudience;
  genre: string;
  plots: string[];
  moods: string[];
  era: string;
}

const INITIAL_DRAFT: Draft = {
  title: '',
  description: '',
  perspective: 'third',
  audience: 'all',
  genre: '',
  plots: [],
  moods: [],
  era: '',
};

export default function NewStoryDialog({ open, onClose, onPlan, onDirectCreate, lengthType = 'long' }: Props) {
  const [step, setStep] = useState<Step>(1);
  const [stepDirection, setStepDirection] = useState<'forward' | 'back'>('forward');
  const [draft, setDraft] = useState<Draft>(INITIAL_DRAFT);
  const [titleError, setTitleError] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  // 访谈攒下的设定：直建时写进 story.bible；生成规划时随 brief 带入。
  const [settled, setSettled] = useState<Record<string, string>>({});
  // 访谈面板默认不占位：第 2 步先把标签选完（全宽），点击「懒懒访谈打磨」再从右侧拉出。
  const [interviewOpen, setInterviewOpen] = useState(false);
  const [interviewDone, setInterviewDone] = useState(false);
  // 第 1 步只保留访谈状态，不显示右栏：返回改标题时弹窗要跟着缩回方形。
  const interviewVisible = step === 2 && interviewOpen;

  useEffect(() => {
    if (open) {
      setStep(1);
      setStepDirection('forward');
      setDraft(INITIAL_DRAFT);
      setTitleError(false);
      setSubmitting(false);
      setSettled({});
      setInterviewOpen(false);
      setInterviewDone(false);
    }
  }, [open]);

  if (!open) return null;

  const canNext = draft.title.trim().length > 0;
  const canSubmitTags = !!draft.genre && !!draft.era; // 第 2 步走标签/访谈规划时，题材与时空必填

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

  /** 直接调用建书接口：零弹窗套娃，立刻落库并进写作页第 1 章。 */
  const submitDirect = async (withTags: boolean, withInterview: boolean) => {
    if (!canNext) {
      setTitleError(true);
      return;
    }
    if (!onDirectCreate) {
      if (withTags && canSubmitTags) submitToPlan();
      return;
    }
    const bibleEntries = withInterview
      ? Object.fromEntries(
          Object.entries(settled).filter(([, value]) => typeof value === 'string' && value.trim().length > 0),
        )
      : {};
    const payload: CreateStoryPayload = {
      title: draft.title.trim() || '未命名故事',
      description: draft.description.trim(),
      length_type: lengthType,
      perspective: draft.perspective,
      audience: draft.audience,
      genre: withTags ? draft.genre : '',
      plots: withTags
        ? draft.plots.map((text, index) => ({
            id: `tag_${index + 1}`,
            text,
            order: index,
            parentId: null,
          }))
        : [],
      moods: withTags ? draft.moods : [],
      era: withTags ? draft.era : '',
      defer_planning: !withInterview,
      ...(Object.keys(bibleEntries).length > 0 ? { bible: bibleEntries } : {}),
    };
    setSubmitting(true);
    try {
      await onDirectCreate(payload);
      onClose();
    } catch (err) {
      toast.error('新建作品失败', { description: errorMessage(err, '请稍后重试') });
    } finally {
      setSubmitting(false);
    }
  };

  /** 把当前标签（+ 访谈四项）交给全书规划弹窗并自动启动大纲生成。 */
  const submitToPlan = () => {
    if (!canSubmitTags) return;
    onPlan({
      title: draft.title.trim() || '未命名故事',
      genre: draft.genre,
      audience: draft.audience,
      lengthType,
      perspective: draft.perspective,
      plots: draft.plots,
      moods: draft.moods,
      era: draft.era,
      interview: {
        ...settled,
        ...(draft.description.trim() && !settled.opening_hook
          ? { theme: settled.theme || draft.description.trim() }
          : {}),
      },
      autoStart: true,
    });
    onClose();
  };

  /** 第 2 步的主按钮：未展开访谈前先打开右栏访谈；展开后交由全书规划推演。 */
  const clickPrimary = () => {
    if (submitting) return;
    if (step === 1) {
      if (canNext) {
        setStepDirection('forward');
        setStep(2);
      } else {
        setTitleError(true);
      }
      return;
    }
    if (!interviewOpen) {
      setInterviewOpen(true);
      return;
    }
    submitToPlan();
  };

  return (
    <AppModal
      title="故事，从这里开始"
      description="先定书名——前 3～5 章可直接无大纲手写，写满后由懒懒读正文梳理；也可直接配设定开写。"
      mascot
      size="5xl"
      closeDisabled={submitting}
      className={['popup-newstory', interviewVisible && 'popup-newstory-interview'].filter(Boolean).join(' ')}
      onClose={onClose}
      actions={<span className="text-xs text-[var(--c-text-soft)]">第 {step} / 2 步</span>}
      footer={
        <div className="flex justify-between items-center gap-2">
          <div className="text-xs text-[var(--c-text-soft)]">
            {step === 2 ? (
              <>
                题材 {draft.genre ? '1' : '0'}/1 · 情节 {draft.plots.length}/3 · 情绪 {draft.moods.length}/3 · 时空 {draft.era ? '1' : '0'}/1
              </>
            ) : (
              <span>跳过设定或访谈时，前 3～5 章不预先瞎编大纲，写满后再基于正文访谈定纲</span>
            )}
          </div>
          <div className="flex items-center gap-2">
            {step === 1 && onDirectCreate && (
              <button
                type="button"
                onClick={() => { void submitDirect(false, false); }}
                disabled={!canNext || submitting}
                className="popup-skip"
              >
                跳过标签，直接开写
              </button>
            )}
            {step === 2 && !interviewOpen && (
              <button
                type="button"
                onClick={() => { void submitDirect(true, false); }}
                disabled={!canSubmitTags || submitting}
                className="popup-skip"
              >
                跳过访谈，直接建书
              </button>
            )}
            {step === 2 && interviewOpen && onDirectCreate && (
              <button
                type="button"
                onClick={() => { void submitDirect(true, true); }}
                disabled={!canSubmitTags || submitting}
                className="popup-skip"
              >
                带设定直接建书
              </button>
            )}
            {step === 2 && (
              <button
                type="button"
                disabled={submitting}
                onClick={() => {
                  setStepDirection('back');
                  setStep(1);
                }}
                className="popup-secondary"
              >
                <ChevronLeft size={14} /> 上一步
              </button>
            )}
            <button type="button" disabled={submitting} onClick={onClose} className="popup-secondary">取消</button>
            <button
              type="button"
              onClick={clickPrimary}
              disabled={submitting || (step === 2 && !canSubmitTags)}
              className="popup-primary"
            >
              {submitting ? (
                <>
                  <Loader2 size={14} className="animate-spin" /> 创建中…
                </>
              ) : step === 1 ? (
                <>下一步 <ChevronRight size={14} /></>
              ) : !interviewOpen ? (
                '懒懒访谈打磨'
              ) : interviewDone ? (
                '按访谈生成全书规划'
              ) : (
                '用当前设定生成规划'
              )}
            </button>
          </div>
        </div>
      }
    >
      <div className="popup-split" data-merged={step === 1} data-interview={interviewVisible}>
        <ModalStepTransition
          step={step}
          direction={stepDirection}
          layout={false}
          className="popup-step-pane"
        >
          <div className="popup-compose">
            <PandaCompanion scene="welcome" title="先写下一个开始">
              可直接建书手写第 1 章，<br />也可找懒懒陪你理顺设定。
            </PandaCompanion>
            <div className="popup-form">
              <PopupSteps step={step} labels={['基本信息', '故事方向']} />
              {step === 1 ? (
                <StepBasic
                  draft={draft}
                  setDraft={setDraft}
                  titleError={titleError}
                  onEnter={clickPrimary}
                />
              ) : (
                <StepTags draft={draft} setDraft={setDraft} togglePick={togglePick} />
              )}
              {step === 2 && <p className="mt-5 text-xs leading-6 text-stone-500">题材和时空必选；情节与情绪各可选 3 项。可直接建书入章，也可先开启访谈。</p>}
            </div>
          </div>
        </ModalStepTransition>
        {/* 面板放在步骤动画外面：返回第 1 步时只收起宽度，聊过的内容不跟着退出动画卸载。 */}
        <StoryInterviewPanel
          active={interviewVisible}
          tags={{
            title: draft.title,
            description: draft.description,
            genre: draft.genre,
            era: draft.era,
            plots: draft.plots,
            moods: draft.moods,
            length_type: lengthType,
            perspective: draft.perspective,
            audience: draft.audience,
          }}
          onSettledChange={setSettled}
          onDoneChange={setInterviewDone}
        />
      </div>
    </AppModal>
  );
}

// ─── Step 1：基础 ──────────────────────────────────────

function StepBasic({
  draft,
  setDraft,
  titleError,
  onEnter,
}: {
  draft: Draft;
  setDraft: (fn: (d: Draft) => Draft) => void;
  titleError: boolean;
  onEnter: () => void;
}) {
  return (
    <div className="space-y-5 max-w-xl mx-auto">
      <Field label="故事名称" htmlFor="new-story-title">
        <input
          id="new-story-title"
          autoFocus
          maxLength={120}
          value={draft.title}
          onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
              e.preventDefault();
              onEnter();
            }
          }}
          placeholder="请输入故事名称"
          aria-invalid={titleError && !draft.title.trim()}
          aria-describedby={titleError && !draft.title.trim() ? 'new-story-title-error' : undefined}
          className="w-full px-3 py-2 rounded-lg border border-stone-300 text-sm text-stone-900 placeholder-stone-400"
        />
        {titleError && !draft.title.trim() && <p id="new-story-title-error" className="popup-field-error" role="alert">先给故事起个名字。</p>}
      </Field>

      <Field label="一句话简介" htmlFor="new-story-desc">
        <textarea
          id="new-story-desc"
          rows={2}
          maxLength={500}
          value={draft.description}
          onChange={(e) => setDraft((d) => ({ ...d, description: e.target.value }))}
          placeholder="选填：主角是谁、开篇写什么；留空也可直接开写"
          className="w-full px-3 py-2 rounded-lg border border-stone-300 text-sm text-stone-900 placeholder-stone-400 resize-none"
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

function Field({ label, children, htmlFor }: { label: string; children: React.ReactNode; htmlFor?: string }) {
  return (
    <div className="flex items-start gap-4">
      <label htmlFor={htmlFor} className="w-20 shrink-0 pt-2 text-sm text-stone-700 whitespace-nowrap">{label}：</label>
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
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 pt-1.5">
      {options.map((opt) => {
        const active = value === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(opt.value)}
            className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-sm text-stone-700"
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
