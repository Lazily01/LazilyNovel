/**
 * 章节切换 + 自动保存 hook。
 *
 * 从 WritePage.tsx 提取：管理 debouncedSave、performSwitch、退出 flush、initialChapter 同步。
 *
 * 章节内容切换由 WritePageEditor 的 setContent effect 完成（编辑器实例复用、不随章节
 * 重挂载，见该文件注释），performSwitch 只负责更新章节归属状态——编辑器仍持有旧章
 * 内容时以旧章节 id 触发 onUpdate 会写错章。
 *
 * 保存三层兜底：
 *   1. 防抖 1s + maxWait 5s：连续敲字不停顿时，每 5s 至少落库一次。
 *      只有 trailing 防抖时，一直不停顿的输入会导致保存无限期不触发。
 *   2. pagehide / visibilitychange(hidden) / 组件卸载：取消防抖后立即以 keepalive 发出，
 *      页面被销毁时请求仍尽量送达（普通 fetch 会被浏览器中断）。
 *   3. localStorage 草稿：发起请求前先写本地，服务器确认落库后删除；失败或中断则留下，
 *      下次打开该章时可恢复（见 useDraftRecovery）。
 *
 * 保存的第四层是**服务端乐观锁**（content_version）：每次 PUT 带上「我这一版是服务端
 * 哪个版本」，服务端对不上回 409 并且一个字都不写。它挡的是本机兜底挡不住的情况——
 * 另一个标签页/另一台设备已经写进去了新内容。收到 409 时：
 *   - 不在原地重试（重试必然还冲突，只会刷屏），清掉防抖、状态置 'conflict'；
 *   - 本地草稿保留（persist 已在发请求前写好，失败分支不删），正文一个字不丢；
 *   - 提示用户二选一：以本地为准强制覆盖（不带 base_version 重发），或放弃本地改动。
 */
import { useCallback, useEffect, useRef } from 'react';
import type { RefObject } from 'react';
import { toast } from 'sonner';
import { useDebouncedCallback } from 'use-debounce';
import type { EditorInstance } from 'novel';
import { ApiError, updateChapterContent, type Chapter } from '../../lib/api';
import { clearDraft, readDraft, writeDraft } from './draftStore';
import { getVersion, observeChapters, observeVersion } from './contentVersions';
import type { SaveState } from './types';

/** 同章的冲突提示共用一个 toast id：持续输入时反复 409 也只留最新那一条。 */
function conflictToastId(chapterId: number): string {
  return `content-conflict-${chapterId}`;
}

interface Opts {
  editorRef: RefObject<EditorInstance | null>;
  currentIdRef: RefObject<number>;
  editorContentChapterIdRef: RefObject<number>;
  editorScrollRef: RefObject<HTMLElement | null>;
  setCurrentId: (id: number) => void;
  setChapters: React.Dispatch<React.SetStateAction<Chapter[]>>;
  /** 当前章节列表：用来把服务端版本记进账本（新加载/刷新后令牌要跟上） */
  chapters?: Chapter[];
  /** 切章时中止 AI 并清理内联补全 */
  onBeforeSwitch: () => void;
  onDraftChange?: (chapterId: number, html: string) => void;
  onCurrentChapterChange?: (chapterId: number) => void;
  onSaveStateChange?: (state: SaveState) => void;
  /** 当前编辑器装着 AI 预览（生成中或等待重载）时，不得当成作者正文保存。 */
  hasAIEditorPreview?: () => boolean;
  /** 外部传入的 initialChapter.id，变化时自动切换 */
  externalChapterId: number;
}

