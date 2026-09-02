/**
 * 章节切换 + 自动保存 hook。
 *
 * 从 WritePage.tsx 提取：管理 debouncedSave、performSwitch、卸载 flush、initialChapter 同步。
 *
 * 章节内容加载的单一机制是 EditorRoot 的 key 重挂载（initialContent 声明式加载），
 * performSwitch 不再命令式 setContent——避免 onUpdate 以旧章节 id 触发错误保存，
 * 也避免与重挂载竞争导致 editorRef 指向已销毁实例。
 */
import { useCallback, useEffect, useRef } from 'react';
import type { RefObject } from 'react';
import { toast } from 'sonner';
import { useDebouncedCallback } from 'use-debounce';
import type { EditorInstance } from 'novel';
import { updateChapterContent, type Chapter } from '../../lib/api';
import type { SaveState } from './types';

interface Opts {
  editorRef: RefObject<EditorInstance | null>;
  currentIdRef: RefObject<number>;
  editorScrollRef: RefObject<HTMLElement | null>;
  setCurrentId: (id: number) => void;
  setChapters: React.Dispatch<React.SetStateAction<Chapter[]>>;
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
  currentIdRef,
  editorScrollRef,
  setCurrentId,
  setChapters,
  onBeforeSwitch,
  onDraftChange,
  onCurrentChapterChange,
  onSaveStateChange,
  externalChapterId,
}: Opts) {
  // ── 保存串行化 ──
  // 每个章节一条 promise 链：后发保存必须等先发完成再落库。
  // 否则防抖保存在途时切章，performSwitch 再发一个直接保存，
  // 旧内容的请求后到达会覆盖新内容（内容回退丢字）。
  const saveChainsRef = useRef(new Map<number, Promise<unknown>>());

  const saveSerialized = useCallback((chapterId: number, html: string): Promise<unknown> => {
    const prev = saveChainsRef.current.get(chapterId);
    // 无在途保存时立即发起（同步调用），有则排在其后，保证落库顺序 = 调用顺序
    const next = prev
      ? prev.catch(() => {}).then(() => updateChapterContent(chapterId, html))
      : updateChapterContent(chapterId, html);
    saveChainsRef.current.set(chapterId, next);
    return next;
  }, []);

  // ── Debounced save ──
  const debouncedSave = useDebouncedCallback(async (chapterId: number, html: string) => {
    try {
      onSaveStateChange?.('saving');
      await saveSerialized(chapterId, html);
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
  // 不串行化：页面正在卸载，必须立即 keepalive 发出，排在队列后面就发不出去了。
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
  }, [editorRef, currentIdRef, debouncedSave]);

  // ── 章节切换核心 ──
  const performSwitch = useCallback((targetId: number) => {
    const editor = editorRef.current;
    const prevId = currentIdRef.current;
    if (targetId === prevId) return;

    // 中止 AI + 内联补全
    onBeforeSwitch();

    // 保存上一章（此刻编辑器内容必然属于 prevId）
    debouncedSave.cancel();
    if (editor) {
      const html = editor.getHTML();
      onDraftChange?.(prevId, html);
      setChapters((prev) => prev.map((c) => (c.id === prevId ? { ...c, novel_content: html } : c)));
      onSaveStateChange?.('saving');
      saveSerialized(prevId, html).then(() => onSaveStateChange?.('saved')).catch((err) => {
        console.error('switch chapter autosave failed', err);
        onSaveStateChange?.('error');
        toast.error('切章保存失败', { description: '上一章内容可能未保存' });
      });
    }

    // 目标章节内容由 EditorRoot key 重挂载加载，这里只更新章节归属状态。
    // currentIdRef 先于 setCurrentId 同步：重挂载瞬间的 onUpdate/卸载 flush 能读到正确 id。
    currentIdRef.current = targetId;
    setCurrentId(targetId);
    // 滚动容器（WritePageEditor 的 main）不随 EditorRoot 重挂载，需手动回顶
    requestAnimationFrame(() => { editorScrollRef.current?.scrollTo({ top: 0, behavior: 'auto' }); });
    onCurrentChapterChange?.(targetId);
  }, [debouncedSave, onBeforeSwitch, onCurrentChapterChange, onDraftChange, onSaveStateChange, setChapters, editorRef, currentIdRef, editorScrollRef, setCurrentId, saveSerialized]);

  // ── 外部 initialChapter.id 变化时自动切换 ──
  // 用 ref 取最新 performSwitch：effect 只在 externalChapterId 真正变化时触发，
  // 不依赖 performSwitch 引用稳定（父组件回调每次渲染新建会让 useCallback 失效）。
  const performSwitchRef = useRef(performSwitch);
  useEffect(() => {
    performSwitchRef.current = performSwitch;
  }, [performSwitch]);

  useEffect(() => {
    if (externalChapterId !== currentIdRef.current) performSwitchRef.current(externalChapterId);
  }, [externalChapterId, currentIdRef]);

  const switchChapter = useCallback((chapterId: number) => performSwitchRef.current(chapterId), []);

  return { debouncedSave, switchChapter };
}
