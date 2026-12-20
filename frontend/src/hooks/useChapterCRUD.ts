/**
 * 章节 CRUD hook。
 *
 * 职责：
 * - 创建/删除/重命名/排序章节
 * - 下一话导航（最后章节时自动新建）
 * - 确认弹窗集成
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../lib/errors';
import {
  createNextChapter,
  deleteChapter,
  updateChapterMeta,
  getChapter,
  reorderChapters,
  listChapters,
  type Chapter,
  type Volume,
} from '../lib/api';
import type { Story } from '../lib/api';

interface ConfirmState {
  title?: string;
  message: React.ReactNode;
  confirmText?: string;
  danger?: boolean;
  onConfirm: () => void;
}

interface UseChapterCRUDProps {
  story: Story | null;
  chapters: Chapter[];
  volumes: Volume[];
  currentIdx: number;
  currentChapter: Chapter | null;
  setChapters: (chs: Chapter[] | ((prev: Chapter[]) => Chapter[])) => void;
  setCurrentIdx: (idx: number | ((prev: number) => number)) => void;
  setConfirm: (state: ConfirmState | null) => void;
}

export function useChapterCRUD({
  story, chapters, volumes, currentIdx, currentChapter,
  setChapters, setCurrentIdx, setConfirm,
}: UseChapterCRUDProps) {
  const [creatingChapter, setCreatingChapter] = useState(false);

  // 新建章节后要选中的 chapter id（H15：不在 setChapters updater 内调 setCurrentIdx，
  // 因为 setCurrentIdx 的 clamp 用 chaptersRef.current，updater 内仍是旧值，会 clamp 到旧最后一章。
  // 改为记下 id，在渲染后用 effect 选中——此时 chaptersRef 已更新，clamp 正确。）
  const pendingSelectId = useRef<number | null>(null);
  useEffect(() => {
    const id = pendingSelectId.current;
    if (id == null) return;
    const idx = chapters.findIndex((c) => c.id === id);
    if (idx >= 0) {
      pendingSelectId.current = null;
      setCurrentIdx(idx);
    }
  }, [chapters, setCurrentIdx]);

  const refreshChapter = useCallback(async (chapterId: number) => {
    try {
      const updated = await getChapter(chapterId);
      setChapters((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
    } catch { /* ignore */ }
  }, [setChapters]);

  const handleNext = useCallback(async () => {
    if (creatingChapter) return;
    if (currentIdx < chapters.length - 1) {
      setCurrentIdx(currentIdx + 1);
    } else if (story) {
      setCreatingChapter(true);
      try {
        const newCh = await createNextChapter(story.id);
        pendingSelectId.current = newCh.id;
        setChapters((prev) => [...prev, newCh]);
      } catch (err) {
        toast.error('创建下一章失败', { description: errorMessage(err) });
      } finally {
        setCreatingChapter(false);
      }
    }
  }, [creatingChapter, currentIdx, chapters.length, story, setChapters, setCurrentIdx]);

  const handleDelete = useCallback(async () => {
    if (!currentChapter || !story) return;
    setConfirm({
      title: '删除当前章节',
      message: `确定删除第 ${currentChapter.chapter_number} 章？对话和漫画都将被删除。`,
      confirmText: '删除',
      danger: true,
      onConfirm: async () => {
        setConfirm(null);
        try {
          await deleteChapter(currentChapter.id);
          const remaining = chapters.filter((c) => c.id !== currentChapter.id);
          if (remaining.length === 0) {
            const newCh = await createNextChapter(story.id);
            setChapters([newCh]);
            setCurrentIdx(0);
          } else {
            setChapters(remaining);
            setCurrentIdx(Math.min(currentIdx, remaining.length - 1));
          }
        } catch (err) {
          toast.error('删除失败', { description: errorMessage(err) });
        }
      },
    });
  }, [currentChapter, story, chapters, currentIdx, setChapters, setCurrentIdx, setConfirm]);

  const handleCreateChapterInVolume = useCallback(async (volumeId: number) => {
    if (!story) return;
    try {
      const newCh = await createNextChapter(story.id, volumeId);
      pendingSelectId.current = newCh.id;
      setChapters((prev) => [...prev, newCh]);
    } catch (err) {
      toast.error('新建章节失败', { description: errorMessage(err) });
    }
  }, [story, setChapters, setCurrentIdx]);

  const handleRenameChapter = useCallback(async (ch: Chapter, title: string) => {
    try {
      const updated = await updateChapterMeta(ch.id, { title });
      setChapters((prev) => prev.map((c) => (c.id === ch.id ? { ...c, title: updated.title } : c)));
    } catch (err) {
      toast.error('重命名失败', { description: errorMessage(err) });
    }
  }, [setChapters]);

  const handleDeleteChapterFromTree = useCallback(async (ch: Chapter) => {
    if (chapters.length <= 1) {
      toast.warning('至少要保留一个章节');
      return;
    }
    setConfirm({
      title: '删除章节',
      message: `确定删除「${ch.title || `第${ch.chapter_number}章`}」？`,
      confirmText: '删除',
      danger: true,
      onConfirm: async () => {
        setConfirm(null);
        try {
          await deleteChapter(ch.id);
          // H15：不能在 setChapters 的 updater 里调 setCurrentIdx——setCurrentIdx 的 clamp
          // 读 chaptersRef.current，updater 执行时它还是旧列表，会 clamp 到旧的最后一章。
          // 所以先用当前 chapters（props）算好删除后的目标下标，再分别更新列表与选中项。
          const removedIdx = chapters.findIndex((c) => c.id === ch.id);
          const remaining = chapters.filter((c) => c.id !== ch.id);
          // 删的是当前章 → 选相邻章：优先原位置的下一章（删除后它顶上来，下标不变），
          // 删的是末章则退回前一章。删的不是当前章 → 选中的章不变（按 id 重新定位下标）。
          const targetIdx =
            ch.id === currentChapter?.id
              ? Math.min(removedIdx, remaining.length - 1)
              : remaining.findIndex((c) => c.id === currentChapter?.id);
          setChapters(remaining);
          if (targetIdx >= 0) setCurrentIdx(targetIdx);
        } catch (err) {
          toast.error('删除失败', { description: errorMessage(err) });
        }
      },
    });
  }, [chapters, currentChapter, setChapters, setCurrentIdx, setConfirm]);

  const handleReorderChapters = useCallback(async (next: Chapter[]) => {
    if (!story) return;
    const currentChapterId = currentChapter?.id;
    setChapters(next);
    if (currentChapterId) {
      const nextIndex = next.findIndex((chapter) => chapter.id === currentChapterId);
      if (nextIndex >= 0) setCurrentIdx(nextIndex);
    }
    try {
      const updated = await reorderChapters(story.id, next.map((c) => ({
        id: c.id, volume_id: c.volume_id ?? volumes[0]?.id, chapter_number: c.chapter_number,
      })));
      // 只合并顺序字段：接口现在只回顺序投影，整对象覆盖会把本地正文抹成 undefined
      const map = new Map(updated.map((c) => [c.id, c]));
      setChapters((prev) => prev.map((c) => {
        const order = map.get(c.id);
        return order ? { ...c, volume_id: order.volume_id, chapter_number: order.chapter_number } : c;
      }));
    } catch (err) {
      toast.error('排序失败', { description: errorMessage(err) });
      const chs = await listChapters(story.id);
      setChapters(chs);
    }
  }, [story, volumes, currentChapter, setChapters, setCurrentIdx]);

  return {
    creatingChapter,
    refreshChapter,
    handleNext, handleDelete,
    handleCreateChapterInVolume, handleRenameChapter, handleDeleteChapterFromTree,
    handleReorderChapters,
  };
}
