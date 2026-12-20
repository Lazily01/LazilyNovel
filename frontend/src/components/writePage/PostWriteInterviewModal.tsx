/**
 * 写满 3~5 章后的「基于已写前文访谈 -> 生成或修订大纲」弹窗。
 *
 * 与建书前访谈的区别：
 * - 先让后端通读第 1~K 章正文（如有旧大纲一并对照偏差），右侧只问 2~3 个紧邻第 K+1 章破局
 *   与近期小高潮的策略问题；
 * - 回答收口后生成可就地修改的章纲草案（已写实的前 K 章只回填摘要、原文一字不动），
 *   确认后一键写进 story.plots、故事圣经与创作蓝图。
 */
import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  BookOpenCheck,
  Compass,
  Loader2,
  Plus,
  RefreshCw,
  Send,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { errorMessage } from '../../lib/errors';
import {
  commitPostInterview,
  draftPostInterview,
  preparePostInterview,
  savePostInterviewPreference,
  turnPostInterview,
  type OutlineNode,
  type PostInterviewAnalysis,
  type PostInterviewDraft,
  type PostInterviewQuestion,
} from '../../lib/api/outlines';
import './post-write-interview.css';

interface Props {
  open: boolean;
  storyId: number;
  storyTitle: string;
  onClose: () => void;
  /** 点击「5 章后再说」或「先不梳理」时通知外层更新提醒门槛 */
  onSnoozeThreshold?: (nextThreshold: number) => void;
  /** 确认写入大纲成功后通知外层刷新状态与隐藏提醒卡 */
  onCommitted: (nodes: OutlineNode[]) => void;
}

type Stage = 'preparing' | 'interview' | 'drafting' | 'draft' | 'error';

interface LogItem {
  role: 'ai' | 'user';
  text: string;
}

const STATUS_META = {
  written: { label: '已写正文', className: 'written' },
  new: { label: 'AI 新拟定', className: 'new' },
  revised: { label: '对照修订', className: 'revised' },
  kept: { label: '沿用原纲', className: 'kept' },
} as const;

