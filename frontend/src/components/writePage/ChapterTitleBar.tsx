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
  chapterNumber: number;
  title: string;
  maxNumber: number;
  /** 计数单位：小说用「章」，剧本作品用「集」 */
  unit?: string;
  onTitleCommit: (title: string) => void;
  onTitleInput?: (title: string) => void;
  onChapterNumberCommit: (next: number) => void;
}

export default function ChapterTitleBar({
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
    </div>
  );
}
