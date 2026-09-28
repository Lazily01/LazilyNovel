/**
 * 章节标题栏：「第 N 章 _____ 请输入标题」
 *
 * 行为：
 * - 章号 N 可编辑（数字），blur/Enter 时通过 onChapterNumberCommit 触发整体重排
 * - 标题输入框 blur/Enter 时持久化到 chapter.title（onTitleCommit -> 后端保存）
 * - 标题输入每次 onChange 时通过 onTitleInput 实时同步到左侧目录（仅前端状态，不存后端）
 * - 标题/章号变化时通过 useEffect 同步外部 prop（章节切换/重排引起）
 */
import { useEffect, useRef, useState } from 'react';

interface Props {
  storyId?: number;
  chapterNumber: number;
  title: string;
  maxNumber: number;
  /** 计数单位：小说用「章」，剧本作品用「集」 */
  unit?: string;
  onTitleCommit: (title: string) => void;
  onTitleInput?: (title: string) => void;
  onChapterNumberCommit: (next: number) => void;
}

/** 后端 /stories/{id}/chapters/{n}/usage 的响应（字段含义见 chapters.chapter_usage） */
interface ChapterUsage {
  calls: number;
  failed_calls: number;
  tokens: number;
  cost_cents: number;
  /** 最早/最晚一条记录的墙钟跨度（含排队、落库），仅供参考 */
  seconds: number;
  /** 各次调用耗时加总：真实在等模型的时间（含内部重试） */
  llm_seconds: number;
  slowest_ms: number;
  /** 有耗时数据的调用数（早于本轮的历史行没有耗时） */
  timed_calls: number;
  models: string[];
  by_purpose: { purpose: string; calls: number; failed: number; tokens: number }[];
}

const PURPOSE_LABEL: Record<string, string> = {
  draft: '写',
  revise: '改',
  check: '查',
  assist: '助手',
  chat: '对话',
  unlabeled: '未标注',
};

function formatWait(seconds: number): string {
  if (seconds <= 0) return '';
  return seconds >= 60 ? `${Math.round(seconds / 60)} 分` : `${Math.round(seconds)}s`;
}

export default function ChapterTitleBar({
  storyId,
  chapterNumber,
  title,
  maxNumber,
  unit = '章',
  onTitleCommit,
  onTitleInput,
  onChapterNumberCommit,
}: Props) {
  const [titleDraft, setTitleDraft] = useState(title);
  const titleDirty = useRef(false);
  // 本章 AI 用量（2026-09-22）：调用次数 / token / 花费 / 按用途拆分 / 真实等待时长。
  // 作者要能回答「这章为什么等了这么久」——所以除了钱，还要看得见「改了几次、失败几次」。
  const [usage, setUsage] = useState<ChapterUsage | null>(null);
  useEffect(() => {
    if (!storyId || !chapterNumber) return;
    let cancelled = false;
    void import('../../lib/api/client').then(({ request }) =>
      request(`/api/stories/${storyId}/chapters/${chapterNumber}/usage`)
        .then((u) => { if (!cancelled) setUsage(u as ChapterUsage); })
        .catch(() => {}),
    );
    return () => { cancelled = true; };
  }, [storyId, chapterNumber, title]);
  const [numDraft, setNumDraft] = useState(String(chapterNumber));

  useEffect(() => {
    setTitleDraft(title);
  }, [title]);

  useEffect(() => {
    setNumDraft(String(chapterNumber));
  }, [chapterNumber]);

  const commitTitle = () => {
    const next = titleDraft.trim();
    if (titleDirty.current) {
      titleDirty.current = false;
      onTitleCommit(next);
    }
    if (next !== titleDraft) setTitleDraft(next);
  };

  const handleTitleChange = (raw: string) => {
    titleDirty.current = true;
    setTitleDraft(raw);
    onTitleInput?.(raw);
  };

  const commitNumber = () => {
    const parsed = parseInt(numDraft, 10);
    if (!Number.isFinite(parsed) || parsed < 1) {
      setNumDraft(String(chapterNumber));
      return;
    }
    const clamped = Math.min(parsed, maxNumber);
    setNumDraft(String(clamped));
    if (clamped !== chapterNumber) onChapterNumberCommit(clamped);
  };

  return (
    <div className="wp2-chap-line mb-8">
      <span className="wp2-chap-no">第</span>
      <input
        value={numDraft}
        onChange={(e) => setNumDraft(e.target.value.replace(/[^\d]/g, ''))}
        onBlur={commitNumber}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            (e.target as HTMLInputElement).blur();
          } else if (e.key === 'Escape') {
            setNumDraft(String(chapterNumber));
            (e.target as HTMLInputElement).blur();
          }
        }}
        inputMode="numeric"
        title={`修改${unit}序号会重排其它${unit}`}
        className="wp2-chap-no-input"
      />
      <span className="wp2-chap-no">{unit}</span>
      <input
        value={titleDraft}
        onChange={(e) => handleTitleChange(e.target.value)}
        onBlur={commitTitle}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            (e.target as HTMLInputElement).blur();
          }
        }}
        placeholder="请输入标题…"
        className="wp2-chap-title-input"
      />
      {usage && usage.calls > 0 && (
        <span
          className="ml-2 shrink-0 text-[10px] tabular-nums text-[var(--c-text-mute)]"
          title={[
            `本章 ${usage.calls} 次 AI 调用（失败 ${usage.failed_calls} 次）`,
            `token ${usage.tokens.toLocaleString()}`,
            `花费 ¥${(usage.cost_cents / 100).toFixed(2)}`,
            usage.timed_calls > 0
              ? `模型耗时合计 ${usage.llm_seconds}s（最慢一次 ${Math.round(usage.slowest_ms / 1000)}s）`
              : '模型耗时无数据（迁移前的历史记录）',
            usage.seconds > 0 ? `墙钟跨度 ${usage.seconds}s（含排队与落库）` : '',
            usage.by_purpose.length
              ? usage.by_purpose
                  .map((p) => `${PURPOSE_LABEL[p.purpose] ?? p.purpose} ${p.calls} 次${p.failed ? `（失败 ${p.failed}）` : ''}`)
                  .join(' / ')
              : '',
            usage.models.length ? usage.models.join(', ') : '',
          ].filter(Boolean).join('\n')}
        >
          {usage.calls} 次调用 · {(usage.tokens / 1000).toFixed(1)}k tok · ¥{(usage.cost_cents / 100).toFixed(2)}
          {usage.by_purpose.length > 1
            ? ` · ${usage.by_purpose
                .map((p) => `${PURPOSE_LABEL[p.purpose] ?? p.purpose}${p.calls}`)
                .join(' ')}`
            : ''}
          {usage.llm_seconds > 0 ? ` · 等 ${formatWait(usage.llm_seconds)}` : ''}
          {usage.failed_calls > 0 ? (
            <span className="ml-1 text-[var(--c-danger)]">失败 {usage.failed_calls} 次</span>
          ) : null}
        </span>
      )}
    </div>
  );
}
