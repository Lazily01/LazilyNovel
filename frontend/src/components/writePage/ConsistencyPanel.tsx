/**
 * 一致性检查面板 — D1 的杀手 demo。
 *
 * 写完一章后点「检查一致性」→ 后端读取该章正文 + 故事图谱里的所有设定 →
 * 返回与设定冲突的句子列表 + 严重度。
 *
 * 接 /api/chapters/{id}/consistency-check（非流式）。
 *
 * UI 编排：
 * - 顶部：故事 + 当前章节信息 + 检查按钮
 * - 中部：findings 列表（按严重度分组），每条：句子原文 + 问题说明 + 复制 + 在编辑器高亮
 * - 空态：刚进入 / 检查中 / 检查完无问题 / 图谱无数据 各自不同的引导
 */
import { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Copy,
  Info,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Wand2,
} from 'lucide-react';
import { toast } from 'sonner';
import { consistencyCheck, reviseSentence, type ConsistencyFinding, type ConsistencyResponse, type ReviseResult } from '../../lib/api/stories';

interface Props {
  chapterId: number;
  chapterTitle?: string;
  getChapterContent?: () => string;
  memoryReady?: boolean | null;
  /**
   * 高亮某个原文片段（编辑器层）。父级（WritePage）负责实现：在编辑器里搜出这段文字
   * 并加临时高亮 / 滚动定位。这里只发“高亮 X”信号。
   */
  onHighlightSentence?: (sentence: string) => void;
  /** 替换编辑器中的句子（修稿用） */
  onReplaceSentence?: (original: string, suggestion: string) => void;
}

const SEVERITY_META: Record<
  ConsistencyFinding['severity'],
  { label: string; color: string; icon: React.ComponentType<{ size?: number; className?: string }> }
> = {
  high: { label: '严重', color: 'rose', icon: AlertCircle },
  medium: { label: '一般', color: 'amber', icon: AlertTriangle },
  low: { label: '提示', color: 'sky', icon: Info },
};