export function useChapterSwitch({
  editorRef,
  currentIdRef,
  editorContentChapterIdRef,
  editorScrollRef,
  setCurrentId,
  setChapters,
  chapters,
  onBeforeSwitch,
  onDraftChange,
  onCurrentChapterChange,
  onSaveStateChange,
  hasAIEditorPreview,
  externalChapterId,
}: Opts) {
  // ── 保存串行化 ──
  // 每个章节一条 promise 链：后发保存必须等先发完成再落库。
  // 否则防抖保存在途时切章，performSwitch 再发一个直接保存，
  // 旧内容的请求后到达会覆盖新内容（内容回退丢字）。
  const saveChainsRef = useRef(new Map<number, Promise<unknown>>());

  // 请求发出不等于已保存。退出时在途请求由本地草稿兜底，失败请求可以重发。
  const lastPersistedRef = useRef<{
    chapterId: number; html: string; status: 'pending' | 'saved' | 'failed';
  } | null>(null);

  // 本实例收到过输入的章节（保存请求真的发出过）。
  //
  // 用途是区分"编辑器里的内容是谁放进去的"：没收到过输入，说明编辑器里是刚从服务端
  // 加载进来的那一版。此时若本地已经躺着一份草稿（上次会话保存失败留下的、用户还没
  // 决定是否恢复的内容），就绝不能拿这一版去写草稿、也不能在保存成功后删草稿——
  // 那等于把用户还没处理的东西直接抹掉。在途保存同样算（防抖还没到 1s，用户已经敲过字）。
  const touchedChaptersRef = useRef(new Set<number>());
  // 恢复草稿必须沿用写下草稿时的版本；409 后也冻结旧版本，直到作者明确强制覆盖。
  // -1 表示旧格式草稿没有版本号：保守地让服务端返回 409，绝不无条件覆盖。
  const draftBaseVersionsRef = useRef(new Map<number, number>());
  const chaptersRef = useRef(chapters);
  chaptersRef.current = chapters;

  function isUnchanged(chapterId: number, html: string): boolean {
    const saved = chaptersRef.current?.find((chapter) => chapter.id === chapterId)?.novel_content;
    if (saved == null) return false;
    if (saved === html) return true;
    return !saved.trim() && (html === '<p></p>' || html === '<p><br></p>');
  }

  /**
   * 这次落库是否该动本地草稿（写入 / 成功后清除）。
   *
   * 「不该动」的判据见 touchedChaptersRef 注释：编辑器里是刚加载进来的那一版，
   * 而本地已经躺着一份待用户处理的草稿。
   */
  function shouldTouchDraft(chapterId: number): boolean {
    return (
      touchedChaptersRef.current.has(chapterId) || debouncedSave.isPending() || readDraft(chapterId) === null
    );
  }

  /**
   * 真正发 PUT。带服务端给的版本号做乐观锁，响应里的新版本记回账本。
   *
   * force=true 表示用户已明确选择以本地为准（冲突提示里的「保留我的版本」）：
   * 不带令牌，服务端按无条件覆盖处理。
   */
  const sendSave = useCallback(
    (chapterId: number, html: string, opts: { keepalive?: boolean; force?: boolean } = {}) => {
      const baseVersion = opts.force ? undefined : (draftBaseVersionsRef.current.get(chapterId) ?? getVersion(chapterId));
      // A queued save may now follow a confirmed earlier version. Keep its
      // recovery token aligned with the version actually sent to the server.
      const draft = readDraft(chapterId);
      if (!opts.force && draft?.html === html && draft.baseVersion !== baseVersion) {
        writeDraft(chapterId, html, baseVersion);
      }
      return updateChapterContent(chapterId, html, { keepalive: opts.keepalive, baseVersion }).then(
        (res) => {
          observeVersion(chapterId, res?.content_version);
          draftBaseVersionsRef.current.delete(chapterId);
          return res;
        },
        (error) => {
          if (error instanceof ApiError && error.status === 409) {
            draftBaseVersionsRef.current.set(chapterId, baseVersion ?? -1);
          }
          throw error;
        },
      );
    },
    [],
  );

  const saveSerialized = useCallback(
    (chapterId: number, html: string, force = false): Promise<unknown> => {
      const prev = saveChainsRef.current.get(chapterId);
      // 令牌在**执行时**读：排在前面那次保存刚把新版本写进账本，这次要用的就是它
      const send = () => sendSave(chapterId, html, { force });
      // 无在途保存时立即发起（同步调用），有则排在其后，保证落库顺序 = 调用顺序
      const next = prev ? prev.catch(() => {}).then(send) : send();
      saveChainsRef.current.set(chapterId, next);
      return next;
    },
    [sendSave],
  );

  const isLatestContent = useCallback((chapterId: number, html: string) => {
    const last = lastPersistedRef.current;
    return last?.chapterId === chapterId && last.html === html
      && (editorContentChapterIdRef.current !== chapterId || editorRef.current?.getHTML() === html);
  }, [editorContentChapterIdRef, editorRef]);

  // ── 落库统一入口 ──
  // 先写本地草稿再发请求：请求失败或被中断时草稿还在，服务器确认后才删除。
  const persist = useCallback(
    (chapterId: number, html: string, force = false): Promise<unknown> => {
      const touchDraft = shouldTouchDraft(chapterId);
      if (touchDraft) writeDraft(chapterId, html, draftBaseVersionsRef.current.get(chapterId) ?? getVersion(chapterId));
      const pending = { chapterId, html, status: 'pending' as 'pending' | 'saved' | 'failed' };
      lastPersistedRef.current = pending;
      const next = saveSerialized(chapterId, html, force);
      next.then(
        () => {
          pending.status = 'saved';
          if (touchDraft) clearDraft(chapterId, html);
        },
        () => { pending.status = 'failed'; },
      );
      return next;
    },
    [saveSerialized],
  );

  /** 用户在冲突提示里选了「保留我的版本」：丢掉令牌重发一次，以本地为准。 */
  const forceSave = useCallback(
    (chapterId: number, html: string) => {
      toast.dismiss(conflictToastId(chapterId));
      touchedChaptersRef.current.add(chapterId);
      onSaveStateChange?.('saving');
      persist(chapterId, html, true).then(
        () => {
          if (!isLatestContent(chapterId, html)) return;
          onDraftChange?.(chapterId, html);
          setChapters((prev) => prev.map((c) => (c.id === chapterId ? { ...c, novel_content: html } : c)));
          onSaveStateChange?.('saved');
        },
        (error) => {
          console.error('force save failed', error);
          onSaveStateChange?.('error');
          toast.error('保存失败', { description: '本地草稿已保留，可稍后重试' });
        },
      );
    },
    [onDraftChange, onSaveStateChange, persist, setChapters, isLatestContent],
  );

  /**
   * 保存失败的统一出口。409 单独对待：
   *   - 不重试（同样的过期令牌再发还是冲突，只会刷屏）；
   *   - 状态置 'conflict'（徽标显示「有冲突」，与网络故障区分开）；
   *   - 同章的冲突提示复用固定 id，只留一条；
   *   - 草稿已在发请求前写本地，正文一个字不丢；再给一个「以本地为准」的出口。
   *
   * 400 blank_content（空正文守卫）也要单独对待：重试永远不会成功，说「请检查网络连接」
   * 是把作者往错方向带；而草稿里就是一个空文档，留着它只会反复弹「恢复草稿」。
   */
  const handleSaveError = useCallback(
    (chapterId: number, html: string, error: unknown, fallbackMessage: string) => {
      if (error instanceof ApiError && error.status === 409) {
        onSaveStateChange?.('conflict');
        toast.error('这一章在别处被改过了', {
          id: conflictToastId(chapterId),
          description: '你手里这版比服务端旧。文字已留在本地草稿，请选择以哪边为准。',
          duration: Number.POSITIVE_INFINITY,
          action: { label: '保留我的版本', onClick: () => forceSave(chapterId, html) },
        });
        return;
      }
      if (error instanceof ApiError && error.detail?.reason === 'blank_content') {
        // 空文档草稿没有内容可救，清掉；服务端那一版正文原样保留
        clearDraft(chapterId, html);
        onSaveStateChange?.('error');
        toast.error('这一章已有正文，空正文没有保存', {
          description: '清空会让正文消失，服务端拒绝写入。旧正文仍在，重新载入即可取回。',
          duration: 8000,
        });
        return;
      }
      console.error(fallbackMessage, error);
      onSaveStateChange?.('error');
      toast.error(fallbackMessage, { description: '已保留本地草稿，请检查网络连接', duration: 8000 });
    },
    [forceSave, onSaveStateChange],
  );

  // 章节列表（首次加载 / 切书刷新）带来的版本记进账本 —— 令牌要跟上服务端当前版本
  useEffect(() => {
    if (chapters?.length) observeChapters(chapters);
  }, [chapters]);

  // ── Debounced save ──
  // maxWait：连续输入不停顿时最多攒 5s 就落库一次，避免"一直在写就一直没有保存"。
  const debouncedSave = useDebouncedCallback(
    async (chapterId: number, html: string) => {
      touchedChaptersRef.current.add(chapterId);
      try {
        onSaveStateChange?.('saving');
        await persist(chapterId, html);
        if (!isLatestContent(chapterId, html)) return;
        onDraftChange?.(chapterId, html);
        setChapters((prev) => prev.map((c) => (c.id === chapterId ? { ...c, novel_content: html } : c)));
        onSaveStateChange?.('saved');
      } catch (error) {
        handleSaveError(chapterId, html, error, '自动保存失败');
      }
    },
    1000,
    { maxWait: 5000 },
  );

  /** 重开后恢复草稿：先冻结草稿原版本，再进入现有自动保存与 409 确认流程。 */
  const restoreDraft = useCallback((chapterId: number, html: string, baseVersion?: number) => {
    draftBaseVersionsRef.current.set(chapterId, baseVersion ?? -1);
    debouncedSave(chapterId, html);
  }, [debouncedSave]);

  /** 手动立即保存：与自动保存共用草稿、串行化和乐观锁，不走浏览器原生页面保存。 */
  const saveNow = useCallback(async (): Promise<boolean> => {
    if (hasAIEditorPreview?.()) {
      toast.info('AI 正在写入本章，暂时不能手动保存');
      return false;
    }
    const editor = editorRef.current;
    if (!editor) return false;

    const chapterId = editorContentChapterIdRef.current;
    const html = editor.getHTML();
    debouncedSave.cancel();

    const last = lastPersistedRef.current;
    if (last?.chapterId === chapterId && last.html === html && last.status === 'saved') {
      onSaveStateChange?.('saved');
      toast.success('已保存');
      return true;
    }

    touchedChaptersRef.current.add(chapterId);
    onSaveStateChange?.('saving');
    try {
      await persist(chapterId, html);
      if (!isLatestContent(chapterId, html)) return false;
      onDraftChange?.(chapterId, html);
      setChapters((prev) => prev.map((c) => (c.id === chapterId ? { ...c, novel_content: html } : c)));
      onSaveStateChange?.('saved');
      toast.success('已保存');
      return true;
    } catch (error) {
      handleSaveError(chapterId, html, error, '保存失败');
      return false;
    }
  }, [
    debouncedSave,
    editorRef,
    editorContentChapterIdRef,
    hasAIEditorPreview,
    handleSaveError,
    isLatestContent,
    onDraftChange,
    onSaveStateChange,
    persist,
    setChapters,
  ]);

  // ── 页面消失 / 卸载时立即保存 ──
  // 不串行化、不等防抖：页面正在销毁，必须立刻以 keepalive 发出。
  const flushOnExit = useCallback(() => {
    if (hasAIEditorPreview?.()) return;
    const editor = editorRef.current;
    const chapterId = editorContentChapterIdRef.current;
    if (!editor) return;
    const html = editor.getHTML();
    const last = lastPersistedRef.current;
    const sameRequest = last?.chapterId === chapterId && last.html === html;
    if (sameRequest && last.status === 'saved') return;
    if (!sameRequest && !touchedChaptersRef.current.has(chapterId)
      && !debouncedSave.isPending() && isUnchanged(chapterId, html)) {
      debouncedSave.cancel();
      return;
    }
    const touchDraft = shouldTouchDraft(chapterId);
    debouncedSave.cancel();
    if (touchDraft) writeDraft(chapterId, html, draftBaseVersionsRef.current.get(chapterId) ?? getVersion(chapterId));
    if (sameRequest && last.status === 'pending') return;
    const pending = { chapterId, html, status: 'pending' as 'pending' | 'saved' | 'failed' };
    lastPersistedRef.current = pending;
    sendSave(chapterId, html, { keepalive: true }).then(
      () => {
        pending.status = 'saved';
        if (touchDraft) clearDraft(chapterId, html);
      },
      () => { pending.status = 'failed'; },
    );
  }, [debouncedSave, editorRef, editorContentChapterIdRef, hasAIEditorPreview, sendSave]);

  useEffect(() => {
    const onPageHide = () => flushOnExit();
    const onVisibilityChange = () => {
      // hidden 覆盖移动端切后台/锁屏——这些场景不一定有 pagehide，且可能被系统直接杀掉
      if (globalThis.document?.visibilityState === 'hidden') flushOnExit();
    };
    globalThis.addEventListener?.('pagehide', onPageHide);
    globalThis.document?.addEventListener?.('visibilitychange', onVisibilityChange);
    return () => {
      globalThis.removeEventListener?.('pagehide', onPageHide);
      globalThis.document?.removeEventListener?.('visibilitychange', onVisibilityChange);
      // 组件卸载（SPA 内离开编辑页）同样要兜住最后一段内容
      flushOnExit();
    };
  }, [flushOnExit]);

  // ── 章节切换核心 ──
  const performSwitch = useCallback((targetId: number) => {
    const editor = editorRef.current;
    const prevId = currentIdRef.current;
    if (targetId === prevId) return;

    // 中止 AI + 内联补全
    onBeforeSwitch();

    // 保存上一章（此刻编辑器内容必然属于 prevId）
    debouncedSave.cancel();
    if (editor && editorContentChapterIdRef.current === prevId && !hasAIEditorPreview?.()) {
      const html = editor.getHTML();
      onDraftChange?.(prevId, html);
      setChapters((prev) => prev.map((c) => (c.id === prevId ? { ...c, novel_content: html } : c)));
      if (!isUnchanged(prevId, html)) {
        onSaveStateChange?.('saving');
        persist(prevId, html)
          .then(() => onSaveStateChange?.('saved'))
          .catch((err) => handleSaveError(prevId, html, err, '切章保存失败'));
      }
    }

    // 目标章节内容由 WritePageEditor 的 setContent effect 加载，这里只更新章节归属状态。
    // currentIdRef 先于 setCurrentId 同步：切换瞬间的 onUpdate/退出 flush 能读到正确 id。
    currentIdRef.current = targetId;
    setCurrentId(targetId);
    // 滚动容器（WritePageEditor 的 main）不随内容切换重建，需手动回顶
    requestAnimationFrame(() => { editorScrollRef.current?.scrollTo({ top: 0, behavior: 'auto' }); });
    onCurrentChapterChange?.(targetId);
  }, [debouncedSave, onBeforeSwitch, onCurrentChapterChange, onDraftChange, onSaveStateChange, setChapters, editorRef, currentIdRef, editorContentChapterIdRef, editorScrollRef, setCurrentId, persist, handleSaveError, hasAIEditorPreview]);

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

  // 试读稿只在作者点击采纳后落库。沿用保存队列，禁止拿后来观测到的版本覆盖新稿。
  const adoptPreview = useCallback(async (id: number, original: string, version: number, html: string) => {
    const unchanged = () => currentIdRef.current === id && editorContentChapterIdRef.current === id
      && editorRef.current?.getHTML() === original && !hasAIEditorPreview?.() && !debouncedSave.isPending();
    const send = async () => {
      if (!unchanged() || getVersion(id) !== version || draftBaseVersionsRef.current.has(id) || readDraft(id)) {
        throw new Error('原稿已变化或存在未保存的修改，请核对后重新试读');
      }
      const result = await updateChapterContent(id, html, { baseVersion: version });
      observeVersion(id, result.content_version);
      if (!unchanged()) throw new Error('已保存到原章节，编辑器内容有变化，请重新打开核对');
      const editor = editorRef.current!;
      editor.commands.setContent(html, false);
      const saved = editor.getHTML();
      const words = editor.getText().replace(/\s+/g, '').length;
      lastPersistedRef.current = { chapterId: id, html: saved, status: 'saved' };
      setChapters(prev => prev.map(c => c.id === id
        ? { ...c, novel_content: saved, word_count: words, content_version: result.content_version } : c));
      onDraftChange?.(id, saved);
      onSaveStateChange?.('saved');
      return words;
    };
    const pending = (saveChainsRef.current.get(id) ?? Promise.resolve()).then(send);
    saveChainsRef.current.set(id, pending.catch(() => undefined));
    return pending;
  }, [currentIdRef, editorContentChapterIdRef, editorRef, hasAIEditorPreview, debouncedSave, setChapters, onDraftChange, onSaveStateChange]);

  // 服务端已写入本版本。同步编辑缓冲、目录、退出保存基线，不能再发一次 PUT。
  function acceptRestoredVersion(id: number, html: string) {
    const editor = editorRef.current;
    const active = editor && !editor.isDestroyed && currentIdRef.current === id && editorContentChapterIdRef.current === id;
    if (active) {
      debouncedSave.cancel();
      editor.commands.setContent(html || '<p></p>', false);
      html = editor.getHTML();
      lastPersistedRef.current = { chapterId: id, html, status: 'saved' };
      onSaveStateChange?.('saved');
    }
    const words = active ? editor.getText().replace(/\s+/g, '').length : undefined;
    setChapters(prev => prev.map(c => c.id === id
      ? { ...c, novel_content: html, word_count: words ?? c.word_count, content_version: getVersion(id) } : c));
    onDraftChange?.(id, html);
    return words;
  }

  return { debouncedSave, restoreDraft, switchChapter, saveNow, adoptPreview, acceptRestoredVersion };
}
