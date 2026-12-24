/**
 * v2 写章流程面板：写前短细纲（DB 持久化 + ≤6 条可编辑 + 多分支推演 + 技能弹窗）
 * 与举证审稿（版本化豁免 + 正文过期提示 + 原文定位 + 邻段/字数 Diff）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Crosshair,
  Database,
  FileSearch,
  GitBranch,
  ListOrdered,
  Loader2,
  MessageSquareQuote,
  Plus,
  RefreshCw,
  ShieldOff,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  Wand2,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  addChapterExemption,
  adjustChapterLength,
  generateShortOutline,
  generateStoryBranches,
  getV2ChapterState,
  lintProseHygiene,
  polishParagraphForSlop,
  refineParagraphForFinding,
  removeChapterExemption,
  reviewChapterEvidence,
  saveShortOutline,
  SHORT_OUTLINE_TAGS,
  streamV2Draft,
  type BranchCard,
  type ReadingReport,
  type EvidenceFinding,
  type EvidenceRefineResponse,
  type EvidenceReviewResponse,
  type HygieneWarning,
  type LengthAdjustResponse,
  type ProseLintFinding,
  type ProseLintResponse,
  type ProsePolishDiffResponse,
  type ShortOutlineItem,
  type ShortOutlineTag,
} from '../../lib/api/chapterV2';
import { listLLMEndpoints, type LLMEndpoint } from '../../lib/api/llmEndpoints';
import { errorMessage } from '../../lib/errors';
import { useAssistantStore } from './assistantStore';
import StageSkillsModal from './StageSkillsModal';
import MemoryCorrectionEditor from './MemoryCorrectionEditor';
import { ReadingCheck } from './ReadingCheck';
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

async function computeShortSha256(raw: string): Promise<string> {
  const normalized = (raw || '').trim().replace(/\r\n/g, '\n');
  if (!normalized || typeof crypto === 'undefined' || !crypto.subtle) return '';
  try {
    const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(normalized));
    return Array.from(new Uint8Array(buf))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('')
      .slice(0, 16);
  } catch {
    return '';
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
  const blueprintRevision = useAssistantStore((s) => s.blueprintRevision);
  const sessionChapterId = useAssistantStore((s) => s.session.currentChapterId);
  const onOpenCharacters = useAssistantStore((s) => s.actions.onOpenCharacters);
  const onMemoryCorrected = useAssistantStore((s) => s.actions.onMemoryCorrected);

  const [report, setReport] = useState<ReadingReport | null>(null);
  const [items, setItems] = useState<ShortOutlineItem[]>([]);
  const [upcomingPreview, setUpcomingPreview] = useState('');
  const [guidance, setGuidance] = useState('');
  const [planning, setPlanning] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [hygiene, setHygiene] = useState<HygieneWarning[]>([]);
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [stateChapterId, setStateChapterId] = useState<number | null>(null);
  const [stateSourceDigest, setStateSourceDigest] = useState('');
  const [canonNames, setCanonNames] = useState<string[]>([]);
  const [memoryTarget, setMemoryTarget] = useState<{
    name: string;
    initialText: string;
    nameOptions?: string[];
  } | null>(null);
  const [branches, setBranches] = useState<BranchCard[]>([]);
  const [branching, setBranching] = useState(false);
  const [lengthDiff, setLengthDiff] = useState<{ data?: LengthAdjustResponse; loading?: boolean; adopted?: boolean }>({});
  const [linting, setLinting] = useState(false);
  const [proseLint, setProseLint] = useState<ProseLintResponse | null>(null);
  const [ignoredLintIds, setIgnoredLintIds] = useState<Record<string, boolean>>({});
  const [polishMap, setPolishMap] = useState<Record<string, { candidate?: ProsePolishDiffResponse; loading?: boolean; adopted?: boolean }>>({});
  const abortRef = useRef<AbortController | null>(null);
  const saveTimerRef = useRef<number | null>(null);
  const lastTriggerRef = useRef(0);
  const chapterEpoch = useRef(0);
  useEffect(() => () => {
    chapterEpoch.current++;
    abortRef.current?.abort();
  }, [storyId, chapterNumber]);

  // 举证审稿状态
  const [reviewing, setReviewing] = useState(false);
  const [review, setReview] = useState<EvidenceReviewResponse | null>(null);
  const [reviewStale, setReviewStale] = useState(false);
  const [showExempted, setShowExempted] = useState(false);
  const [diffMap, setDiffMap] = useState<Record<string, DiffState>>({});
  const [textEndpoints, setTextEndpoints] = useState<LLMEndpoint[]>([]);
  const [reviewerEpId, setReviewerEpId] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    void listLLMEndpoints('text')
      .then((list) => {
        if (!cancelled && Array.isArray(list)) setTextEndpoints(list);
      })
      .catch(() => {
        /* 无权限/离线时静默降级 */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // 切书或切章时优先读取 DB 持久化状态（离线或接口未返回时回退 localStorage）
  useEffect(() => {
    if (saveTimerRef.current) {
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    setReport(null);
    setGuidance('');
    if (chapterNumber == null) {
      setItems([]);
      setReview(null);
      setReviewStale(false);
      setHygiene([]);
      setUpcomingPreview('');
      setBranches([]);
      setLengthDiff({});
      setProseLint(null);
      setIgnoredLintIds({});
      setPolishMap({});
      return;
    }
    let cancelled = false;
    setItems(loadSavedOutline(storyId, chapterNumber));
    setUpcomingPreview('');
    setHygiene([]);
    setReview(null);
    setReviewStale(false);
    setShowExempted(false);
    setDiffMap({});
    setBranches([]);
    setLengthDiff({});
    setProseLint(null);
    setIgnoredLintIds({});
    setPolishMap({});
    setStateChapterId(null);
    setStateSourceDigest('');
    setCanonNames([]);
    setMemoryTarget(null);

    void getV2ChapterState(storyId, chapterNumber)
      .then((state) => {
        if (cancelled) return;
        setReport(state.reading_report ?? null);
        if (typeof state.chapter_id === 'number') setStateChapterId(state.chapter_id);
        if (typeof state.source_digest === 'string') setStateSourceDigest(state.source_digest);
        if (Array.isArray(state.canon_names)) setCanonNames(state.canon_names);
        if (Array.isArray(state.short_outline) && state.short_outline.length > 0) {
          setItems(state.short_outline.slice(0, 6));
          saveOutlineLocal(storyId, chapterNumber, state.short_outline.slice(0, 6));
        }
        if (state.guidance) setGuidance(state.guidance);
        if (state.upcoming_preview) setUpcomingPreview(state.upcoming_preview);
        if (state.review) {
          setReview(state.review);
          if (Array.isArray(state.review.hygiene)) setHygiene(state.review.hygiene);
        }
      })
      .catch(() => {
        /* 接口离线时保留本地细纲 */
      });

    return () => {
      cancelled = true;
    };
  }, [storyId, chapterNumber, blueprintRevision]);

  // 正文变化后标记审稿快照是否过期（通过 prose_sha256）
  useEffect(() => {
    if (!review?.prose_sha256 || !getChapterContent) {
      setReviewStale(false);
      return;
    }
    let cancelled = false;
    const live = getChapterContent();
    void computeShortSha256(live).then((hash) => {
      if (!cancelled && hash) setReviewStale(hash !== review.prose_sha256);
    });
    return () => {
      cancelled = true;
    };
  }, [review, getChapterContent, mode]);

  const scheduleSaveOutline = useCallback((nextItems: ShortOutlineItem[], nextGuidance?: string, nextPreview?: string) => {
    if (chapterNumber == null) return;
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    saveTimerRef.current = window.setTimeout(() => {
      void saveShortOutline(storyId, chapterNumber, {
        items: nextItems,
        guidance: nextGuidance,
        upcoming_preview: nextPreview,
      }).catch(() => {
        /* localStorage 已兜底，静默降级不打断编辑 */
      });
    }, 450);
  }, [storyId, chapterNumber]);

  useEffect(() => () => {
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
  }, []);

  const persistItems = useCallback((next: ShortOutlineItem[]) => {
    setItems(next);
    if (chapterNumber != null) {
      saveOutlineLocal(storyId, chapterNumber, next);
      scheduleSaveOutline(next, guidance, upcomingPreview || undefined);
    }
  }, [storyId, chapterNumber, guidance, upcomingPreview, scheduleSaveOutline]);

  const handleGenerateOutline = useCallback(async () => {
    if (chapterNumber == null || planning) return;
    const epoch = chapterEpoch.current;
    setPlanning(true);
    try {
      const res = await generateShortOutline(storyId, chapterNumber, guidance.trim());
      if (epoch !== chapterEpoch.current) return;
      const next = res.items.slice(0, 6);
      setItems(next);
      saveOutlineLocal(storyId, chapterNumber, next);
      setUpcomingPreview(res.upcoming_preview || '');
      toast.success(`已生成第 ${chapterNumber} 章短细纲（${res.items.length} 条）`);
    } catch (err) {
      toast.error(errorMessage(err, '生成短细纲失败'));
    } finally {
      setPlanning(false);
    }
  }, [chapterNumber, guidance, planning, storyId]);

  const handleGenerateBranches = useCallback(async () => {
    if (chapterNumber == null || branching) return;
    const epoch = chapterEpoch.current;
    setBranching(true);
    try {
      const avoid = branches.map((b) => b.label).filter(Boolean);
      const res = await generateStoryBranches(storyId, chapterNumber, {
        guidance: guidance.trim(),
        avoid_labels: avoid,
      });
      if (epoch !== chapterEpoch.current) return;
      setBranches(res.branches || []);
      toast.success(`已推演 ${res.branches?.length ?? 0} 条本章走向`);
    } catch (err) {
      toast.error(errorMessage(err, '推演走向失败'));
    } finally {
      setBranching(false);
    }
  }, [branches, branching, chapterNumber, guidance, storyId]);

  const handleAdoptBranch = (branch: BranchCard) => {
    const next = (branch.bullets || []).slice(0, 6);
    if (!next.length) return;
    persistItems(next);
    setBranches([]);
    toast.success(`已采用「${branch.label}」作为短细纲`);
  };

  // 蓝图弹窗或空白章 CTA「带去生成短细纲」触发
  useEffect(() => {
    if (outlineTriggerNonce <= 0 || outlineTriggerNonce === lastTriggerRef.current) return;
    lastTriggerRef.current = outlineTriggerNonce;
    if (chapterNumber != null && items.length === 0 && loadSavedOutline(storyId, chapterNumber).length === 0) {
      void handleGenerateOutline();
    }
  }, [outlineTriggerNonce, chapterNumber, storyId, items.length, handleGenerateOutline]);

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
    setLengthDiff({});
    onWriteStart?.(chapterNumber);
    try {
      const result = await streamV2Draft(storyId, chapterNumber, {
        shortOutline: skipOutline ? [] : items.filter((it) => it.text.trim()),
        guidance: guidance.trim(),
        signal: controller.signal,
        onDelta: (delta) => onWriteDelta?.(delta),
      });
      if (controller.signal.aborted) throw new Error('已停止生成');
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
    const epoch = chapterEpoch.current;
    setReviewing(true);
    setDiffMap({});
    setLengthDiff({});
    try {
      const res = await reviewChapterEvidence(storyId, chapterNumber, liveText, reviewerEpId);
      if (epoch !== chapterEpoch.current) return;
      setReview(res);
      setReviewStale(false);
      setHygiene(res.hygiene || []);
      const issueCount = res.findings.filter((f) => f.severity !== 'pass' && !f.exempted).length;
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
    const epoch = chapterEpoch.current;
    const liveText = getChapterContent?.() ?? '';
    setDiffMap((prev) => ({ ...prev, [finding.id]: { ...prev[finding.id], loading: true } }));
    try {
      const candidate = await refineParagraphForFinding(storyId, chapterNumber, {
        content: liveText,
        quote: finding.quote,
        description: finding.description,
        suggestion: finding.suggestion,
      });
      if (epoch !== chapterEpoch.current) return;
      setDiffMap((prev) => ({ ...prev, [finding.id]: { candidate, loading: false, adopted: false } }));
    } catch (err) {
      if (epoch !== chapterEpoch.current) return;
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
    setReviewStale(true);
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

  const handleExemptFinding = async (finding: EvidenceFinding) => {
    if (chapterNumber == null) return;
    try {
      const res = await addChapterExemption(storyId, chapterNumber, {
        category: finding.category,
        quote: finding.quote,
        title: finding.title,
      });
      setReview((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          findings: prev.findings.map((f) => (
            f.id === finding.id
              ? { ...f, exemption_key: res.key, exempted: true, exempted_stale: false }
              : f
          )),
        };
      });
      toast.success('已豁免此条提醒（后续重新审稿将自动沿用）');
    } catch {
      // 离线/单测兜底仅在当前视图隐藏
      setReview((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          findings: prev.findings.map((f) => (f.id === finding.id ? { ...f, exempted: true } : f)),
        };
      });
    }
  };

  const handleRestoreFinding = async (finding: EvidenceFinding) => {
    if (chapterNumber == null) return;
    try {
      if (finding.exemption_key) {
        await removeChapterExemption(storyId, chapterNumber, finding.exemption_key);
      }
    } catch {
      /* ignore offline */
    }
    setReview((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        findings: prev.findings.map((f) => (f.id === finding.id ? { ...f, exempted: false, exempted_stale: false } : f)),
      };
    });
  };

  const handleAdjustLength = async (direction: 'expand' | 'trim') => {
    if (chapterNumber == null || lengthDiff.loading) return;
    const epoch = chapterEpoch.current;
    const liveText = (getChapterContent?.() ?? '').trim();
    if (liveText.length < 80) {
      toast.info('当前正文过短，暂无法生成局部字数微调');
      return;
    }
    setLengthDiff({ loading: true });
    try {
      const data = await adjustChapterLength(storyId, chapterNumber, {
        content: liveText,
        direction,
      });
      if (epoch !== chapterEpoch.current) return;
      setLengthDiff({ data, loading: false, adopted: false });
    } catch (err) {
      if (epoch !== chapterEpoch.current) return;
      setLengthDiff({ loading: false });
      toast.error(errorMessage(err, '生成字数微调对比失败'));
    }
  };

  const handleRunProseLint = async () => {
    if (chapterNumber == null || linting) return;
    const epoch = chapterEpoch.current;
    const liveText = (getChapterContent?.() ?? '').trim();
    if (liveText.length < 20) {
      toast.info('当前正文过短，暂无法扫描套话');
      return;
    }
    setLinting(true);
    setIgnoredLintIds({});
    setPolishMap({});
    try {
      const res = await lintProseHygiene(storyId, chapterNumber, liveText);
      if (epoch !== chapterEpoch.current) return;
      setProseLint(res);
      if (res.findings.length === 0) toast.success('未检出明显跨章复读或高频套话');
      else toast.info(`扫出 ${res.findings.length} 处可打磨表达`);
    } catch (err) {
      if (epoch !== chapterEpoch.current) return;
      toast.error(errorMessage(err, '扫描表达套话失败'));
    } finally {
      if (epoch === chapterEpoch.current) setLinting(false);
    }
  };

  const handleGeneratePolishDiff = async (finding: ProseLintFinding) => {
    if (chapterNumber == null) return;
    const epoch = chapterEpoch.current;
    const liveText = getChapterContent?.() ?? '';
    setPolishMap((prev) => ({ ...prev, [finding.id]: { loading: true } }));
    try {
      const candidate = await polishParagraphForSlop(storyId, chapterNumber, {
        content: liveText,
        quote: finding.quote,
        reason: finding.reason,
      });
      if (epoch !== chapterEpoch.current) return;
      setPolishMap((prev) => ({ ...prev, [finding.id]: { candidate, loading: false, adopted: false } }));
    } catch (err) {
      if (epoch !== chapterEpoch.current) return;
      setPolishMap((prev) => ({ ...prev, [finding.id]: { loading: false } }));
      toast.error(errorMessage(err, '生成局部微修对比失败'));
    }
  };

  const handleAdoptPolish = (findingId: string, candidate: ProsePolishDiffResponse) => {
    const ok = onApplyParagraphDiff?.(candidate.before, candidate.after) ?? false;
    if (!ok) {
      toast.error('当前正文已变动，未能定位原段落，请重新扫描');
      return;
    }
    setPolishMap((prev) => ({ ...prev, [findingId]: { candidate, adopted: true } }));
    toast.success('已采纳局部表达微修');
  };

  const handleRevertPolish = (findingId: string, candidate: ProsePolishDiffResponse) => {
    const ok = onApplyParagraphDiff?.(candidate.after, candidate.before) ?? false;
    if (!ok) {
      toast.error('未能找到已替换段落，可按 Ctrl+Z 撤回');
      return;
    }
    setPolishMap((prev) => ({ ...prev, [findingId]: { candidate, adopted: false } }));
    toast.info('已撤回局部表达微修');
  };

  const handleAdoptLengthDiff = () => {
    const d = lengthDiff.data;
    if (!d) return;
    const ok = onApplyParagraphDiff?.(d.before, d.after) ?? false;
    if (!ok) {
      toast.error('当前正文已变动，未能定位待调整段落');
      return;
    }
    setLengthDiff({ data: d, adopted: true });
    toast.success(d.direction === 'expand' ? '已采纳局部扩写' : '已采纳局部精简');
  };

  const handleRevertLengthDiff = () => {
    const d = lengthDiff.data;
    if (!d) return;
    const ok = onApplyParagraphDiff?.(d.after, d.before) ?? false;
    if (!ok) {
      toast.error('未能找到已替换段落，可按 Ctrl+Z 撤回');
      return;
    }
    setLengthDiff({ data: d, adopted: false });
    toast.info('已撤回字数微调');
  };

  const renderHygieneBox = () => {
    if (hygiene.length === 0) return null;
    const lengthHint = hygiene.find((w) => w.code === 'short_draft' || w.code === 'long_draft');
    const dir: 'expand' | 'trim' | null = lengthHint
      ? (lengthHint.code === 'short_draft' ? 'expand' : 'trim')
      : null;
    return (
      <div className="cv2-hygiene" role="status">
        <strong>后台卫生提醒（未自动改写正文）：</strong>
        <ul>
          {hygiene.map((w, idx) => <li key={`${w.code}-${idx}`}>{w.message}</li>)}
        </ul>
        {dir && getChapterContent && onApplyParagraphDiff && (
          <div className="cv2-hygiene-ops">
            <button
              type="button"
              className="cv2-btn sm"
              disabled={Boolean(lengthDiff.loading)}
              onClick={() => void handleAdjustLength(dir)}
            >
              {lengthDiff.loading ? <Loader2 size={11} className="animate-spin" /> : <Wand2 size={11} />}
              {dir === 'expand' ? '生成局部扩写对比' : '生成局部精简对比'}
            </button>
          </div>
        )}
        {lengthDiff.data && (
          <div className="cv2-diff mt-2">
            <div className="cv2-diff-old">
              <span className="cv2-diff-label">原段落（{lengthDiff.data.current_words} → 目标约 {lengthDiff.data.target_words} 字）</span>
              {lengthDiff.data.before}
            </div>
            <div className="cv2-diff-new">
              <span className="cv2-diff-label">{lengthDiff.data.note}</span>
              {lengthDiff.data.after}
            </div>
            <div className="cv2-diff-ops">
              {lengthDiff.adopted ? (
                <button type="button" className="cv2-btn sm" onClick={handleRevertLengthDiff}>
                  <Undo2 size={11} /> 撤回微调
                </button>
              ) : (
                <>
                  <button type="button" className="cv2-btn sm" onClick={() => setLengthDiff({})}>放弃</button>
                  <button type="button" className="cv2-btn sm primary" onClick={handleAdoptLengthDiff}>
                    <Check size={11} /> 采纳此段
                  </button>
                </>
              )}
            </div>
          </div>
        )}
      </div>
    );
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
              <div className="cv2-sub">第 {chapterNumber} 章 · 最多 6 条（自动保存 · 计划 ≠ 事实）</div>
            </div>
            <div className="cv2-head-actions">
              {onOpenCharacters && (
                <button
                  type="button"
                  className="cv2-btn sm"
                  title="打开统一角色面板编辑人设与说话声线"
                  aria-label="角色声线"
                  onClick={() => onOpenCharacters()}
                >
                  <MessageSquareQuote size={11} /> 角色声线
                </button>
              )}
              <button
                type="button"
                className="cv2-btn sm"
                title="管理分阶段纯提示词技能"
                aria-label="分阶段技能"
                onClick={() => setSkillsOpen(true)}
              >
                <SlidersHorizontal size={11} /> 技能
              </button>
              <button
                type="button"
                className="cv2-btn sm"
                disabled={branching || planning || drafting}
                onClick={() => void handleGenerateBranches()}
              >
                {branching ? <Loader2 size={11} className="animate-spin" /> : <GitBranch size={11} />}
                {branches.length > 0 ? '换一批' : '推演走向'}
              </button>
              <button type="button" className="cv2-btn sm" disabled={planning || drafting} onClick={() => void handleGenerateOutline()}>
                {planning ? <Loader2 size={11} className="animate-spin" /> : <Sparkles size={11} />}
                {items.length > 0 ? '重拟' : '生成细纲'}
              </button>
            </div>
          </div>

          {branches.length > 0 && (
            <div className="cv2-branch-list" aria-label="走向推演方案">
              {branches.map((b) => (
                <div className="cv2-branch-card" key={b.id}>
                  <div className="cv2-branch-head">
                    <strong>{b.label}</strong>
                    <button type="button" className="cv2-btn sm primary" onClick={() => handleAdoptBranch(b)}>
                      采用此走向
                    </button>
                  </div>
                  <div className="cv2-branch-line">{b.summary}</div>
                  {b.twist && <div className="cv2-branch-meta">转折：{b.twist}</div>}
                  {b.ending_hook && <div className="cv2-branch-meta">钩子：{b.ending_hook}</div>}
                  {b.risk && <div className="cv2-branch-risk">留意：{b.risk}</div>}
                </div>
              ))}
            </div>
          )}

          {upcomingPreview && (
            <div className="cv2-spoiler-note">
              <b>防剧透参考（只控节奏，不提前写）：</b>
              <div className="cv2-spoiler-lines">{upcomingPreview}</div>
            </div>
          )}

          {items.length === 0 ? (
            <div className="cv2-empty">
              <ListOrdered size={18} className="mx-auto mb-1.5 opacity-60" />
              先生成 3~6 条精简要点或推演 3 条走向，删改确认后再单次直出整章；也可切换下方「一键直出」跳过确认。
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
              onChange={(e) => {
                setGuidance(e.target.value);
                scheduleSaveOutline(items, e.target.value, upcomingPreview || undefined);
              }}
            />
          </label>

          {renderHygieneBox()}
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

        {skillsOpen && <StageSkillsModal storyId={storyId} onClose={() => setSkillsOpen(false)} />}
      </div>
    );
  }

  // 举证审稿视图
  const activeFindings = review?.findings.filter((f) => !f.exempted) ?? [];
  const exemptedFindings = review?.findings.filter((f) => Boolean(f.exempted)) ?? [];
  const errorCount = activeFindings.filter((f) => f.severity === 'error').length;
  const warnCount = activeFindings.filter((f) => f.severity === 'warning').length;
  const summaryTone = !review ? '' : errorCount > 0 ? 'error' : warnCount === 0 ? 'pass' : '';

  const handleOpenMemoryCorrection = (f: EvidenceFinding) => {
    const haystack = `${f.quote || ''} ${f.title || ''} ${f.description || ''}`;
    const matched = canonNames.find((nm) => nm && haystack.includes(nm));
    const options = canonNames.length > 0 ? canonNames : undefined;
    const targetName = matched || canonNames[0] || '全书设定';
    const note = [f.description, f.suggestion ? `参考：${f.suggestion}` : ''].filter(Boolean).join('\n');
    setMemoryTarget({
      name: targetName,
      initialText: note.slice(0, 400),
      nameOptions: options && options.length > 1 ? options : undefined,
    });
  };

  const renderFindingCard = (f: EvidenceFinding) => {
    const isExempted = Boolean(f.exempted);
    const diffState = diffMap[f.id];
    const isPass = f.severity === 'pass';
    return (
      <article key={f.id} className={`cv2-finding sev-${f.severity}${isExempted ? ' ignored' : ''}`}>
        <div className="cv2-finding-head">
          <span className={`cv2-badge ${f.severity}`}>{SEV_LABEL[f.severity] ?? f.severity}</span>
          <span className="cv2-cat">{CAT_LABEL[f.category] ?? f.category}</span>
          <span className="cv2-finding-title">{f.title}</span>
        </div>
        {f.exempted_stale && (
          <div className="cv2-stale-exemption">
            <AlertTriangle size={11} />
            <span>审稿规则已升级（旧豁免来自 {f.exempted_prev_version || '旧版'}），请重新确认</span>
            <button type="button" className="cv2-btn sm" onClick={() => void handleExemptFinding(f)}>
              沿用旧判断
            </button>
          </div>
        )}
        {f.quote && <blockquote className="cv2-quote">“{f.quote}”</blockquote>}
        <div className="cv2-desc">{f.description}</div>
        {f.suggestion && <div className="cv2-suggest">建议：{f.suggestion}</div>}

        {!isPass && !isExempted && (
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
            {f.category !== 'blueprint' && (
              <button
                type="button"
                className="cv2-btn sm"
                title="若判断为记忆抽取有误而非正文问题，直接修正记忆"
                onClick={() => handleOpenMemoryCorrection(f)}
              >
                <Database size={11} /> 改记忆
              </button>
            )}
            <button type="button" className="cv2-btn sm" onClick={() => void handleExemptFinding(f)}>
              <ShieldOff size={11} /> 豁免
            </button>
          </div>
        )}
        {isExempted && (
          <button
            type="button"
            className="cv2-btn sm self-start"
            onClick={() => void handleRestoreFinding(f)}
          >
            撤销豁免
          </button>
        )}

        {diffState?.candidate && (
          <div className="cv2-diff">
            <div className="cv2-diff-old">
              <span className="cv2-diff-label">
                原段落{diffState.candidate.span_paragraphs && diffState.candidate.span_paragraphs > 1 ? `（含邻段共 ${diffState.candidate.span_paragraphs} 段）` : ''}
              </span>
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
  };

  return (
    <div className="cv2-panel" aria-label="举证审稿">
      <div className="cv2-scroll">
        {report && report.end === chapterNumber && <ReadingCheck report={report} />}
        <div className="cv2-head">
          <div>
            <div className="cv2-title">举证审稿</div>
            <div className="cv2-sub">只查事实 / 因果 / 道具 / 知情越界，不做文风打分</div>
          </div>
          <div className="cv2-head-actions">
            <button
              type="button"
              className="cv2-btn sm"
              title="管理分阶段纯提示词技能"
              aria-label="分阶段技能"
              onClick={() => setSkillsOpen(true)}
            >
              <SlidersHorizontal size={11} />
            </button>
            <button type="button" className="cv2-btn sm primary" disabled={reviewing} onClick={() => void handleRunReview()}>
              {reviewing ? <Loader2 size={11} className="animate-spin" /> : <FileSearch size={11} />}
              {review ? '重新审稿' : '开始审稿'}
            </button>
          </div>
        </div>

        {review && reviewStale && (
          <div className="cv2-stale-banner" role="status">
            <RefreshCw size={12} className="shrink-0" />
            <span>正文已改动，当前审稿结果可能过期，建议重新审稿。</span>
          </div>
        )}

        {textEndpoints.length >= 2 && (
          <div className="cv2-reviewer-row">
            <span>审稿模型</span>
            <select
              aria-label="审稿模型"
              className="cv2-tag-select"
              value={reviewerEpId ?? ''}
              onChange={(e) => setReviewerEpId(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">默认（「检测验收」任务路由）</option>
              {textEndpoints.map((ep) => (
                <option key={ep.id} value={ep.id}>
                  {ep.name || ep.model}（{ep.model}）
                </option>
              ))}
            </select>
          </div>
        )}

        {!review && !reviewing && (
          <div className="cv2-empty">
            <FileSearch size={18} className="mx-auto mb-1.5 opacity-60" />
            点击「开始审稿」对照前文原文、道具归属、伏笔、设计卡与知情边界，每条问题须附原文证据，支持定位、豁免持久化与邻段 Diff。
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
            {review.reviewer_model && (
              <div className="cv2-reviewer-meta">
                <span className={`cv2-reviewer-pill ${review.same_as_writer === false ? 'cross' : 'same'}`}>
                  {review.same_as_writer === false ? '异源复核' : '同源审稿'} · {review.reviewer_name || review.reviewer_model}
                </span>
                {review.same_as_writer === true && textEndpoints.length >= 2 && (
                  <span className="cv2-cat">建议上方切换不同模型防盲区</span>
                )}
              </div>
            )}

            {activeFindings.map(renderFindingCard)}

            {exemptedFindings.length > 0 && (
              <div className="cv2-exempt-wrap">
                <button
                  type="button"
                  className="cv2-exempt-toggle"
                  onClick={() => setShowExempted((v) => !v)}
                >
                  {showExempted ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                  已豁免 {exemptedFindings.length} 条（重新审稿自动沿用）
                </button>
                {showExempted && (
                  <div className="flex flex-col gap-2 mt-1.5">
                    {exemptedFindings.map(renderFindingCard)}
                  </div>
                )}
              </div>
            )}
          </>
        )}

        {renderHygieneBox()}

        {/* 零 LLM 表达去重 / 活人感外科手术式局部微修 */}
        <section className="cv2-lint-box" aria-label="表达去重与微修">
          <div className="cv2-head">
            <div>
              <div className="cv2-title text-[12.5px]">表达去重 / 活人感</div>
              <div className="cv2-sub">保留第 1 次修辞，只抓跨章复用比喻、句式连发与口癖</div>
            </div>
            <button
              type="button"
              className="cv2-btn sm"
              disabled={linting}
              onClick={() => void handleRunProseLint()}
            >
              {linting ? <Loader2 size={11} className="animate-spin" /> : <Sparkles size={11} />}
              {proseLint ? '重扫套话' : '扫一遍套话'}
            </button>
          </div>
          {proseLint && (
            <>
              {(typeof proseLint.ai_voice_score === 'number' || proseLint.drift) && (
                <div className="cv2-sub flex flex-wrap items-center gap-x-2 gap-y-1">
                  {typeof proseLint.ai_voice_score === 'number' && (
                    <span className="cv2-badge warning" title="仅衡量套话/比喻扎堆/避用词，不代表剧情逻辑或阅读质量">
                      套话分 {proseLint.ai_voice_score}/100
                    </span>
                  )}
                  {proseLint.drift && (
                    <span className={proseLint.drift.label.includes('明显') ? 'text-amber-700 font-medium' : ''}>
                      节奏：{proseLint.drift.label}
                    </span>
                  )}
                  {proseLint.current && (
                    <span>
                      {proseLint.current.char_count} 字 · 段均 {proseLint.current.para_len_avg} 字 · 对话 {Math.round(proseLint.current.dialogue_ratio * 100)}% · 比喻 {proseLint.current.simile_per_1000}/千字
                    </span>
                  )}
                </div>
              )}
              <div className="cv2-sub">{proseLint.summary}</div>
              {proseLint.findings.filter((pf) => !ignoredLintIds[pf.id]).map((pf) => {
                const pState = polishMap[pf.id];
                return (
                  <article key={pf.id} className="cv2-finding sev-warning">
                    <div className="cv2-finding-head">
                      <span className="cv2-badge warning">{pf.title}</span>
                      {pf.count > 1 && <span className="cv2-cat">{pf.count} 次</span>}
                    </div>
                    <blockquote className="cv2-quote">“{pf.quote}”</blockquote>
                    <div className="cv2-desc">{pf.reason}</div>
                    <div className="cv2-actions">
                      {onLocateQuote && (
                        <button type="button" className="cv2-btn sm" onClick={() => onLocateQuote(pf.quote)}>
                          <Crosshair size={11} /> 定位原文
                        </button>
                      )}
                      {!pState?.candidate && onApplyParagraphDiff && (
                        <button
                          type="button"
                          className="cv2-btn sm"
                          disabled={Boolean(pState?.loading)}
                          onClick={() => void handleGeneratePolishDiff(pf)}
                        >
                          {pState?.loading ? <Loader2 size={11} className="animate-spin" /> : <Wand2 size={11} />}
                          局部改这句
                        </button>
                      )}
                      <button
                        type="button"
                        className="cv2-btn sm"
                        onClick={() => setIgnoredLintIds((prev) => ({ ...prev, [pf.id]: true }))}
                      >
                        忽略
                      </button>
                    </div>
                    {pState?.candidate && (
                      <div className="cv2-diff">
                        <div className="cv2-diff-old">
                          <span className="cv2-diff-label">原段落</span>
                          {pState.candidate.before}
                        </div>
                        <div className="cv2-diff-new">
                          <span className="cv2-diff-label">{pState.candidate.note}</span>
                          {pState.candidate.after}
                        </div>
                        <div className="cv2-diff-ops">
                          {pState.adopted ? (
                            <button type="button" className="cv2-btn sm" onClick={() => handleRevertPolish(pf.id, pState.candidate!)}>
                              <Undo2 size={11} /> 撤回修改
                            </button>
                          ) : (
                            <>
                              <button type="button" className="cv2-btn sm" onClick={() => setPolishMap((prev) => ({ ...prev, [pf.id]: {} }))}>
                                放弃
                              </button>
                              <button type="button" className="cv2-btn sm primary" onClick={() => handleAdoptPolish(pf.id, pState.candidate!)}>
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
        </section>
      </div>

      {skillsOpen && <StageSkillsModal storyId={storyId} onClose={() => setSkillsOpen(false)} />}
      {memoryTarget && (
        <MemoryCorrectionEditor
          storyId={storyId}
          name={memoryTarget.name}
          nameOptions={memoryTarget.nameOptions}
          kind="character"
          initialText={memoryTarget.initialText}
          chapterId={sessionChapterId ?? stateChapterId}
          chapterNumber={chapterNumber}
          sourceDigest={stateSourceDigest || undefined}
          onClose={() => setMemoryTarget(null)}
          onSaved={() => {
            onMemoryCorrected?.();
            setReviewStale(true);
            toast.info('已更新记忆，建议重新审稿以应用最新事实');
          }}
        />
      )}
    </div>
  );
}