export default function ConsistencyPanel({
  chapterId,
  chapterTitle,
  getChapterContent,
  memoryReady,
  onHighlightSentence,
  onReplaceSentence,
}: Props) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ConsistencyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const requestTokenRef = useRef(0);

  const chapterLength = getChapterContent ? getChapterContent().trim().length : null;
  const blockedReason = memoryReady === false
    ? '请先在「设定」中同步作品记忆。'
    : chapterLength !== null && chapterLength < 40
      ? '正文至少需要 40 字，才能进行有效检查。'
      : null;

  // 切章节后清掉上一章的结果；令旧请求失效，避免响应回来后串到新章节。
  useEffect(() => {
    const token = ++requestTokenRef.current;
    setBusy(false);
    setResult(null);
    setError(null);
    return () => {
      if (requestTokenRef.current === token) requestTokenRef.current += 1;
    };
  }, [chapterId]);

  const run = async () => {
    if (busy || blockedReason) return;
    const requestToken = ++requestTokenRef.current;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const data = await consistencyCheck(chapterId);
      if (requestToken === requestTokenRef.current) setResult(data);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      if (requestToken === requestTokenRef.current) {
        setError(msg);
        toast.error('一致性检查失败', { description: msg });
      }
    } finally {
      if (requestToken === requestTokenRef.current) setBusy(false);
    }
  };

  // 按严重度排序：high → medium → low
  const sortedFindings = result?.findings
    ? [...result.findings].sort((a, b) => severityOrder(a.severity) - severityOrder(b.severity))
    : [];

  const counts = sortedFindings.reduce(
    (acc, f) => {
      acc[f.severity] = (acc[f.severity] ?? 0) + 1;
      return acc;
    },
    { high: 0, medium: 0, low: 0 } as Record<ConsistencyFinding['severity'], number>,
  );

  return (
    <div className="-mx-4 -mt-4 flex flex-col h-full min-h-0">
      {/* Header */}
      <div className="px-4 py-2 border-b border-stone-100 flex items-center gap-2 text-stone-500 shrink-0">
        <ShieldCheck size={13} className="text-emerald-600" />
        <span className="text-xs font-semibold text-stone-700">一致性检查</span>
        {chapterTitle && (
          <>
            <span className="text-[10px] text-stone-400">·</span>
            <span className="text-[10px] text-stone-400 truncate">{chapterTitle}</span>
          </>
        )}
      </div>

      {/* Action bar */}
      <div className="px-4 py-3 border-b border-stone-100 shrink-0">
        <button
          onClick={run}
          disabled={busy || Boolean(blockedReason)}
          className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg text-xs font-medium bg-emerald-500 hover:bg-emerald-600 text-white disabled:opacity-60 disabled:cursor-not-allowed transition"
        >
          {busy ? (
            <>
              <Loader2 size={13} className="animate-spin" /> AI 正在检查…
            </>
          ) : result ? (
            <>
              <RefreshCw size={13} /> 重新检查
            </>
          ) : (
            <>
              <ShieldCheck size={13} /> 检查与设定的冲突
            </>
          )}
        </button>
        <div className="mt-1.5 text-[10px] text-stone-400 leading-relaxed">
          {blockedReason || 'AI 会对照本章正文与作品记忆，找出可能冲突的句子。'}
        </div>
      </div>

      {/* 结果区 */}
      <div className="flex-1 overflow-y-auto px-4 py-3 space-y-2">
        {/* 错误态 */}
        {error && !busy && (
          <div className="rounded-lg border border-rose-200 bg-rose-50/70 p-3 text-xs text-rose-800">
            <div className="font-semibold mb-1">检查失败</div>
            <div className="leading-relaxed">{error}</div>
          </div>
        )}

        {/* 初始空态 */}
        {!result && !busy && !error && (
          <div className="h-full min-h-[180px] flex flex-col items-center justify-center text-center text-stone-400">
            <Info size={20} className="mb-2 opacity-60" />
            <div className="text-xs leading-relaxed px-4">
              {blockedReason || '点上方按钮，AI 会找出本章与已有设定（角色 / 伏笔 / 时间线）冲突的句子。'}
              <br />
              {!blockedReason && (
                <span className="text-stone-300 mt-1 inline-block">检查结果会保存到最近分析结果</span>
              )}
            </div>
          </div>
        )}

        {/* 检查中 */}
        {busy && (
          <div className="h-full min-h-[180px] flex flex-col items-center justify-center text-center text-stone-400">
            <Loader2 size={20} className="mb-2 animate-spin text-emerald-500" />
            <div className="text-xs leading-relaxed">
              正在对照{result?.has_world_state === false ? '基础设定' : '作品记忆'}逐句检查…
              <br />
              <span className="text-stone-300">这通常需要 5–15 秒</span>
            </div>
          </div>
        )}

        {/* 图谱无数据 */}
        {result && !result.can_check && (
          <div className="rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-xs text-amber-900">
            <div className="font-semibold mb-1 flex items-center gap-1">
              <Info size={12} /> 暂时无法检查
            </div>
            <div className="leading-relaxed">
              {result.skipped_reason || '请补充正文和作品记忆后再试。'}
            </div>
          </div>
        )}

        {/* 检查完成 + 0 冲突 */}
        {result && result.can_check && result.has_world_state && sortedFindings.length === 0 && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 p-4 text-emerald-900 text-center">
            <CheckCircle2 size={28} className="mx-auto mb-2 text-emerald-500" />
            <div className="text-sm font-semibold">未发现明显冲突</div>
            <div className="text-xs text-emerald-800/80 mt-1 leading-relaxed">
              AI 没有找到与已有设定矛盾的句子。继续放心写吧～
            </div>
          </div>
        )}

        {/* 检查完成 + 有冲突 */}
        {sortedFindings.length > 0 && (
          <>
            {/* 摘要 */}
            <div className="flex items-center gap-2 text-[11px] mb-1">
              <span className="text-stone-500">共找到 {sortedFindings.length} 处</span>
              {counts.high > 0 && (
                <span className="text-rose-600 font-medium">严重 {counts.high}</span>
              )}
              {counts.medium > 0 && (
                <span className="text-amber-700 font-medium">一般 {counts.medium}</span>
              )}
              {counts.low > 0 && (
                <span className="text-sky-700 font-medium">提示 {counts.low}</span>
              )}
            </div>
            {sortedFindings.map((f, i) => (
              <FindingCard
                key={`${i}-${f.sentence.slice(0, 24)}`}
                finding={f}
                chapterId={chapterId}
                getChapterContent={getChapterContent}
                onHighlight={onHighlightSentence}
                onReplace={onReplaceSentence}
              />
            ))}
          </>
        )}
      </div>
    </div>
  );
}

function severityOrder(s: ConsistencyFinding['severity']): number {
  return s === 'high' ? 0 : s === 'medium' ? 1 : 2;
}

