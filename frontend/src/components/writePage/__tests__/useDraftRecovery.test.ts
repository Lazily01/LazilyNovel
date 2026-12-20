import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { clearDraft, readDraft, writeDraft } from '../draftStore';
import { useDraftRecovery } from '../useDraftRecovery';
import type { SaveState } from '../types';

const chapter = (id: number, content: string) => ({ id, novel_content: content });

function setup(opts: { chapterId?: number; content?: string; saveState?: SaveState; draft?: string | null }) {
  const chapterId = opts.chapterId ?? 1;
  if (opts.draft != null) writeDraft(chapterId, opts.draft);
  const onRestore = vi.fn();
  const view = renderHook(
    ({ id, content, saveState }: { id: number; content: string; saveState: SaveState }) =>
      useDraftRecovery({
        chapter: chapter(id, content),
        saveState,
        onRestore,
      }),
    { initialProps: { id: chapterId, content: opts.content ?? '<p>server</p>', saveState: opts.saveState ?? 'saved' } },
  );
  return { ...view, onRestore };
}

describe('useDraftRecovery', () => {
  beforeEach(() => localStorage.clear());

  it('加载章节时发现不同内容的草稿 → 提示恢复', () => {
    const { result } = setup({ content: '<p>server</p>', draft: '<p>未保存的新内容</p>' });
    expect(result.current.draft?.html).toBe('<p>未保存的新内容</p>');
  });

  it('草稿与当前内容一致时不打扰（说明其实已落库）', () => {
    const { result } = setup({ content: '<p>same</p>', draft: '<p>same</p>' });
    expect(result.current.draft).toBeNull();
  });

  it('没有草稿时不提示', () => {
    const { result } = setup({ content: '<p>server</p>', draft: null });
    expect(result.current.draft).toBeNull();
  });

  it('保存报错但服务端正文已一致 → 不提示，清掉草稿', () => {
    const { result, rerender } = setup({ content: '<p>x</p>', draft: '<p>x</p>', saveState: 'saved' });
    expect(result.current.draft).toBeNull();

    rerender({ id: 1, content: '<p>x</p>', saveState: 'error' });

    expect(result.current.draft).toBeNull();
    expect(readDraft(1)).toBeNull();
  });

  it('保存报错且服务端仍是旧内容 → 提示恢复', () => {
    const { result, rerender } = setup({ content: '<p>old</p>', draft: '<p>new</p>', saveState: 'saved' });
    expect(result.current.draft).not.toBeNull();

    rerender({ id: 1, content: '<p>old</p>', saveState: 'error' });

    expect(result.current.draft?.html).toBe('<p>new</p>');
  });

  it('恢复：回传草稿内容，但不删草稿（等保存确认后再删）', () => {
    const { result, onRestore } = setup({ content: '<p>server</p>', draft: '<p>new</p>' });

    act(() => result.current.restore());

    expect(onRestore).toHaveBeenCalledWith('<p>new</p>', 1, undefined);
    expect(result.current.draft).toBeNull();
    // 草稿仍在本地：这次保存失败也不至于丢
    expect(readDraft(1)?.html).toBe('<p>new</p>');
  });

  it('恢复时把草稿原版本交给保存流程', () => {
    writeDraft(1, '<p>旧稿</p>', 6);
    const { result, onRestore } = setup({ content: '<p>服务端新稿</p>' });

    act(() => result.current.restore());

    expect(onRestore).toHaveBeenCalledWith('<p>旧稿</p>', 1, 6);
  });

  it('丢弃：删掉本地草稿且不再提示', () => {
    const { result } = setup({ content: '<p>server</p>', draft: '<p>new</p>' });

    act(() => result.current.discard());

    expect(result.current.draft).toBeNull();
    expect(readDraft(1)).toBeNull();
  });

  it('处理过的章节在同一会话内不再重复提示', () => {
    const { result, rerender } = setup({ content: '<p>server</p>', draft: '<p>new</p>' });
    act(() => result.current.discard());

    // 切走再切回同一章
    rerender({ id: 2, content: '<p>other</p>', saveState: 'saved' });
    rerender({ id: 1, content: '<p>server</p>', saveState: 'saved' });

    expect(result.current.draft).toBeNull();
  });

  it('草稿已被外部清除时不误报', () => {
    const { result, rerender } = setup({ content: '<p>server</p>', draft: '<p>new</p>' });
    expect(result.current.draft).not.toBeNull();

    // 模拟保存成功：useChapterSwitch 清掉草稿后切章
    clearDraft(1);
    rerender({ id: 2, content: '<p>other</p>', saveState: 'saved' });

    expect(result.current.draft).toBeNull();
  });

  it('空文档草稿不提示恢复（服务端本来就拒绝清空，弹了也重放不了）', () => {
    // 服务端有正文、本地草稿是空文档：这正是「清空正文被守卫拒掉」留下的残渣
    for (const blank of ['<p></p>', '<p><br></p>', '   \n  ']) {
      localStorage.clear();
      const { result } = setup({ content: '<p>服务端正文</p>', draft: blank });
      expect(result.current.draft, `草稿 ${JSON.stringify(blank)} 不该弹恢复`).toBeNull();
    }
  });

  it('保存报错时空文档草稿也不提示', () => {
    const { result, rerender } = setup({ content: '<p>服务端正文</p>', draft: '<p></p>', saveState: 'saved' });
    rerender({ id: 1, content: '<p>服务端正文</p>', saveState: 'error' });
    expect(result.current.draft).toBeNull();
  });
});
