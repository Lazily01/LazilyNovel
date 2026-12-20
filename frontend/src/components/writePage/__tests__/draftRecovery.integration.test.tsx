import { act, fireEvent, render, screen } from '@testing-library/react';
import { useCallback, useRef, useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { EditorInstance } from 'novel';

import { updateChapterContent, type Chapter } from '../../../lib/api';
import { ApiError } from '../../../lib/api';
import DraftRecoveryBanner from '../DraftRecoveryBanner';
import { resetVersions } from '../contentVersions';
import { readDraft, writeDraft } from '../draftStore';
import { useChapterSwitch } from '../useChapterSwitch';
import { useDraftRecovery } from '../useDraftRecovery';
import type { SaveState } from '../types';

vi.mock('../../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/api')>()),
  updateChapterContent: vi.fn(() => Promise.resolve()),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), dismiss: vi.fn() } }));

const SERVER_HTML = '<p>服务端旧稿</p>';
const TYPED_HTML = '<p>断网时写的新内容</p>';

const chapter: Chapter = {
  id: 1,
  story_id: 10,
  volume_id: 1,
  chapter_number: 1,
  title: '第一章',
  novel_content: SERVER_HTML,
  content_version: 7,
  created_at: '',
  messages: [],
};

/**
 * 复刻 WritePage 里这段接线（useChapterSwitch + useDraftRecovery + 编辑器回写 + banner），
 * 用来验证"写到一半断网关页 → 重开 → 恢复"整条链路。serverContent 代表库里那版旧稿。
 */
function Harness({ serverContent = SERVER_HTML, serverVersion = 7 }: { serverContent?: string; serverVersion?: number }) {
  // 编辑器内容放 ref：真实 TipTap 实例的 getHTML() 永远读最新内容，
  // 用 useState 闭包会退化成"永远返回首次渲染那一版"，把测试要验的场景测错。
  const editorHtmlRef = useRef(serverContent);
  const [, bumpRender] = useState(0);
  const writeEditorHtml = useCallback((next: string) => {
    editorHtmlRef.current = next;
    bumpRender((n) => n + 1);
  }, []);
  const editorRef = useRef({
    getHTML: () => editorHtmlRef.current,
    getText: () => editorHtmlRef.current,
    commands: {
      setContent: (next: string) => writeEditorHtml(next),
      focus: vi.fn(),
    },
  } as unknown as EditorInstance);
  const currentIdRef = useRef(1);
  const editorContentChapterIdRef = useRef(1);
  const [saveState, setSaveState] = useState<SaveState>('saved');

  const { debouncedSave, restoreDraft } = useChapterSwitch({
    editorRef,
    currentIdRef,
    editorContentChapterIdRef,
    editorScrollRef: { current: null },
    setCurrentId: vi.fn(),
    setChapters: vi.fn(),
    chapters: [{ ...chapter, novel_content: serverContent, content_version: serverVersion }],
    onBeforeSwitch: vi.fn(),
    onDraftChange: vi.fn(),
    onCurrentChapterChange: vi.fn(),
    onSaveStateChange: setSaveState,
    externalChapterId: 1,
  });

  const handleRestoreDraft = useCallback((nextHtml: string, chapterId: number, baseVersion?: number) => {
    editorRef.current?.commands.setContent(nextHtml);
    restoreDraft(chapterId, nextHtml, baseVersion);
  }, [restoreDraft]);

  const draftRecovery = useDraftRecovery({
    chapter: { ...chapter, novel_content: serverContent },
    saveState,
    onRestore: handleRestoreDraft,
  });

  return (
    <>
      <div data-testid="editor">{editorHtmlRef.current}</div>
      <DraftRecoveryBanner
        draft={draftRecovery.draft}
        onRestore={draftRecovery.restore}
        onDiscard={draftRecovery.discard}
      />
      <button
        type="button"
        onClick={() => {
          writeEditorHtml(TYPED_HTML);
          debouncedSave(1, TYPED_HTML);
        }}
      >
        模拟输入
      </button>
      <button type="button" onClick={() => setSaveState('error')}>
        模拟保存失败
      </button>
    </>
  );
}

