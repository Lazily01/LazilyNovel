/**
 * 检测某章是否存在"未确认落库"的本地草稿，交给用户决定是否恢复。
 *
 * 提示时机只有两个，都是为了不打扰正常写作：
 *   - 章节加载后：本地草稿与当前内容不同 → 上一次保存没成功（保存成功时草稿已被删除）
 *   - 保存报错时（saveState === 'error'）：此时草稿里一定写着服务端没有的内容
 *
 * 「恢复」不删除草稿：要等这次保存被服务端确认（persist 成功时才清），
 * 否则恢复动作本身再失败、页面又关掉，内容就彻底没了。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { clearDraft, readDraft, type Draft } from './draftStore';
import type { SaveState } from './types';

interface Opts {
  /** 当前章节：读 id 与当前内容（novel_content）做比对 */
  chapter: { id: number; novel_content?: string | null };
  saveState: SaveState;
  /** 用户确认恢复：调用方负责把 html 写回编辑器并触发一次保存 */
  onRestore: (html: string, chapterId: number, baseVersion?: number) => void;
}

export interface DraftRecovery {
  /** 待用户处理的草稿，null 表示没有 */
  draft: Draft | null;
  restore: () => void;
  discard: () => void;
}

/**
 * 草稿里一个字符都没有（`<p></p>` 这类空文档）。
 *
 * 这种草稿没有东西可恢复，而它出现的原因通常是服务端**拒绝**了一次清空正文
 * （chapters.py 的空正文守卫：已有正文的章节不许被写空），重放它也照样被拒。
 * 所以不进恢复提示 —— 否则作者看到的是「发现未保存草稿 · 0 字」，点恢复再失败一次。
 */
function isBlankDraft(html: string): boolean {
  return html.replace(/<[^>]*>/g, '').trim() === '';
}

/** 内容等价比较：空段落与空白差异不算「未保存」。 */
function sameDocument(left: string, right: string | null | undefined): boolean {
  const normalize = (value: string) =>
    value
      .replace(/<p><br\s*\/?><\/p>|<p><\/p>/gi, '')
      .replace(/\s+/g, ' ')
      .trim();
  return normalize(left) === normalize(right ?? '');
}

export function useDraftRecovery({ chapter, saveState, onRestore }: Opts): DraftRecovery {
  const [draft, setDraft] = useState<Draft | null>(null);
  // 本次会话已处理过的章节：恢复或忽略后不再重复弹，避免反复打扰
  const handledRef = useRef<Set<number>>(new Set());
  // 供只在 chapter.id 变化时触发的 effect 读到最新内容，避免把 novel_content 放进依赖
  const chapterRef = useRef(chapter);
  chapterRef.current = chapter;

  useEffect(() => {
    const current = chapterRef.current;
    if (handledRef.current.has(current.id)) {
      setDraft(null);
      return;
    }
    const found = readDraft(current.id);
    // 草稿与当前内容一致说明服务器已经存下了（例如退出 flush 的请求其实送达了），不必打扰
    if (!found || isBlankDraft(found.html) || sameDocument(found.html, current.novel_content)) {
      setDraft(null);
      return;
    }
    setDraft(found);
  }, [chapter.id]);

  // 服务端正文后到时再判一次：重启/切章后 chapter.novel_content 可能晚于 id 到位。
  useEffect(() => {
    if (!draft) return;
    if (sameDocument(draft.html, chapter.novel_content)) {
      clearDraft(chapter.id, draft.html);
      setDraft(null);
    }
  }, [chapter.id, chapter.novel_content, draft]);

  useEffect(() => {
    if (saveState !== 'error') return;
    const current = chapterRef.current;
    if (handledRef.current.has(current.id)) return;
    const found = readDraft(current.id);
    if (!found || isBlankDraft(found.html)) return;
    // 保存报错不一定代表服务端没收到：响应丢失时正文可能已 commit。
    // 与当前服务端内容一致就清草稿，不再弹「发现未保存」。
    if (sameDocument(found.html, current.novel_content)) {
      clearDraft(current.id, found.html);
      setDraft(null);
      return;
    }
    setDraft(found);
  }, [saveState, chapter.id, chapter.novel_content]);

  const restore = useCallback(() => {
    const chapterId = chapterRef.current.id;
    const found = readDraft(chapterId);
    if (!found) {
      setDraft(null);
      return;
    }
    handledRef.current.add(chapterId);
    onRestore(found.html, chapterId, found.baseVersion);
    setDraft(null);
  }, [onRestore]);

  const discard = useCallback(() => {
    const chapterId = chapterRef.current.id;
    handledRef.current.add(chapterId);
    clearDraft(chapterId);
    setDraft(null);
  }, []);

  return { draft, restore, discard };
}
