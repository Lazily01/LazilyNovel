import { act, renderHook } from '@testing-library/react';
import { toast } from 'sonner';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { EditorInstance } from 'novel';

import { ApiError, updateChapterContent } from '../../../lib/api';
import { resetVersions } from '../contentVersions';
import { readDraft, writeDraft } from '../draftStore';
import { useChapterSwitch } from '../useChapterSwitch';

// 只替换请求函数，其它导出（ApiError）保持真实：409 分支要 instanceof ApiError
vi.mock('../../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/api')>()),
  updateChapterContent: vi.fn(() => Promise.resolve()),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), dismiss: vi.fn() } }));

const chapters = [
  { id: 1, story_id: 10, volume_id: 1, chapter_number: 1, title: '第一章', novel_content: '<p>old</p>', content_version: 7, created_at: '', messages: [], images: [] },
  { id: 2, story_id: 10, volume_id: 1, chapter_number: 2, title: '第二章', novel_content: '<p>next</p>', content_version: 3, created_at: '', messages: [], images: [] },
];

function createOptions(html = '<p></p>') {
  const editor = {
    getHTML: () => html,
    getText: () => 'next',
    commands: { setContent: vi.fn(), focus: vi.fn() },
  };
  return {
    editorRef: { current: editor as unknown as EditorInstance },
    chaptersRef: { current: chapters },
    currentIdRef: { current: 1 },
    editorContentChapterIdRef: { current: 1 },
    initialContentHTML: { current: '<p>old</p>' },
    editorScrollRef: { current: null },
    setCurrentId: vi.fn(),
    setChapters: vi.fn(),
    chapters,
    setWordCount: vi.fn(),
    onBeforeSwitch: vi.fn(),
    onDraftChange: vi.fn(),
    onCurrentChapterChange: vi.fn(),
    onSaveStateChange: vi.fn(),
    hasAIEditorPreview: () => false,
    externalChapterId: 1,
  };
}

