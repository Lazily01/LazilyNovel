/**
 * v2 写章流程面板：写前短细纲（≤6 条可编辑 + 先确认/一键直出）与举证审稿（原文定位 + 单段 Diff）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Check,
  CheckCircle2,
  Crosshair,
  FileSearch,
  ListOrdered,
  Loader2,
  Plus,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  Wand2,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  generateShortOutline,
  refineParagraphForFinding,
  reviewChapterEvidence,
  SHORT_OUTLINE_TAGS,
  streamV2Draft,
  type EvidenceFinding,
  type EvidenceRefineResponse,
  type EvidenceReviewResponse,
  type HygieneWarning,
  type ShortOutlineItem,
  type ShortOutlineTag,
} from '../../lib/api/chapterV2';
import { errorMessage } from '../../lib/errors';
import { useAssistantStore } from './assistantStore';
import './chapter-v2.css';

const CAT_LABEL: Record<string, string> = {
  continuity: '连续性',
  character: '人物状态',
  blueprint: '章纲目标',
  recap: '重复回演',
  logic: '逻辑因果',
  pass: '通过',
};

const SEV_LABEL: Record<string, string> = {
  error: '冲突',
  warning: '提醒',
  pass: '通过',
};

function outlineStorageKey(storyId: number, chapterNumber: number): string {
  return `lazily.v2.outline.${storyId}.${chapterNumber}`;
}

function loadSavedOutline(storyId: number, chapterNumber: number): ShortOutlineItem[] {
  try {
    const raw = localStorage.getItem(outlineStorageKey(storyId, chapterNumber));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.slice(0, 6) : [];
  } catch {
    return [];
  }
}

function saveOutlineLocal(storyId: number, chapterNumber: number, items: ShortOutlineItem[]): void {
  try {
    localStorage.setItem(outlineStorageKey(storyId, chapterNumber), JSON.stringify(items.slice(0, 6)));
  } catch {
    /* ignore storage quota */
  }
}

interface Props {
  mode: 'outline' | 'review';
  storyId: number;
  chapterNumber: number | null;
  getChapterContent?: () => string;
  onWriteStart?: (chapterNumber: number | null) => void;
  onWriteDelta?: (text: string) => void;
  onWriteEnd?: (reload?: boolean) => void;
  onCommitDraft?: (chapterNumber: number, plainText: string) => void;
  onLocateQuote?: (quote: string) => void;
  onApplyParagraphDiff?: (before: string, after: string) => boolean;
}

interface DiffState {
  candidate?: EvidenceRefineResponse;
  loading?: boolean;
  adopted?: boolean;
}