function FindingCard({
  finding,
  chapterId,
  getChapterContent,
  onHighlight,
  onReplace,
}: {
  finding: ConsistencyFinding;
  chapterId: number;
  getChapterContent?: () => string;
  onHighlight?: (sentence: string) => void;
  onReplace?: (original: string, suggestion: string) => void;
}) {
  const meta = SEVERITY_META[finding.severity];
  const Icon = meta.icon;
  const [reviseBusy, setReviseBusy] = useState(false);
  const [reviseResult, setReviseResult] = useState<ReviseResult | null>(null);
  const colorClasses = {
    rose: 'border-rose-200 bg-rose-50/60 text-rose-900',
    amber: 'border-amber-200 bg-amber-50/60 text-amber-900',
    sky: 'border-sky-200 bg-sky-50/60 text-sky-900',
  }[meta.color];
  const iconColor = {
    rose: 'text-rose-500',
    amber: 'text-amber-600',
    sky: 'text-sky-500',
  }[meta.color];

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(finding.sentence);
      toast.success('原句已复制');
    } catch {
      toast.error('复制失败');
    }
  };

  const handleRevise = async () => {
    if (reviseBusy) return;
    setReviseBusy(true);
    setReviseResult(null);
    try {
      const context = getChapterContent?.() ?? '';
      const sentenceIndex = context.indexOf(finding.sentence);
      const contextBefore = sentenceIndex >= 0 ? context.slice(Math.max(0, sentenceIndex - 500), sentenceIndex) : '';
      const contextAfter = sentenceIndex >= 0
        ? context.slice(sentenceIndex + finding.sentence.length, sentenceIndex + finding.sentence.length + 500)
        : '';
      const res = await reviseSentence(chapterId, {
        sentence: finding.sentence,
        issue: finding.issue,
        context_before: contextBefore,
        context_after: contextAfter,
      });
      setReviseResult(res);
    } catch (err: unknown) {
      toast.error('修稿失败', { description: err instanceof Error ? err.message : String(err) });
    } finally {
      setReviseBusy(false);
    }
  };

  return (
    <div className={`rounded-lg border p-2.5 ${colorClasses}`}>
      <div className="flex items-start gap-2 mb-1.5">
        <Icon size={13} className={`mt-0.5 ${iconColor} shrink-0`} />
        <span className="text-[10px] font-bold uppercase tracking-wider">{meta.label}</span>
      </div>
      <div className="text-xs leading-relaxed font-medium mb-1.5 line-clamp-3">
        “{finding.sentence}”
      </div>
      <div className="text-[11px] leading-relaxed opacity-80 mb-2">{finding.issue}</div>
      {finding.evidence && (
        <div className="mb-2 rounded-md bg-white/55 px-2 py-1.5 text-[10px] leading-relaxed text-stone-600">
          <span className="font-semibold">设定依据：</span>{finding.evidence}
        </div>
      )}

      {/* 修稿结果 */}
      {reviseResult && reviseResult.suggestion && (
        <div className="mb-2 rounded-md bg-white/80 border border-emerald-200 p-2">
          <div className="text-[10px] font-semibold text-emerald-700 mb-1">建议修改为：</div>
          <div className="text-xs leading-relaxed text-stone-800">“{reviseResult.suggestion}”</div>
          {reviseResult.explanation && (
            <div className="text-[10px] text-stone-500 mt-1">{reviseResult.explanation}</div>
          )}
          {onReplace && (
            <button
              onClick={() => onReplace(finding.sentence, reviseResult.suggestion)}
              className="mt-1.5 text-[10px] font-medium px-2 py-1 rounded bg-emerald-500 text-white hover:bg-emerald-600 transition"
            >
              应用到编辑器
            </button>
          )}
        </div>
      )}

      <div className="flex items-center gap-2">
        {onHighlight && (
          <button
            onClick={() => onHighlight(finding.sentence)}
            className="text-[10px] font-medium px-2 py-1 rounded bg-white/70 hover:bg-white border border-current/10 transition"
            title="在编辑器中定位到这一句"
          >
            定位
          </button>
        )}
        <button
          onClick={handleRevise}
          disabled={reviseBusy}
          className="text-[10px] font-medium px-2 py-1 rounded bg-white/70 hover:bg-white border border-current/10 transition inline-flex items-center gap-1 disabled:opacity-50"
        >
          {reviseBusy ? <Loader2 size={9} className="animate-spin" /> : <Wand2 size={9} />} AI 修稿
        </button>
        <button
          onClick={handleCopy}
          className="text-[10px] font-medium px-2 py-1 rounded bg-white/70 hover:bg-white border border-current/10 transition inline-flex items-center gap-1"
        >
          <Copy size={9} /> 复制原句
        </button>
      </div>
    </div>
  );
}