describe('useChapterSwitch', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    resetVersions();
    vi.mocked(updateChapterContent).mockImplementation(() =>
      Promise.resolve({ ok: true, saved_at: '', content_version: 8 }),
    );
  });

  it('persists an empty document before switching chapters', () => {
    const options = createOptions();
    const { result } = renderHook(() => useChapterSwitch(options));

    act(() => result.current.switchChapter(2));

    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p></p>', { keepalive: undefined, baseVersion: 7 });
    expect(options.onDraftChange).toHaveBeenCalledWith(1, '<p></p>');
  });

  it('does not save a chapter that was only opened and switched away from', () => {
    const options = createOptions('<p>old</p>');
    const { result } = renderHook(() => useChapterSwitch(options));

    act(() => result.current.switchChapter(2));

    expect(updateChapterContent).not.toHaveBeenCalled();
  });

  it('does not save the old editor body as the newly selected chapter during the content-switch gap', () => {
    const options = createOptions('<p>first chapter edit</p>');
    const { result } = renderHook(() => useChapterSwitch(options));

    act(() => result.current.switchChapter(2));
    act(() => window.dispatchEvent(new Event('pagehide')));

    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>first chapter edit</p>', {
      keepalive: undefined, baseVersion: 7,
    });
    expect(vi.mocked(updateChapterContent).mock.calls.every(([id]) => id === 1)).toBe(true);
  });

  it('does not misattribute the old editor body on rapid successive switches', () => {
    const options = createOptions('<p>first chapter edit</p>');
    const { result } = renderHook(() => useChapterSwitch(options));

    act(() => result.current.switchChapter(2));
    act(() => result.current.switchChapter(3));

    expect(vi.mocked(updateChapterContent).mock.calls.every(([id]) => id === 1)).toBe(true);
  });

  it('does not persist an in-progress AI preview on switch or pagehide', () => {
    const options = createOptions('<p>unfinished AI preview</p>');
    options.hasAIEditorPreview = () => true;
    const { result } = renderHook(() => useChapterSwitch(options));

    act(() => result.current.switchChapter(2));
    act(() => window.dispatchEvent(new Event('pagehide')));

    expect(updateChapterContent).not.toHaveBeenCalled();
  });

  it('does not bump the version when an untouched blank chapter becomes hidden', () => {
    const options = createOptions('<p></p>');
    options.chapters = [{ ...chapters[0], novel_content: '' }, chapters[1]];
    renderHook(() => useChapterSwitch(options));

    act(() => window.dispatchEvent(new Event('pagehide')));

    expect(updateChapterContent).not.toHaveBeenCalled();
  });

  it('uses a keepalive request for the final unmount save', () => {
    const options = createOptions('<p>latest</p>');
    const { unmount } = renderHook(() => useChapterSwitch(options));

    unmount();

    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>latest</p>', { keepalive: true, baseVersion: 7 });
  });

  it('连续输入不停顿时，maxWait(5s) 内至少落库一次', async () => {
    vi.useFakeTimers();
    try {
      const options = createOptions('<p>t</p>');
      const { result } = renderHook(() => useChapterSwitch(options));

      // 每 600ms 敲一次：永远攒不满 1s 静默窗口，纯 trailing 防抖会一直不保存
      for (let i = 0; i < 10; i += 1) {
        // 注意用块体：debouncedSave 返回 promise，直接返回会让 act 变成 async act
        act(() => {
          result.current.debouncedSave(1, `<p>${i}</p>`);
        });
        await act(async () => {
          await vi.advanceTimersByTimeAsync(600);
        });
      }

      expect(updateChapterContent).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('pagehide 时以 keepalive 立即保存', () => {
    const options = createOptions('<p>latest</p>');
    renderHook(() => useChapterSwitch(options));

    act(() => {
      window.dispatchEvent(new Event('pagehide'));
    });

    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>latest</p>', { keepalive: true, baseVersion: 7 });
  });

  it('切后台（visibilitychange→hidden）时立即保存', () => {
    const options = createOptions('<p>latest</p>');
    renderHook(() => useChapterSwitch(options));
    Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });

    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });

    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>latest</p>', { keepalive: true, baseVersion: 7 });

    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
  });

  it('同内容多次退出事件只发一次请求（去重）', () => {
    const options = createOptions('<p>latest</p>');
    renderHook(() => useChapterSwitch(options));

    act(() => {
      window.dispatchEvent(new Event('pagehide'));
      window.dispatchEvent(new Event('pagehide'));
      window.dispatchEvent(new Event('pagehide'));
    });

    expect(updateChapterContent).toHaveBeenCalledTimes(1);
  });

  it('保存成功清除本地草稿', async () => {
    const options = createOptions('<p>x</p>');
    const { result } = renderHook(() => useChapterSwitch(options));

    act(() => {
      result.current.debouncedSave(1, '<p>x</p>');
    });
    await act(async () => {
      await result.current.debouncedSave.flush();
    });

    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>x</p>', { keepalive: undefined, baseVersion: 7 });
    expect(readDraft(1)).toBeNull();
  });

  it('Cmd/Ctrl+S 的 saveNow 立即保存当前编辑器内容并给出成功反馈', async () => {
    const options = createOptions('<p>manual save</p>');
    const { result } = renderHook(() => useChapterSwitch(options));

    let ok = false;
    await act(async () => {
      ok = await result.current.saveNow();
    });

    expect(ok).toBe(true);
    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>manual save</p>', {
      keepalive: undefined,
      baseVersion: 7,
    });
    expect(options.onSaveStateChange).toHaveBeenCalledWith('saving');
    expect(options.onSaveStateChange).toHaveBeenLastCalledWith('saved');
    expect(toast.success).toHaveBeenCalledWith('已保存');
    expect(readDraft(1)).toBeNull();
  });

  it('保存失败保留本地草稿', async () => {
    vi.mocked(updateChapterContent).mockImplementation(() => Promise.reject(new Error('network')));
    const options = createOptions('<p>y</p>');
    const { result } = renderHook(() => useChapterSwitch(options));

    act(() => {
      result.current.debouncedSave(1, '<p>y</p>');
    });
    await act(async () => {
      await result.current.debouncedSave.flush();
    });

    expect(readDraft(1)?.html).toBe('<p>y</p>');
  });

  it('退出 flush 也会先写本地草稿', () => {
    const options = createOptions('<p>bye</p>');
    renderHook(() => useChapterSwitch(options));

    act(() => {
      window.dispatchEvent(new Event('pagehide'));
    });

    expect(readDraft(1)?.html).toBe('<p>bye</p>');
  });

  // 遗留草稿 = 上次会话保存失败留下的、用户还没决定要不要恢复的内容。
  // 用户一个字没敲就关页/切章时，不能拿编辑器里那版旧稿去顶掉它。
  describe('不动用户还没处理的遗留草稿', () => {
    it('没输入过就关页：草稿原样保留', () => {
      writeDraft(1, '<p>断网时写的新内容</p>');
      const options = createOptions('<p>服务端旧稿</p>');
      const { unmount } = renderHook(() => useChapterSwitch(options));

      unmount();

      expect(readDraft(1)?.html).toBe('<p>断网时写的新内容</p>');
    });

    it('没输入过就切章：草稿既不被覆盖也不被清掉', async () => {
      writeDraft(1, '<p>断网时写的新内容</p>');
      const options = createOptions('<p>服务端旧稿</p>');
      const { result } = renderHook(() => useChapterSwitch(options));

      await act(async () => {
        await result.current.switchChapter(2);
      });

      expect(readDraft(1)?.html).toBe('<p>断网时写的新内容</p>');
    });

    it('用户敲过字后，退出 flush 仍以新内容为准', () => {
      writeDraft(1, '<p>更早的遗留草稿</p>');
      const options = createOptions('<p>刚敲的新内容</p>');
      const { result, unmount } = renderHook(() => useChapterSwitch(options));

      act(() => result.current.debouncedSave(1, '<p>刚敲的新内容</p>'));
      unmount();

      expect(readDraft(1)?.html).toBe('<p>刚敲的新内容</p>');
    });
  });

  // 服务端乐观锁：客户端保存带「我这一版是服务端第几版」，对不上就 409 且服务端一个字不写。
  // 这是本机三层兜底挡不住的那类覆盖——另一个标签页/另一台设备刚写进去的新内容。
  describe('正文乐观锁（content_version）', () => {
    it('章节列表带来的版本成为本次保存的 base_version', async () => {
      const options = createOptions('<p>z</p>');
      const { result } = renderHook(() => useChapterSwitch(options));

      act(() => {
        result.current.debouncedSave(1, '<p>z</p>');
      });
      await act(async () => {
        await result.current.debouncedSave.flush();
      });

      expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>z</p>', { keepalive: undefined, baseVersion: 7 });
    });

    it('保存响应里的新版本记回账本，下一次保存带上它', async () => {
      vi.mocked(updateChapterContent).mockImplementation(() =>
        Promise.resolve({ ok: true, saved_at: '', content_version: 42 }),
      );
      const options = createOptions('<p>z</p>');
      const { result } = renderHook(() => useChapterSwitch(options));

      act(() => {
        result.current.debouncedSave(1, '<p>z1</p>');
      });
      await act(async () => {
        await result.current.debouncedSave.flush();
      });
      act(() => {
        result.current.debouncedSave(1, '<p>z2</p>');
      });
      await act(async () => {
        await result.current.debouncedSave.flush();
      });

      // 第二次必须用服务端刚给的新版本，否则每次保存都会自撞 409
      expect(vi.mocked(updateChapterContent).mock.calls[1][2]).toEqual({ keepalive: undefined, baseVersion: 42 });
    });

    it('409 时不重试、状态切 conflict、本地草稿保留', async () => {
      vi.mocked(updateChapterContent).mockImplementation(() =>
        Promise.reject(new ApiError(409, 'conflict', '这一章已在别处被修改')),
      );
      const options = createOptions('<p>我的新内容</p>');
      const { result } = renderHook(() => useChapterSwitch(options));

      act(() => {
        result.current.debouncedSave(1, '<p>我的新内容</p>');
      });
      await act(async () => {
        await result.current.debouncedSave.flush();
      });

      // 过期令牌重发必然还冲突：只发一次，不刷屏
      expect(updateChapterContent).toHaveBeenCalledTimes(1);
      expect(options.onSaveStateChange).toHaveBeenCalledWith('conflict');
      expect(readDraft(1)?.html).toBe('<p>我的新内容</p>');
      expect(readDraft(1)?.baseVersion).toBe(7);
    });

    it('恢复旧草稿沿用草稿原版本，不能用刷新后的新版本覆盖别人正文', async () => {
      let serverHtml = '<p>另一标签页的新正文</p>';
      vi.mocked(updateChapterContent).mockImplementation((_id, html, opts) => {
        if (opts?.baseVersion !== 7) return Promise.reject(new ApiError(409, 'conflict', '版本冲突'));
        serverHtml = html;
        return Promise.resolve({ ok: true, saved_at: '', content_version: 8 });
      });
      const options = createOptions(serverHtml);
      const { result } = renderHook(() => useChapterSwitch(options));

      act(() => result.current.restoreDraft(1, '<p>我上次未保存的旧稿</p>', 6));
      await act(async () => {
        await result.current.debouncedSave.flush();
      });

      expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>我上次未保存的旧稿</p>', {
        keepalive: undefined, baseVersion: 6,
      });
      expect(serverHtml).toBe('<p>另一标签页的新正文</p>');
      expect(readDraft(1)?.baseVersion).toBe(6);
      expect(options.onSaveStateChange).toHaveBeenCalledWith('conflict');
    });

    it('没有版本号的旧格式草稿不能无条件覆盖服务端', async () => {
      vi.mocked(updateChapterContent).mockImplementation(() => Promise.reject(new ApiError(409, 'conflict', '版本冲突')));
      const { result } = renderHook(() => useChapterSwitch(createOptions('<p>服务端正文</p>')));

      act(() => result.current.restoreDraft(1, '<p>旧格式草稿</p>'));
      await act(async () => {
        await result.current.debouncedSave.flush();
      });

      expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>旧格式草稿</p>', {
        keepalive: undefined, baseVersion: -1,
      });
      expect(readDraft(1)?.html).toBe('<p>旧格式草稿</p>');
    });

    it('冲突提示里的「保留我的版本」丢掉令牌重发（以本地为准）', async () => {
      vi.mocked(updateChapterContent).mockImplementationOnce(() =>
        Promise.reject(new ApiError(409, 'conflict', '这一章已在别处被修改')),
      );
      const options = createOptions('<p>我的新内容</p>');
      const { result } = renderHook(() => useChapterSwitch(options));

      act(() => {
        result.current.debouncedSave(1, '<p>我的新内容</p>');
      });
      await act(async () => {
        await result.current.debouncedSave.flush();
      });

      const call = vi.mocked(toast.error).mock.calls.at(-1);
      const action = (call?.[1] as { action?: { onClick: () => void } } | undefined)?.action;
      expect(action).toBeTruthy();
      await act(async () => {
        action!.onClick();
        await Promise.resolve();
      });

      // 第二次请求不带 base_version = 服务端按无条件覆盖处理；正文仍是本地这一版
      expect(vi.mocked(updateChapterContent).mock.calls[1]).toEqual([
        1,
        '<p>我的新内容</p>',
        { keepalive: undefined, baseVersion: undefined },
      ]);
    });

    it('切章时 409：提示里重发的是被切走那一章的正文', async () => {
      vi.mocked(updateChapterContent).mockImplementation(() =>
        Promise.reject(new ApiError(409, 'conflict', '这一章已在别处被修改')),
      );
      const options = createOptions('<p>第一章最后一句</p>');
      const { result } = renderHook(() => useChapterSwitch(options));

      await act(async () => {
        await result.current.switchChapter(2);
      });

      const call = vi.mocked(toast.error).mock.calls.at(-1);
      const action = (call?.[1] as { action?: { onClick: () => void } } | undefined)?.action;
      await act(async () => {
        action!.onClick();
        await Promise.resolve();
      });

      // 若这里存的是切换后的编辑器内容，就会把第二章正文写进第一章
      expect(vi.mocked(updateChapterContent).mock.calls.at(-1)?.[0]).toBe(1);
      expect(vi.mocked(updateChapterContent).mock.calls.at(-1)?.[1]).toBe('<p>第一章最后一句</p>');
    });
  });

  // 服务端守卫：已有正文的章节不许被写空（chapters.py，reason='blank_content'）。
  // 这类失败不是网络故障，重试永远不会成功，所以提示要换、空草稿要丢。
  describe('空正文被拒（400 blank_content）', () => {
    it('说清原因、不误导成网络问题，并清掉没有内容的空草稿', async () => {
      vi.mocked(updateChapterContent).mockImplementation(() =>
        Promise.reject(
          new ApiError(400, 'BAD_REQUEST', '这一章已有正文，拒绝保存空正文（清空会丢失正文）', {
            reason: 'blank_content',
          }),
        ),
      );
      const options = createOptions('<p></p>');
      const { result } = renderHook(() => useChapterSwitch(options));

      act(() => {
        result.current.debouncedSave(1, '<p></p>');
      });
      await act(async () => {
        await result.current.debouncedSave.flush();
      });

      const call = vi.mocked(toast.error).mock.calls.at(-1);
      expect(String(call?.[0])).toContain('空正文');
      expect(JSON.stringify(call?.[1])).not.toContain('网络');
      // 空文档草稿没有可恢复的内容，留着只会反复弹「恢复草稿」横幅
      expect(readDraft(1)).toBeNull();
      // 状态仍是 error：编辑器里那份空文档确实没落库
      expect(options.onSaveStateChange).toHaveBeenCalledWith('error');
      // 空正文重发必然再被拒：只发一次
      expect(updateChapterContent).toHaveBeenCalledTimes(1);
    });
  });
});
