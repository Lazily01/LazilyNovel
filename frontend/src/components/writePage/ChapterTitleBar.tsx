/**
 * 章节标题栏：「第 N 章 _____ 请输入标题」
 *
 * 行为：
 * - 章号 N 可编辑（数字），blur/Enter 时通过 onChapterNumberCommit 触发整体重排
 * - 标题输入框 blur/Enter 时持久化到 chapter.title
 * - 标题/章号变化时通过 useEffect 同步外部 prop（章节切换/重排引起）
 */
import { useEffect, useState } from 'react';

interface Props {
  chapterNumber: number;
  title: string;
  maxNumber: number;
  onTitleCommit: (title: string) => void;
  onChapterNumberCommit: (next: number) => void;
}

export default function ChapterTitleBar({
  chapterNumber,
  title,
  maxNumber,
  onTitleCommit,
  onChapterNumberCommit,
}: Props) {
  const [titleDraft, setTitleDraft] = useState(title);
  const [numDraft, setNumDraft] = useState(String(chapterNumber));

  useEffect(() => {
    setTitleDraft(title);
  }, [title]);

  useEffect(() => {
    setNumDraft(String(chapterNumber));
  }, [chapterNumber]);

  const commitTitle = () => {
    const next = titleDraft.trim();
    if (next !== (title ?? '').trim()) onTitleCommit(next);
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
    <div className="flex items-baseline gap-2 mb-8 select-none">
      <span className="text-2xl font-bold text-stone-800 shrink-0">第</span>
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
        title="修改章节序号会重排其它章节"
        className="w-16 text-center text-2xl font-bold text-stone-800 border-b-2 border-stone-300 pb-0.5 tabular-nums bg-transparent outline-none focus:border-emerald-400"
      />
      <span className="text-2xl font-bold text-stone-800 shrink-0">章</span>
      <input
        value={titleDraft}
        onChange={(e) => setTitleDraft(e.target.value)}
        onBlur={commitTitle}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            (e.target as HTMLInputElement).blur();
          }
        }}
        placeholder="请输入标题"
        className="ml-3 flex-1 min-w-0 bg-transparent text-2xl font-bold text-stone-800 placeholder:text-stone-400 placeholder:font-normal outline-none border-none"
      />
    </div>
  );
}
