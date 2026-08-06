/**
 * 章节切换 + 自动保存 hook。
 *
 * 从 WritePage.tsx 提取：管理 debouncedSave、performSwitch、卸载 flush、initialChapter 同步。
 */
import { useCallback, useEffect } from 'react';
import type { RefObject } from 'react';
import { toast } from 'sonner';
import { useDebouncedCallback } from 'use-debounce';
import type { EditorInstance } from 'novel';
import { updateChapterContent, type Chapter } from '../../api';
import type { SaveState } from './types';

interface Opts {
  editorRef: RefObject<EditorInstance | null>;
  chaptersRef: RefObject<Chapter[]>;
  currentIdRef: RefObject<number>;
  initialContentHTML: RefObject<string>;
  editorScrollRef: RefObject<HTMLElement | null>;
  setCurrentId: (id: number) => void;
  setChapters: React.Dispatch<React.SetStateAction<Chapter[]>>;
  setWordCount: (n: number) => void;
  /** 切章时中止 AI 并清理内联补全 */
  onBeforeSwitch: () => void;
  onDraftChange?: (chapterId: number, html: string) => void;
  onCurrentChapterChange?: (chapterId: number) => void;
  onSaveStateChange?: (state: SaveState) => void;
  /** 外部传入的 initialChapter.id，变化时自动切换 */
  externalChapterId: number;
}

export function useChapterSwitch({
  editorRef,
  chaptersRef,
  currentIdRef,
  initialContentHTML,
  editorScrollRef,
  setCurrentId,
  setChapters,
  setWordCount,
  onBeforeSwitch,
  onDraftChange,
  onCurrentChapterChange,
  onSaveStateChange,
  externalChapterId,
}: Opts) {
  // ── Debounced save ──
  const debouncedSave = useDebouncedCallback(async (chapterId: number, html: string) => {
    try {
      onSaveStateChange?.('saving');
      await updateChapterContent(chapterId, html);
      onDraftChange?.(chapterId, html);
      setChapters((prev) => prev.map((c) => (c.id === chapterId ? { ...c, novel_content: html } : c)));
      onSaveStateChange?.('saved');
    } catch (error) {
      console.error('autosave failed', error);
      onSaveStateChange?.('error');
      toast.error('自动保存失败', { description: '请检查网络连接，内容可能未保存' });
    }
  }, 1000);

  // ── 卸载时 flush 保存 ──
  useEffect(() => {
    return () => {
      const editor = editorRef.current;
      const chapterId = currentIdRef.current;
      if (editor) {
        debouncedSave.cancel();
        const html = editor.getHTML();
        updateChapterContent(chapterId, html, { keepalive: true }).catch(() => {});
      }
    };

  }, []);

  // ── 章节切换核心 ──
  const performSwitch = useCallback((targetId: number) => {
    const editor = editorRef.current;
    const prevId = currentIdRef.current;
    if (targetId === prevId) return;

    // 中止 AI + 内联补全
    onBeforeSwitch();

    // 保存上一章
    debouncedSave.cancel();
    if (editor) {
      const html = editor.getHTML();
      onDraftChange?.(prevId, html);
      setChapters((prev) => prev.map((c) => (c.id === prevId ? { ...c, novel_content: html } : c)));
      onSaveStateChange?.('saving');
      updateChapterContent(prevId, html).then(() => onSaveStateChange?.('saved')).catch((err) => {
        console.error('switch chapter autosave failed', err);
        onSaveStateChange?.('error');
        toast.error('切章保存失败', { description: '上一章内容可能未保存' });
      });
    }

    // 加载目标章节内容
    const target = chaptersRef.current.find((c) => c.id === targetId);
    const targetHTML = target?.novel_content ?? '';
    initialContentHTML.current = targetHTML;

    if (editor) {
      editor.commands.setContent(targetHTML || '<p></p>', false);
      editor.commands.focus('start');
      const plainText = editor.getText();
      setWordCount(plainText.replace(/\s+/g, '').length);
    }

    requestAnimationFrame(() => { editorScrollRef.current?.scrollTo({ top: 0, behavior: 'auto' }); });
    setCurrentId(targetId);
    currentIdRef.current = targetId;
    onCurrentChapterChange?.(targetId);
  }, [debouncedSave, onBeforeSwitch, onCurrentChapterChange, onDraftChange, onSaveStateChange, setChapters, setWordCount, editorRef, chaptersRef, currentIdRef, initialContentHTML, editorScrollRef, setCurrentId]);

  // ── 外部 initialChapter.id 变化时自动切换 ──
  useEffect(() => {
    if (externalChapterId !== currentIdRef.current) performSwitch(externalChapterId);
  }, [externalChapterId, performSwitch, currentIdRef]);

  const switchChapter = useCallback((chapterId: number) => performSwitch(chapterId), [performSwitch]);

  return { debouncedSave, switchChapter };
}
