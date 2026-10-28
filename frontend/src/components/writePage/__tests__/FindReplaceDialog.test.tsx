import { describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import FindReplaceDialog from '../FindReplaceDialog';

function makeEditor() {
  return new Editor({ extensions: [StarterKit], content: '<p>甲乙</p><p>目<strong>标</strong>在这里</p><p>目标又出现</p>' });
}

describe('FindReplaceDialog', () => {
  it.each(['<b>阿明</b> & 同伴', ''])('replaces with literal text, including an empty replacement (%s)', async (replacement) => {
    const editor = new Editor({ extensions: [StarterKit], content: '<p>目标和目标</p>' });
    const view = render(<FindReplaceDialog open editor={editor} onClose={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: '替换' }));
    await userEvent.type(screen.getByRole('textbox', { name: '查找内容：' }), '目标');
    if (replacement) await userEvent.type(screen.getByRole('textbox', { name: '替换为：' }), replacement);
    await userEvent.click(screen.getByRole('button', { name: '全部替换' }));
    expect(editor.getText()).toBe(`${replacement}和${replacement}`);
    expect(editor.getHTML()).not.toContain('<strong>');
    view.unmount(); editor.destroy();
  });
  it('locates later paragraphs using real document positions, including text across marks', async () => {
    const editor = makeEditor();
    const setTextSelection = vi.fn();
    const chain = { focus: () => chain, setTextSelection: (range: unknown) => { setTextSelection(range); return chain; }, scrollIntoView: () => chain, run: () => true };
    vi.spyOn(editor, 'chain').mockReturnValue(chain as ReturnType<Editor['chain']>);
    const view = render(<FindReplaceDialog open editor={editor} onClose={vi.fn()} />);
    await userEvent.type(screen.getByRole('textbox', { name: '查找内容：' }), '目标');
    await userEvent.click(screen.getByRole('button', { name: '查找' }));
    expect(setTextSelection).toHaveBeenLastCalledWith({ from: 5, to: 7 });
    await userEvent.click(screen.getByRole('button', { name: '下一处' }));
    expect(setTextSelection).toHaveBeenLastCalledWith({ from: 12, to: 14 });
    view.unmount(); editor.destroy();
  });

  it('stays modeless while the manuscript changes and refreshes its match count', async () => {
    const editor = makeEditor(); const onClose = vi.fn();
    const view = render(<><button>正文操作</button><FindReplaceDialog open editor={editor} onClose={onClose} /></>);
    await userEvent.type(screen.getByRole('textbox', { name: '查找内容：' }), '目标');
    expect(screen.getByText('2', { exact: true })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '正文操作' }));
    expect(screen.getByRole('button', { name: '正文操作' })).toHaveFocus();
    expect(onClose).not.toHaveBeenCalled();
    act(() => { editor.commands.setContent('<p>目标只剩一次</p>', true); });
    await waitFor(() => expect(screen.getByText('1', { exact: true })).toBeInTheDocument());
    view.unmount(); editor.destroy();
  });
});