describe('未保存草稿的端到端恢复', () => {
  beforeEach(() => {
    localStorage.clear();
    resetVersions();
    vi.clearAllMocks();
    vi.mocked(updateChapterContent).mockImplementation(() => Promise.resolve({ ok: true, saved_at: '' }));
  });

  it('断网写稿→关页→重开→恢复→保存成功，草稿不丢也不重复提示', async () => {
    vi.useFakeTimers();
    try {
      // ① 首次打开：无草稿，不提示
      const first = render(<Harness />);
      expect(screen.queryByText(/未保存/)).toBeNull();
      first.unmount();

      // ② 离线写一段：自动保存失败 → 内容落到本地草稿
      vi.mocked(updateChapterContent).mockImplementation(() => Promise.reject(new Error('offline')));
      const offline = render(<Harness />);
      fireEvent.click(screen.getByText('模拟输入'));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1500);
      });
      offline.unmount(); // 关页：unmount 会再 flush 一次，仍然失败
      expect(readDraft(1)?.html).toBe(TYPED_HTML);
      expect(readDraft(1)?.baseVersion).toBe(7);

      // ③ 重新打开：编辑器里是服务端旧稿，同时提示有未保存内容
      const reopened = render(<Harness />);
      expect(screen.getByText(/未保存/)).toBeTruthy();
      expect(screen.getByTestId('editor').textContent).toBe(SERVER_HTML);

      // ④ 点"恢复"：内容写回编辑器
      vi.mocked(updateChapterContent).mockImplementation(() => Promise.resolve({ ok: true, saved_at: '' }));
      fireEvent.click(screen.getByText('恢复'));
      expect(screen.getByTestId('editor').textContent).toBe(TYPED_HTML);

      // ⑤ 这次保存成功 → 草稿才被清掉、提示消失
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1500);
      });
      expect(updateChapterContent).toHaveBeenCalledWith(1, TYPED_HTML, { keepalive: undefined, baseVersion: 7 });
      expect(readDraft(1)).toBeNull();
      expect(screen.queryByText(/未保存/)).toBeNull();
      reopened.unmount();

      // ⑥ 再开一次：本地草稿已清、内容已落库，不再打扰
      render(<Harness />);
      expect(screen.queryByText(/未保存/)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('恢复旧稿时服务端已更新：不能静默覆盖，必须进入冲突确认', async () => {
    vi.useFakeTimers();
    try {
      writeDraft(1, '<p>我的旧草稿</p>', 7);
      let serverContent = '<p>另一标签页新写的正文</p>';
      vi.mocked(updateChapterContent).mockImplementation((_id, html, opts) => {
        if (opts?.baseVersion !== 8) return Promise.reject(new ApiError(409, 'conflict', '版本冲突'));
        serverContent = html;
        return Promise.resolve({ ok: true, saved_at: '', content_version: 9 });
      });

      render(<Harness serverContent={serverContent} serverVersion={8} />);
      fireEvent.click(screen.getByText('恢复'));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1500);
      });

      expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>我的旧草稿</p>', {
        keepalive: undefined, baseVersion: 7,
      });
      expect(serverContent).toBe('<p>另一标签页新写的正文</p>');
      expect(readDraft(1)?.html).toBe('<p>我的旧草稿</p>');
      expect(readDraft(1)?.baseVersion).toBe(7);
    } finally {
      vi.useRealTimers();
    }
  });

  it('服务端落库版本已含草稿内容时不提示（说明其实存上了）', () => {
    writeDraft(1, TYPED_HTML);

    const stale = render(<Harness serverContent={SERVER_HTML} />);
    expect(stale.getByText(/未保存/)).toBeTruthy();
    stale.unmount();

    const upToDate = render(<Harness serverContent={TYPED_HTML} />);
    expect(upToDate.queryByText(/未保存/)).toBeNull();
  });

  it('丢弃草稿后重开不再提示', async () => {
    vi.useFakeTimers();
    try {
      // 先造一份"服务端没收到"的草稿
      vi.mocked(updateChapterContent).mockImplementation(() => Promise.reject(new Error('offline')));
      const offline = render(<Harness />);
      fireEvent.click(screen.getByText('模拟输入'));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1500);
      });
      offline.unmount();
      expect(readDraft(1)).not.toBeNull();

      const reopened = render(<Harness />);
      fireEvent.click(screen.getByText('丢弃'));
      expect(readDraft(1)).toBeNull();
      reopened.unmount();

      render(<Harness />);
      expect(screen.queryByText(/未保存/)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
