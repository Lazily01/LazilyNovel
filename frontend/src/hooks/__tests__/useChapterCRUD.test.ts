/**
 * useChapterCRUD.handleDeleteChapterFromTree 的删章选中语义测试。
 *
 * 背景（H15 教训 + 2026-09 评审修复）：删除章节时不能在 setChapters 的
 * updater 里调 setCurrentIdx（clamp 会读到旧列表），必须先用当前 chapters
 * 算好目标下标再分别更新。这里锁住四种场景的行为，防止回归。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { toast } from 'sonner';

import { useChapterCRUD } from '../useChapterCRUD';
import type { Chapter, Story } from '../../lib/api';

vi.mock('sonner', () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

const deleteChapterMock = vi.hoisted(() => vi.fn());
vi.mock('../../lib/api', () => ({
  deleteChapter: (...args: unknown[]) => deleteChapterMock(...args),
  createNextChapter: vi.fn(),
  updateChapterMeta: vi.fn(),
  getChapter: vi.fn(),
  reorderChapters: vi.fn(),
  listChapters: vi.fn(),
}));

function mkChapter(id: number, chapterNumber: number): Chapter {
  return {
    id,
    story_id: 1,
    volume_id: 10,
    chapter_number: chapterNumber,
    title: `第${chapterNumber}章`,
    novel_content: '',
    content_source: 'manual',
  } as unknown as Chapter;
}

const story = { id: 1, title: '测试书' } as unknown as Story;
const chapters = [mkChapter(101, 1), mkChapter(102, 2), mkChapter(103, 3)];

interface HookProps {
  chapters: Chapter[];
  currentIdx: number;
  currentChapter: Chapter | null;
}

function setup({ chapters: chs, currentIdx, currentChapter }: HookProps) {
  const setChapters = vi.fn();
  const setCurrentIdx = vi.fn();
  const setConfirm = vi.fn();
  const { result } = renderHook(() =>
    useChapterCRUD({
      story,
      chapters: chs,
      volumes: [],
      currentIdx,
      currentChapter,
      setChapters,
      setCurrentIdx,
      setConfirm,
    }),
  );
  return { result, setChapters, setCurrentIdx, setConfirm };
}

/** 触发删除并跑到 onConfirm 完成（onConfirm 是 async，等一轮微任务）。 */
async function confirmDelete(setConfirm: ReturnType<typeof vi.fn>, result: { current: { handleDeleteChapterFromTree: (ch: Chapter) => Promise<void> } }, ch: Chapter) {
  await act(async () => {
    await result.current.handleDeleteChapterFromTree(ch);
  });
  const state = setConfirm.mock.calls.at(-1)?.[0];
  expect(state).toBeTruthy();
  await act(async () => {
    await state.onConfirm();
  });
}

describe('useChapterCRUD.handleDeleteChapterFromTree 选中语义', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    deleteChapterMock.mockResolvedValue(undefined);
  });

  it('删当前章（中间）：下一章顶上，选中下标不变', async () => {
    // 当前选中第 2 章（idx=1），删除它 → 第 3 章顶到 idx=1
    const { result, setChapters, setCurrentIdx, setConfirm } = setup({
      chapters,
      currentIdx: 1,
      currentChapter: chapters[1],
    });
    await confirmDelete(setConfirm, result, chapters[1]);

    expect(deleteChapterMock).toHaveBeenCalledWith(102);
    expect(setChapters).toHaveBeenCalledWith([chapters[0], chapters[2]]);
    expect(setCurrentIdx).toHaveBeenCalledWith(1);
  });

  it('删当前章（末章）：退回前一章', async () => {
    const { result, setChapters, setCurrentIdx, setConfirm } = setup({
      chapters,
      currentIdx: 2,
      currentChapter: chapters[2],
    });
    await confirmDelete(setConfirm, result, chapters[2]);

    expect(setChapters).toHaveBeenCalledWith([chapters[0], chapters[1]]);
    // remaining.length - 1 = 1
    expect(setCurrentIdx).toHaveBeenCalledWith(1);
  });

  it('删非当前章：选中的章不变（按 id 重新定位下标）', async () => {
    // 当前选中第 3 章（idx=2），删除第 1 章 → 第 3 章下标变 1
    const { result, setChapters, setCurrentIdx, setConfirm } = setup({
      chapters,
      currentIdx: 2,
      currentChapter: chapters[2],
    });
    await confirmDelete(setConfirm, result, chapters[0]);

    expect(setChapters).toHaveBeenCalledWith([chapters[1], chapters[2]]);
    expect(setCurrentIdx).toHaveBeenCalledWith(1);
  });

  it('仅剩一章时不删除，给出警告', async () => {
    const alone = [mkChapter(201, 1)];
    const { result, setChapters, setConfirm } = setup({
      chapters: alone,
      currentIdx: 0,
      currentChapter: alone[0],
    });
    await act(async () => {
      await result.current.handleDeleteChapterFromTree(alone[0]);
    });

    expect(toast.warning).toHaveBeenCalled();
    expect(setConfirm).not.toHaveBeenCalled();
    expect(setChapters).not.toHaveBeenCalled();
  });

  it('删除接口失败：不更新列表，弹错误提示', async () => {
    deleteChapterMock.mockRejectedValue(new Error('network'));
    const { result, setChapters, setCurrentIdx, setConfirm } = setup({
      chapters,
      currentIdx: 1,
      currentChapter: chapters[1],
    });
    await confirmDelete(setConfirm, result, chapters[1]);

    expect(toast.error).toHaveBeenCalled();
    expect(setChapters).not.toHaveBeenCalled();
    expect(setCurrentIdx).not.toHaveBeenCalled();
  });
});