export default function PostWriteInterviewModal({
  open,
  storyId,
  storyTitle,
  onClose,
  onSnoozeThreshold,
  onCommitted,
}: Props) {
  const [stage, setStage] = useState<Stage>('preparing');
  const [errorText, setErrorText] = useState('');
  const [analysis, setAnalysis] = useState<PostInterviewAnalysis | null>(null);
  const [question, setQuestion] = useState<PostInterviewQuestion | null>(null);
  const [logs, setLogs] = useState<LogItem[]>([]);
  const [qaHistory, setQaHistory] = useState<{ question: string; answer: string }[]>([]);
  const [stepIndex, setStepIndex] = useState(0);
  const [plannedSteps, setPlannedSteps] = useState(2);
  const [inputMode, setInputMode] = useState<'qa' | 'tell'>('qa');
  const [directPlanText, setDirectPlanText] = useState('');
  const [customInput, setCustomInput] = useState('');
  const [turnBusy, setTurnBusy] = useState(false);

  const [draft, setDraft] = useState<PostInterviewDraft | null>(null);
  const [revisionNote, setRevisionNote] = useState('');
  const [committing, setCommitting] = useState(false);

  const startPrepare = useCallback(async () => {
    setStage('preparing');
    setErrorText('');
    setDraft(null);
    setQaHistory([]);
    setInputMode('qa');
    setDirectPlanText('');
    setCustomInput('');
    setStepIndex(0);
    try {
      const res = await preparePostInterview(storyId);
      setAnalysis(res.analysis);
      setQuestion(res.question);
      setPlannedSteps(res.total_planned_steps);
      setLogs([{ role: 'ai', text: res.opening_note }]);
      setStage('interview');
    } catch (err: unknown) {
      setErrorText(errorMessage(err, '暂时无法读取前文并展开访谈'));
      setStage('error');
    }
  }, [storyId]);

  useEffect(() => {
    if (open) {
      void startPrepare();
    }
  }, [open, startPrepare]);

  const buildDraft = useCallback(
    async (
      currentAnalysis: PostInterviewAnalysis,
      history: { question: string; answer: string }[],
      opts: { note?: string; directPlan?: string; baseDraft?: PostInterviewDraft | null } = {},
    ) => {
      setStage('drafting');
      setErrorText('');
      try {
        const nextDraft = await draftPostInterview(storyId, {
          analysis: currentAnalysis,
          qa_history: history,
          revision_note: opts.note ?? '',
          direct_plan: opts.directPlan ?? directPlanText,
          current_draft: opts.baseDraft ?? null,
        });
        setDraft(nextDraft);
        setStage('draft');
      } catch (err: unknown) {
        setErrorText(errorMessage(err, '大纲草案生成失败'));
        setStage(opts.baseDraft ? 'draft' : 'interview');
        toast.error('生成大纲草案失败', { description: errorMessage(err, '请重试') });
      }
    },
    [storyId, directPlanText],
  );

  const submitAnswer = async (answerText: string) => {
    const trimmed = answerText.trim();
    if (!trimmed || !analysis || !question || turnBusy) return;
    setTurnBusy(true);
    setCustomInput('');
    const nextHistory = [...qaHistory, { question: question.ask, answer: trimmed }];
    setLogs((prev) => [...prev, { role: 'user', text: trimmed }]);
    setQaHistory(nextHistory);

    try {
      const res = await turnPostInterview(storyId, {
        analysis,
        qa_history: qaHistory,
        answer: trimmed,
      });
      if (res.ack) {
        setLogs((prev) => [...prev, { role: 'ai', text: res.ack }]);
      }
      if (res.ready_for_draft || !res.question) {
        await buildDraft(analysis, nextHistory);
      } else {
        setQuestion(res.question);
        setStepIndex(res.step_index);
      }
    } catch (err: unknown) {
      // 回退本条输入以免状态卡死
      setQaHistory(qaHistory);
      setLogs((prev) => prev.slice(0, -1));
      setCustomInput(trimmed);
      toast.error('访谈推进失败', { description: errorMessage(err, '请重试') });
    } finally {
      setTurnBusy(false);
    }
  };

  const handleSnoozeTo5 = async () => {
    try {
      await savePostInterviewPreference(storyId, { threshold: 5 });
    } catch {
      /* 本地门槛照旧切到 5 章 */
    }
    onSnoozeThreshold?.(5);
    toast('已改为写满 5 章后再提醒梳理大纲');
    onClose();
  };

  const handleCommit = async () => {
    if (!draft || !analysis || committing) return;
    setCommitting(true);
    try {
      const res = await commitPostInterview(storyId, {
        volume_title: draft.volume_title,
        chapters: draft.chapters,
        full_story_note: draft.full_story_note,
        protagonist_fact: analysis.protagonist_fact,
        world_tone: analysis.world_tone,
        cast_updates: draft.cast_updates,
        new_foreshadowing: draft.new_foreshadowing,
        written_count: analysis.written_count,
        mode: analysis.mode,
      });
      toast.success(
        analysis.mode === 'revise' ? '已根据前文与访谈更新后续大纲' : '已定稿大纲并同步故事设定',
        { description: '可在顶栏「创作大纲」随时查看或直接继续写下一章。' },
      );
      onCommitted(res.nodes);
      onClose();
    } catch (err: unknown) {
      toast.error('保存大纲失败', { description: errorMessage(err, '请稍后重试') });
    } finally {
      setCommitting(false);
    }
  };

  if (!open) return null;

  const isRevise = analysis?.mode === 'revise';
  const writtenCount = analysis?.written_count ?? 0;

  return (
    <AppModal
      title={`基于《${storyTitle}》已写正文 · 读后访谈与定纲`}
      description="先读懂你亲手写下的章节，不问废话；只定紧邻后续与冲突走向，绝不修改已写好的正文。"
      mascot
      size="5xl"
      closeDisabled={committing}
      className="pwi-modal-panel"
      onClose={onClose}
      footer={
        stage === 'draft' ? (
          <div className="flex w-full items-center justify-between gap-2">
            <button
              type="button"
              disabled={committing}
              onClick={() => void startPrepare()}
              className="popup-secondary"
            >
              重新聊一版
            </button>
            <div className="flex items-center gap-2">
              <button type="button" disabled={committing} onClick={onClose} className="popup-secondary">
                先不保存
              </button>
              <button
                type="button"
                disabled={committing}
                onClick={() => void handleCommit()}
                className="popup-primary"
              >
                {committing ? <Loader2 size={14} className="animate-spin" /> : <BookOpenCheck size={14} />}
                {committing
                  ? '正在写入大纲…'
                  : isRevise
                    ? '覆盖修订大纲并同步设定'
                    : `写入大纲并继续第 ${writtenCount + 1} 章`}
              </button>
            </div>
          </div>
        ) : (
          <div className="flex w-full items-center justify-between gap-2">
            <span className="text-xs text-[var(--c-text-soft)]">
              {stage === 'interview'
                ? `最多 ${plannedSteps} 问 · 可选、可直接说，也可先看草稿再改`
                : '正在分析正文内容…'}
            </span>
            <div className="flex items-center gap-2">
              {stage === 'interview' && analysis && (
                <button
                  type="button"
                  disabled={turnBusy}
                  onClick={() => void buildDraft(analysis, qaHistory)}
                  className="popup-secondary"
                >
                  直接先出一版大纲给我看 →
                </button>
              )}
              {writtenCount < 5 && (
                <button
                  type="button"
                  disabled={turnBusy}
                  onClick={() => void handleSnoozeTo5()}
                  className="popup-secondary"
                >
                  写到 5 章后再定
                </button>
              )}
              <button type="button" disabled={turnBusy} onClick={onClose} className="popup-secondary">
                先继续写，稍后再说
              </button>
            </div>
          </div>
        )
      }
    >
      {stage === 'preparing' || stage === 'drafting' ? (
        <div className="flex min-h-[340px] flex-col items-center justify-center gap-3 py-10 text-center">
          <Loader2 size={24} className="animate-spin text-[var(--c-brand)]" />
          <div className="text-sm font-semibold text-[var(--c-text)]">
            {stage === 'preparing'
              ? '懒懒正在通读你已写的前几章正文、抽取人设与章尾钩子…'
              : '方向已确认！正在把前文实锤与你的选择接成完整章纲草案…'}
          </div>
          <p className="max-w-md text-xs text-[var(--c-text-soft)]">
            会锁定正文的写实/奇幻水位，不越界乱加设定；生成后所有章纲都支持直接编辑。
          </p>
        </div>
      ) : stage === 'error' ? (
        <div className="flex min-h-[300px] flex-col items-center justify-center gap-3 py-8 text-center">
          <AlertTriangle size={24} className="text-amber-600" />
          <div className="text-sm font-semibold text-[var(--c-text)]">这次梳理没接上</div>
          <p className="max-w-md text-xs text-[var(--c-text-soft)]">{errorText}</p>
          <button type="button" onClick={() => void startPrepare()} className="popup-primary">
            <RefreshCw size={13} /> 重新读取前文
          </button>
        </div>
      ) : stage === 'interview' && analysis ? (
        <div className="pwi-split">
          <aside className="pwi-left">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-[var(--c-text)]">
                前 {analysis.written_count} 章正文事实（{analysis.written_chars} 字）
              </span>
              <span className="pwi-badge new">{isRevise ? '修订对齐' : '新定大纲'}</span>
            </div>
            <p className="m-0 text-[11px] leading-relaxed text-[var(--c-text-soft)]">
              这些已在正文里写实，访谈绝不重复盘问：
            </p>
            <div className="pwi-card">
              <div className="pwi-card-label">
                <Compass size={12} /> 能力与职级边界锁定
              </div>
              {analysis.world_tone}
            </div>
            {(analysis.solid_pillars?.length || analysis.weakest_pillar) && (
              <div className="pwi-card">
                <div className="pwi-card-label">支撑体检（有支撑的不废话问）</div>
                {analysis.solid_pillars && analysis.solid_pillars.length > 0 && (
                  <ul className="pwi-list mb-1.5">
                    {analysis.solid_pillars.map((item, idx) => (
                      <li key={idx}>已稳：{item}</li>
                    ))}
                  </ul>
                )}
                {analysis.weakest_pillar && (
                  <div className="text-[11.5px] font-medium text-[var(--c-brand)]">
                    当前缺口：{analysis.weakest_pillar}
                  </div>
                )}
              </div>
            )}
            <div className="pwi-card">
              <div className="pwi-card-label">主角现状</div>
              {analysis.protagonist_fact}
            </div>
            {analysis.cast_facts.length > 0 && (
              <div className="pwi-card">
                <div className="pwi-card-label">已出场配角</div>
                <ul className="pwi-list">
                  {analysis.cast_facts.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
            {analysis.hooks_and_clues.length > 0 && (
              <div className="pwi-card">
                <div className="pwi-card-label">已埋线索与章尾钩子</div>
                <ul className="pwi-list">
                  {analysis.hooks_and_clues.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
            {analysis.drift_notes.length > 0 && (
              <div className="pwi-card highlight">
                <div className="pwi-card-label">
                  <AlertTriangle size={12} /> 与原大纲偏差检测
                </div>
                <ul className="pwi-list">
                  {analysis.drift_notes.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
          </aside>

          <section className="pwi-right">
            <div className="pwi-mode-bar" role="tablist" aria-label="定纲方式">
              <button
                type="button"
                role="tab"
                aria-selected={inputMode === 'qa'}
                onClick={() => setInputMode('qa')}
                className={`pwi-mode-pill${inputMode === 'qa' ? ' on' : ''}`}
              >
                AI 缺口追问（0~{plannedSteps} 问）
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={inputMode === 'tell'}
                onClick={() => setInputMode('tell')}
                className={`pwi-mode-pill${inputMode === 'tell' ? ' on' : ''}`}
              >
                我直接告诉懒懒后续大纲/思路
              </button>
            </div>

            {inputMode === 'tell' ? (
              <div className="flex flex-1 flex-col gap-3">
                <div className="pwi-card">
                  <div className="pwi-card-label">不考选择题，直接说你的后续打算</div>
                  <div className="text-[12px] text-[var(--c-text-soft)]">
                    把第 {writtenCount + 1} 章往后的大致想法、关键反转或现成粗纲直接写在这里（几句话也行），懒懒会结合前面正文帮你顺理接成标准章纲，然后再给你看一版确认。
                  </div>
                </div>
                <textarea
                  rows={8}
                  className="pwi-input flex-1 resize-none leading-relaxed"
                  value={directPlanText}
                  onChange={(e) => setDirectPlanText(e.target.value)}
                  placeholder={`例如：\n第${writtenCount + 1}章 沈砚趁夜甩开暗哨混进义庄，和白露正面碰撞后各自试探底线；\n第${writtenCount + 2}章 两人发现少卿府暗账线索，但老瞎子在茶寮出事……`}
                />
                <div className="flex items-center justify-end gap-2">
                  <button
                    type="button"
                    disabled={!directPlanText.trim()}
                    onClick={() => void buildDraft(analysis, qaHistory, { directPlan: directPlanText })}
                    className="popup-primary"
                  >
                    <Send size={13} /> 按我说的直接整理大纲 →
                  </button>
                </div>
              </div>
            ) : (
              <>
                <div className="flex flex-1 flex-col gap-2.5 overflow-y-auto pr-1">
                  {logs.map((item, idx) => (
                    <div key={idx} className={`pwi-msg ${item.role}`}>
                      <div className="pwi-bubble bubble">{item.text}</div>
                    </div>
                  ))}
                  {question && (
                    <div className="pwi-msg ai">
                      <div className="pwi-bubble bubble border-[var(--c-brand-soft)]">
                        <div className="pwi-q-pill">
                          <Sparkles size={11} />
                          第 {stepIndex + 1} 问 · {question.focus_label}
                        </div>
                        {question.why_ask && (
                          <div className="pwi-why">为什么先问这题：{question.why_ask}</div>
                        )}
                        <div className="font-medium text-[var(--c-text)]">{question.ask}</div>
                      </div>
                    </div>
                  )}
                </div>

                {question && (
                  <div className="flex flex-col gap-2 pt-1">
                    {question.options.map((opt, idx) => (
                      <button
                        key={idx}
                        type="button"
                        disabled={turnBusy}
                        onClick={() => void submitAnswer(opt.text)}
                        className="pwi-opt"
                      >
                        <strong>{opt.text}</strong>
                        {opt.hint && <small>{opt.hint}</small>}
                      </button>
                    ))}
                    <div className="mt-1 flex items-center gap-2">
                      <input
                        className="pwi-input"
                        value={customInput}
                        disabled={turnBusy}
                        onChange={(e) => setCustomInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && !e.nativeEvent.isComposing && customInput.trim()) {
                            e.preventDefault();
                            void submitAnswer(customInput);
                          }
                        }}
                        placeholder={`不选卡也行，直接说你第 ${writtenCount + 1} 章打算怎么写（说清楚就会直接出大纲）…`}
                      />
                      <button
                        type="button"
                        disabled={turnBusy || !customInput.trim()}
                        onClick={() => void submitAnswer(customInput)}
                        className="popup-primary shrink-0 px-3 py-2"
                      >
                        {turnBusy ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />}
                        回答
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      ) : stage === 'draft' && draft && analysis ? (
        <div className="pwi-split">
          <aside className="pwi-left">
            <div className="text-xs font-bold text-[var(--c-text)]">已敲定的方向与同步设定</div>
            {directPlanText.trim() && (
              <div className="pwi-card">
                <div className="pwi-card-label">你提供的后续大纲思路</div>
                <div className="whitespace-pre-wrap">{directPlanText.trim()}</div>
              </div>
            )}
            {qaHistory.map((item, idx) => (
              <div key={idx} className="pwi-card">
                <div className="pwi-card-label">第 {idx + 1} 问决策</div>
                <div>{item.answer}</div>
              </div>
            ))}
            <div className="pwi-card">
              <div className="pwi-card-label">后续主线总述（可微调）</div>
              <textarea
                rows={4}
                className="pwi-input mt-1 resize-none"
                value={draft.full_story_note}
                onChange={(e) => setDraft({ ...draft, full_story_note: e.target.value })}
              />
            </div>
            {draft.cast_updates.length > 0 && (
              <div className="pwi-card">
                <div className="pwi-card-label">角色状态同步</div>
                <ul className="pwi-list">
                  {draft.cast_updates.map((c, idx) => (
                    <li key={idx}>
                      <strong>{c.name}</strong>（{c.role}）：{c.state}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div className="pwi-card">
              <div className="pwi-card-label">底线原则</div>
              前 {analysis.written_count} 章正文一字不改；以下章纲可直接点击改名或加减章节，确认后写入大纲与蓝图。
            </div>
          </aside>

          <section className="pwi-right">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-[var(--c-text-soft)]">分卷名</span>
                <input
                  className="pwi-input w-44 font-semibold"
                  value={draft.volume_title}
                  onChange={(e) => setDraft({ ...draft, volume_title: e.target.value })}
                />
              </div>
              <div className="flex flex-1 items-center gap-1.5 min-w-[260px]">
                <input
                  className="pwi-input"
                  value={revisionNote}
                  onChange={(e) => setRevisionNote(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.nativeEvent.isComposing && revisionNote.trim()) {
                      e.preventDefault();
                      const note = revisionNote.trim();
                      setRevisionNote('');
                      void buildDraft(analysis, qaHistory, { note, baseDraft: draft });
                    }
                  }}
                  placeholder="看完哪章不对？直接告诉懒懒怎么改（保留你手改过的其他章）…"
                />
                <button
                  type="button"
                  disabled={!revisionNote.trim()}
                  onClick={() => {
                    const note = revisionNote.trim();
                    setRevisionNote('');
                    void buildDraft(analysis, qaHistory, { note, baseDraft: draft });
                  }}
                  className="popup-secondary shrink-0 px-2.5 py-1.5 text-xs"
                >
                  <RefreshCw size={12} /> 告诉懒懒改稿
                </button>
              </div>
            </div>

            <div className="flex flex-col gap-2">
              {draft.chapters.map((ch, idx) => {
                const badge = STATUS_META[ch.status];
                return (
                  <div key={`${ch.chapter_number}-${idx}`} className="pwi-card flex flex-col gap-1.5">
                    <div className="flex items-center gap-2">
                      <span className={`pwi-badge ${badge.className}`}>{badge.label}</span>
                      <input
                        className="pwi-input flex-1 font-semibold"
                        value={ch.title}
                        onChange={(e) => {
                          const next = [...draft.chapters];
                          next[idx] = { ...ch, title: e.target.value };
                          setDraft({ ...draft, chapters: next });
                        }}
                      />
                      {ch.status !== 'written' && (
                        <button
                          type="button"
                          title="删除这一章规划"
                          onClick={() => {
                            const next = draft.chapters.filter((_, i) => i !== idx);
                            setDraft({ ...draft, chapters: next });
                          }}
                          className="text-[var(--c-text-mute)] hover:text-rose-600"
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                    <textarea
                      rows={2}
                      className="pwi-input resize-none"
                      value={ch.summary}
                      onChange={(e) => {
                        const next = [...draft.chapters];
                        next[idx] = { ...ch, summary: e.target.value };
                        setDraft({ ...draft, chapters: next });
                      }}
                    />
                    {ch.reason && (
                      <div className="flex items-center gap-1 text-[11px] text-[var(--c-text-soft)]">
                        <ArrowRight size={11} className="shrink-0 text-[var(--c-brand)]" />
                        <span>{ch.reason}</span>
                      </div>
                    )}
                  </div>
                );
              })}

              <button
                type="button"
                onClick={() => {
                  const nextNo = (draft.chapters[draft.chapters.length - 1]?.chapter_number ?? writtenCount) + 1;
                  setDraft({
                    ...draft,
                    chapters: [
                      ...draft.chapters,
                      {
                        chapter_number: nextNo,
                        title: `第${nextNo}章`,
                        summary: '',
                        status: 'new',
                        reason: '手动追加章节规划',
                      },
                    ],
                  });
                }}
                className="popup-secondary self-start text-xs"
              >
                <Plus size={13} /> 再追加一章规划
              </button>
            </div>
          </section>
        </div>
      ) : null}
    </AppModal>
  );
}