export default function ChapterV2Panel({
  mode,
  storyId,
  chapterNumber,
  getChapterContent,
  onWriteStart,
  onWriteDelta,
  onWriteEnd,
  onCommitDraft,
  onLocateQuote,
  onApplyParagraphDiff,
}: Props) {
  const draftMode = useAssistantStore((s) => s.draftMode);
  const setDraftMode = useAssistantStore((s) => s.setDraftMode);
  const outlineTriggerNonce = useAssistantStore((s) => s.outlineTriggerNonce);

  const [items, setItems] = useState<ShortOutlineItem[]>([]);
  const [upcomingPreview, setUpcomingPreview] = useState('');
  const [guidance, setGuidance] = useState('');
  const [planning, setPlanning] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [hygiene, setHygiene] = useState<HygieneWarning[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  const lastTriggerRef = useRef(0);

  // 举证审稿状态
  const [reviewing, setReviewing] = useState(false);
  const [review, setReview] = useState<EvidenceReviewResponse | null>(null);
  const [ignoredIds, setIgnoredIds] = useState<Record<string, boolean>>({});
  const [diffMap, setDiffMap] = useState<Record<string, DiffState>>({});

  // 切书或切章时加载该章本地草稿细纲，并清空旧章审稿结果
  useEffect(() => {
    if (chapterNumber == null) {
      setItems([]);
      setReview(null);
      setHygiene([]);
      setUpcomingPreview('');
      return;
    }
    setItems(loadSavedOutline(storyId, chapterNumber));
    setUpcomingPreview('');
    setHygiene([]);
    setReview(null);
    setIgnoredIds({});
    setDiffMap({});
  }, [storyId, chapterNumber]);

  const persistItems = useCallback((next: ShortOutlineItem[]) => {
    setItems(next);
    if (chapterNumber != null) saveOutlineLocal(storyId, chapterNumber, next);
  }, [storyId, chapterNumber]);

  const handleGenerateOutline = useCallback(async () => {
    if (chapterNumber == null || planning) return;
    setPlanning(true);
    try {
      const res = await generateShortOutline(storyId, chapterNumber, guidance.trim());
      persistItems(res.items.slice(0, 6));
      setUpcomingPreview(res.upcoming_preview || '');
      toast.success(`已生成第 ${chapterNumber} 章短细纲（${res.items.length} 条）`);
    } catch (err) {
      toast.error(errorMessage(err, '生成短细纲失败'));
    } finally {
      setPlanning(false);
    }
  }, [chapterNumber, guidance, persistItems, planning, storyId]);

  // 蓝图弹窗「带去生成短细纲」触发
  useEffect(() => {
    if (outlineTriggerNonce <= 0 || outlineTriggerNonce === lastTriggerRef.current) return;
    lastTriggerRef.current = outlineTriggerNonce;
    if (chapterNumber != null && loadSavedOutline(storyId, chapterNumber).length === 0) {
      void handleGenerateOutline();
    }
  }, [outlineTriggerNonce, chapterNumber, storyId, handleGenerateOutline]);

  const handleAddItem = () => {
    if (items.length >= 6) return;
    const next: ShortOutlineItem[] = [
      ...items,
      { id: `so-local-${Date.now()}`, tag: '行动转折', text: '' },
    ];
    persistItems(next);
  };

  const handleUpdateItem = (id: string, patch: Partial<ShortOutlineItem>) => {
    persistItems(items.map((it) => (it.id === id ? { ...it, ...patch } : it)));
  };

  const handleRemoveItem = (id: string) => {
    persistItems(items.filter((it) => it.id !== id));
  };

  const handleStopDraft = () => {
    abortRef.current?.abort();
    abortRef.current = null;
  };

  const handleRunDraft = async (skipOutline = false) => {
    if (chapterNumber == null || drafting) return;
    const controller = new AbortController();
    abortRef.current = controller;
    setDrafting(true);
    setHygiene([]);
    onWriteStart?.(chapterNumber);
    try {
      const result = await streamV2Draft(storyId, chapterNumber, {
        shortOutline: skipOutline ? [] : items.filter((it) => it.text.trim()),
        guidance: guidance.trim(),
        signal: controller.signal,
        onDelta: (delta) => onWriteDelta?.(delta),
      });
      setHygiene(result.hygiene);
      onWriteEnd?.(false);
      if (result.text.trim()) {
        onCommitDraft?.(chapterNumber, result.text);
        toast.success(`第 ${chapterNumber} 章直出完成`, {
          description: result.hygiene.length > 0 ? `有 ${result.hygiene.length} 条卫生提醒待查看` : '可直接切换「举证审稿」核查连续性',
        });
      }
    } catch (err) {
      onWriteEnd?.(true);
      if (controller.signal.aborted) {
        toast.info('已停止生成，编辑器已恢复');
      } else {
        toast.error(errorMessage(err, '单次直出失败'));
      }
    } finally {
      abortRef.current = null;
      setDrafting(false);
    }
  };

  const handleRunReview = async () => {
    if (chapterNumber == null || reviewing) return;
    const liveText = (getChapterContent?.() ?? '').trim();
    if (liveText.length < 40) {
      toast.info('当前正文过短，请先写一段或直出后再审稿');
      return;
    }
    setReviewing(true);
    setIgnoredIds({});
    setDiffMap({});
    try {
      const res = await reviewChapterEvidence(storyId, chapterNumber, liveText);
      setReview(res);
      setHygiene(res.hygiene || []);
      const issueCount = res.findings.filter((f) => f.severity !== 'pass').length;
      if (issueCount === 0) toast.success('举证审稿通过：未发现客观矛盾');
      else toast.info(`举证审稿完成：检出 ${issueCount} 处待核对`);
    } catch (err) {
      toast.error(errorMessage(err, '举证审稿失败'));
    } finally {
      setReviewing(false);
    }
  };

  const handleGenerateDiff = async (finding: EvidenceFinding) => {
    if (chapterNumber == null) return;
    const liveText = getChapterContent?.() ?? '';
    setDiffMap((prev) => ({ ...prev, [finding.id]: { ...prev[finding.id], loading: true } }));
    try {
      const candidate = await refineParagraphForFinding(storyId, chapterNumber, {
        content: liveText,
        quote: finding.quote,
        description: finding.description,
        suggestion: finding.suggestion,
      });
      setDiffMap((prev) => ({ ...prev, [finding.id]: { candidate, loading: false, adopted: false } }));
    } catch (err) {
      setDiffMap((prev) => ({ ...prev, [finding.id]: { ...prev[finding.id], loading: false } }));
      toast.error(errorMessage(err, '生成单段修改对比失败'));
    }
  };

  const handleAdoptDiff = (findingId: string, candidate: EvidenceRefineResponse) => {
    const ok = onApplyParagraphDiff?.(candidate.before, candidate.after) ?? false;
    if (!ok) {
      toast.error('当前正文已变动，未能定位原段落，请重新审稿');
      return;
    }
    setDiffMap((prev) => ({ ...prev, [findingId]: { candidate, adopted: true } }));
    toast.success('已采纳该段修改（仅改此段，其余保持原样）');
  };

  const handleRevertDiff = (findingId: string, candidate: EvidenceRefineResponse) => {
    const ok = onApplyParagraphDiff?.(candidate.after, candidate.before) ?? false;
    if (!ok) {
      toast.error('未能找到已替换段落，可按 Ctrl+Z 撤回');
      return;
    }
    setDiffMap((prev) => ({ ...prev, [findingId]: { candidate, adopted: false } }));
    toast.info('已撤回该段修改');
  };

  if (chapterNumber == null) {
    return (
      <div className="cv2-panel">
        <div className="cv2-scroll">
          <div className="cv2-empty">请先在左侧打开一个章节。</div>
        </div>
      </div>
    );
  }

  if (mode === 'outline') {
    return (
      <div className="cv2-panel" aria-label="写前短细纲">
        <div className="cv2-scroll">
          <div className="cv2-head">
            <div>
              <div className="cv2-title">写前短细纲</div>
              <div className="cv2-sub">第 {chapterNumber} 章 · 最多 6 条（计划 ≠ 已发生事实）</div>
            </div>
            <button type="button" className="cv2-btn" disabled={planning || drafting} onClick={() => void handleGenerateOutline()}>
              {planning ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}
              {items.length > 0 ? '重拟细纲' : '生成细纲'}
            </button>
          </div>

          {upcomingPreview && (
            <div className="cv2-spoiler-note">
              <b>防剧透参考（只控节奏，不提前写）：</b>
              <div className="cv2-spoiler-lines">{upcomingPreview}</div>
            </div>
          )}

          {items.length === 0 ? (
            <div className="cv2-empty">
              <ListOrdered size={18} className="mx-auto mb-1.5 opacity-60" />
              先生成 3~6 条精简要点，删改确认后再单次直出整章；也可切换下方「一键直出」跳过确认。
            </div>
          ) : (
            <div className="cv2-bullet-list">
              {items.map((it) => (
                <div className="cv2-bullet" key={it.id}>
                  <div className="cv2-bullet-top">
                    <select
                      className="cv2-tag-select"
                      aria-label="要点类型"
                      value={it.tag}
                      onChange={(e) => handleUpdateItem(it.id, { tag: e.target.value as ShortOutlineTag })}
                    >
                      {SHORT_OUTLINE_TAGS.map((tag) => (
                        <option key={tag} value={tag}>{tag}</option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="cv2-icon-del"
                      title="删除此条"
                      aria-label="删除细纲要点"
                      onClick={() => handleRemoveItem(it.id)}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                  <textarea
                    className="cv2-bullet-input"
                    value={it.text}
                    rows={2}
                    maxLength={200}
                    placeholder="用一句话写清动作、状态变化或避让边界"
                    onChange={(e) => handleUpdateItem(it.id, { text: e.target.value })}
                  />
                </div>
              ))}
            </div>
          )}

          {items.length < 6 && (
            <button type="button" className="cv2-btn sm self-start" onClick={handleAddItem}>
              <Plus size={12} /> 添加一条（{items.length}/6）
            </button>
          )}

          <label className="cv2-guidance-label">
            <span>本章补充要求（可选）</span>
            <textarea
              className="cv2-guidance-input"
              rows={2}
              value={guidance}
              placeholder="如：节奏紧凑些、结尾留在对方推门那一刻"
              onChange={(e) => setGuidance(e.target.value)}
            />
          </label>

          {hygiene.length > 0 && (
            <div className="cv2-hygiene" role="status">
              <strong>后台卫生提醒（未自动改写正文）：</strong>
              <ul>
                {hygiene.map((w, idx) => <li key={`${w.code}-${idx}`}>{w.message}</li>)}
              </ul>
            </div>
          )}
        </div>

        <div className="cv2-footer">
          <div className="cv2-mode-row">
            <span>生成模式</span>
            <div className="cv2-seg" role="group" aria-label="生成模式">
              <button
                type="button"
                className={draftMode === 'confirm' ? 'on' : ''}
                onClick={() => setDraftMode('confirm')}
              >
                先确认细纲
              </button>
              <button
                type="button"
                className={draftMode === 'direct' ? 'on' : ''}
                onClick={() => setDraftMode('direct')}
              >
                一键直出
              </button>
            </div>
          </div>
          {drafting ? (
            <button type="button" className="cv2-btn danger w-full" onClick={handleStopDraft}>
              <Square size={12} /> 停止直出
            </button>
          ) : (
            <button
              type="button"
              className="cv2-btn primary w-full"
              disabled={planning}
              onClick={() => void handleRunDraft(draftMode === 'direct')}
            >
              <Wand2 size={13} />
              {draftMode === 'direct' ? `一键直出第 ${chapterNumber} 章正文` : `按此细纲直出第 ${chapterNumber} 章`}
            </button>
          )}
        </div>
      </div>
    );
  }

  // 举证审稿视图
  const errorCount = review?.findings.filter((f) => f.severity === 'error' && !ignoredIds[f.id]).length ?? 0;
  const warnCount = review?.findings.filter((f) => f.severity === 'warning' && !ignoredIds[f.id]).length ?? 0;
  const summaryTone = !review ? '' : errorCount > 0 ? 'error' : warnCount === 0 ? 'pass' : '';

  return (
    <div className="cv2-panel" aria-label="举证审稿">
      <div className="cv2-scroll">
        <div className="cv2-head">
          <div>
            <div className="cv2-title">举证审稿</div>
            <div className="cv2-sub">只查事实 / 因果 / 承接矛盾，不做文风打分</div>
          </div>
          <button type="button" className="cv2-btn primary" disabled={reviewing} onClick={() => void handleRunReview()}>
            {reviewing ? <Loader2 size={12} className="animate-spin" /> : <FileSearch size={12} />}
            {review ? '重新审稿' : '开始审稿'}
          </button>
        </div>

        {!review && !reviewing && (
          <div className="cv2-empty">
            <FileSearch size={18} className="mx-auto mb-1.5 opacity-60" />
            点击「开始审稿」对照前文原文、章节设计卡与人物状态，每条问题必须附原文证据，支持定位与单段 Diff 采纳。
          </div>
        )}

        {review && (
          <>
            <div className={`cv2-summary ${summaryTone}`}>
              {summaryTone === 'pass' && <CheckCircle2 size={14} className="shrink-0" />}
              <span className="min-w-0 flex-1">
                {review.summary}
                {review.dropped_unverified > 0 ? `（已过滤 ${review.dropped_unverified} 条无原文依据的提示）` : ''}
              </span>
            </div>

            {review.findings.map((f) => {
              const ignored = Boolean(ignoredIds[f.id]);
              const diffState = diffMap[f.id];
              const isPass = f.severity === 'pass';
              return (
                <article key={f.id} className={`cv2-finding sev-${f.severity}${ignored ? ' ignored' : ''}`}>
                  <div className="cv2-finding-head">
                    <span className={`cv2-badge ${f.severity}`}>{SEV_LABEL[f.severity] ?? f.severity}</span>
                    <span className="cv2-cat">{CAT_LABEL[f.category] ?? f.category}</span>
                    <span className="cv2-finding-title">{f.title}</span>
                  </div>
                  {f.quote && (
                    <blockquote className="cv2-quote">“{f.quote}”</blockquote>
                  )}
                  <div className="cv2-desc">{f.description}</div>
                  {f.suggestion && <div className="cv2-suggest">建议：{f.suggestion}</div>}

                  {!isPass && !ignored && (
                    <div className="cv2-actions">
                      {f.quote && onLocateQuote && (
                        <button type="button" className="cv2-btn sm" onClick={() => onLocateQuote(f.quote)}>
                          <Crosshair size={11} /> 定位原文
                        </button>
                      )}
                      {f.quote && !diffState?.candidate && (
                        <button
                          type="button"
                          className="cv2-btn sm"
                          disabled={Boolean(diffState?.loading)}
                          onClick={() => void handleGenerateDiff(f)}
                        >
                          {diffState?.loading ? <Loader2 size={11} className="animate-spin" /> : <Wand2 size={11} />}
                          生成修改对比
                        </button>
                      )}
                      <button
                        type="button"
                        className="cv2-btn sm"
                        onClick={() => setIgnoredIds((prev) => ({ ...prev, [f.id]: true }))}
                      >
                        忽略
                      </button>
                    </div>
                  )}
                  {ignored && (
                    <button
                      type="button"
                      className="cv2-btn sm self-start"
                      onClick={() => setIgnoredIds((prev) => ({ ...prev, [f.id]: false }))}
                    >
                      恢复显示
                    </button>
                  )}

                  {diffState?.candidate && (
                    <div className="cv2-diff">
                      <div className="cv2-diff-old">
                        <span className="cv2-diff-label">原段落</span>
                        {diffState.candidate.before}
                      </div>
                      <div className="cv2-diff-new">
                        <span className="cv2-diff-label">建议修改（最小变动）</span>
                        {diffState.candidate.after}
                      </div>
                      <div className="cv2-diff-ops">
                        {diffState.adopted ? (
                          <button
                            type="button"
                            className="cv2-btn sm"
                            onClick={() => handleRevertDiff(f.id, diffState.candidate!)}
                          >
                            <Undo2 size={11} /> 撤回修改
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="cv2-btn sm"
                              onClick={() => setDiffMap((prev) => ({ ...prev, [f.id]: {} }))}
                            >
                              放弃
                            </button>
                            <button
                              type="button"
                              className="cv2-btn sm primary"
                              onClick={() => handleAdoptDiff(f.id, diffState.candidate!)}
                            >
                              <Check size={11} /> 采纳此段
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  )}
                </article>
              );
            })}
          </>
        )}

        {hygiene.length > 0 && (
          <div className="cv2-hygiene" role="status">
            <strong>后台卫生提醒：</strong>
            <ul>
              {hygiene.map((w, idx) => <li key={`${w.code}-${idx}`}>{w.message}</li>)}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
