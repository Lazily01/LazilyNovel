/**
 * 新建书「写满 3~5 章再访谈定大纲」的写作页编排 hook。
 *
 * 规则：
 * - 前 1~2 章完全静默，绝不在打字中途弹窗或往正文上方塞条；
 * - 写满门槛（默认 3 章，可推迟到 5 章）后在右侧 AI 输入框上方显示提示卡；
 * - 作者在写满后切章或新建下一章（或首次进入已写满 3~12 章的无纲作品）时，
 *   按每个 (storyId, threshold) 自动弹开一次读后访谈弹窗。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { Chapter } from '../../lib/api';
import {
  getPostInterviewStatus,
  savePostInterviewPreference,
  type OutlineNode,
  type PostInterviewStatus,
} from '../../lib/api/outlines';
import type { PostWriteNudge } from './assistantStore';

const MIN_WRITTEN_CHARS = 50;
const MAX_AUTO_PROMPT_WRITTEN = 12;

function chapterChars(ch: Chapter, currentId: number, activeWordCount: number, hasEditor: boolean): number {
  if (ch.id === currentId && hasEditor) return activeWordCount;
  if (typeof ch.word_count === 'number') return ch.word_count;
  return String(ch.novel_content ?? '')
    .replace(/<[^>]+>/g, '')
    .replace(/\s+/g, '').length;
}

function autoPromptKey(storyId: number, threshold: number): string {
  return `lazily.pwi.autoprompt.${storyId}.${threshold}`;
}

function hasAutoPrompted(storyId: number, threshold: number): boolean {
  try {
    return sessionStorage.getItem(autoPromptKey(storyId, threshold)) === '1';
  } catch {
    return false;
  }
}

function markAutoPrompted(storyId: number, threshold: number): void {
  try {
    sessionStorage.setItem(autoPromptKey(storyId, threshold), '1');
  } catch {
    /* private mode */
  }
}

export function usePostWriteInterviewNudge({
  storyId,
  chapters,
  currentId,
  activeWordCount,
  hasEditor,
  setAiAssistantOpen,
}: {
  storyId: number;
  chapters: Chapter[];
  currentId: number;
  activeWordCount: number;
  hasEditor: boolean;
  setAiAssistantOpen: (open: boolean) => void;
}) {
  const [status, setStatus] = useState<PostInterviewStatus | null>(null);
  const [modalOpen, setModalOpen] = useState(false);

  const reloadStatus = useCallback(async () => {
    try {
      const res = await getPostInterviewStatus(storyId);
      setStatus(res);
      return res;
    } catch {
      return null;
    }
  }, [storyId]);

  useEffect(() => {
    setStatus(null);
    setModalOpen(false);
    let cancelled = false;
    void getPostInterviewStatus(storyId)
      .then((res) => {
        if (cancelled) return;
        setStatus(res);
        const threshold = res.recommended_threshold || 3;
        const autoEligible =
          !res.has_outline &&
          !res.post_interview_done &&
          res.written_count >= threshold &&
          res.written_count <= MAX_AUTO_PROMPT_WRITTEN &&
          res.dismissed_threshold < threshold;
        if (autoEligible && !hasAutoPrompted(storyId, threshold)) {
          markAutoPrompted(storyId, threshold);
          setAiAssistantOpen(true);
          setModalOpen(true);
        }
      })
      .catch(() => {
        /* 接口不可用时静默降级 */
      });
    return () => {
      cancelled = true;
    };
  }, [storyId, setAiAssistantOpen]);

  const liveStats = useMemo(() => {
    let writtenCount = 0;
    let writtenChars = 0;
    for (const ch of chapters) {
      const len = chapterChars(ch, currentId, activeWordCount, hasEditor);
      writtenChars += len;
      if (len >= MIN_WRITTEN_CHARS) writtenCount += 1;
    }
    return { writtenCount, writtenChars };
  }, [chapters, currentId, activeWordCount, hasEditor]);

  const threshold = status?.recommended_threshold || 3;
  const dismissedThreshold = status?.dismissed_threshold || 0;
  const effectiveCount = Math.max(liveStats.writtenCount, status?.written_count ?? 0);
  const effectiveChars = Math.max(liveStats.writtenChars, status?.written_chars ?? 0);

  const showNudge =
    Boolean(status) &&
    !status!.has_outline &&
    !status!.post_interview_done &&
    effectiveCount >= threshold &&
    effectiveCount <= MAX_AUTO_PROMPT_WRITTEN &&
    dismissedThreshold < threshold;

  const nudge: PostWriteNudge | null = useMemo(
    () =>
      showNudge
        ? {
            writtenCount: effectiveCount,
            writtenChars: effectiveChars,
            threshold,
            hasOutline: Boolean(status?.has_outline),
            mode: status?.has_outline ? 'revise' : 'generate',
          }
        : null,
    [showNudge, effectiveCount, effectiveChars, threshold, status?.has_outline],
  );

  const maybeAutoOpenOnNavigation = useCallback(() => {
    if (!status || status.has_outline || status.post_interview_done) return;
    if (effectiveCount < threshold || effectiveCount > MAX_AUTO_PROMPT_WRITTEN) return;
    if (dismissedThreshold >= threshold || hasAutoPrompted(storyId, threshold)) return;
    markAutoPrompted(storyId, threshold);
    setAiAssistantOpen(true);
    setModalOpen(true);
  }, [status, effectiveCount, threshold, dismissedThreshold, storyId, setAiAssistantOpen]);

  const snoozeToFive = useCallback(
    async (nextThreshold = 5) => {
      setStatus((prev) => (prev ? { ...prev, recommended_threshold: nextThreshold } : prev));
      try {
        await savePostInterviewPreference(storyId, { threshold: nextThreshold });
      } catch {
        /* 本地状态已切 */
      }
    },
    [storyId],
  );

  const dismissNudge = useCallback(async () => {
    setStatus((prev) => (prev ? { ...prev, dismissed_threshold: threshold } : prev));
    try {
      await savePostInterviewPreference(storyId, { dismissed_threshold: threshold });
    } catch {
      /* ignore */
    }
  }, [storyId, threshold]);

  const handleCommitted = useCallback((nodes: OutlineNode[]) => {
    setStatus((prev) =>
      prev
        ? {
            ...prev,
            has_outline: true,
            outline_count: nodes.filter((n) => n.parentId).length,
            post_interview_done: true,
          }
        : prev,
    );
  }, []);

  const openModal = useCallback(() => setModalOpen(true), []);
  const closeModal = useCallback(() => setModalOpen(false), []);

  return {
    nudge,
    modalOpen,
    openModal,
    closeModal,
    reloadStatus,
    maybeAutoOpenOnNavigation,
    snoozeToFive,
    dismissNudge,
    handleCommitted,
  };
}
