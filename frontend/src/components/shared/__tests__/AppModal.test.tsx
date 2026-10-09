import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import AppModal from '../AppModal';

function Stack() {
  const [outer, setOuter] = useState(false);
  const [inner, setInner] = useState(false);
  return <><button onClick={() => setOuter(true)}>打开外层</button>{outer && <AppModal title="外层" onClose={() => setOuter(false)}><button onClick={() => setInner(true)}>打开内层</button>{inner && <AppModal title="内层" onClose={() => setInner(false)}><input aria-label="内层输入" /><button>最后一个按钮</button></AppModal>}</AppModal>}</>;
}

describe('AppModal interaction', () => {
  it('Escape closes only the top dialog and restores focus through nested dialogs', async () => {
    const user = userEvent.setup();
    render(<Stack />);
    const opener = screen.getByRole('button', { name: '打开外层' });
    await user.click(opener);
    const innerOpener = screen.getByRole('button', { name: '打开内层' });
    await user.click(innerOpener);
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '内层' })).not.toBeInTheDocument());
    expect(screen.getByRole('dialog', { name: '外层' })).toBeInTheDocument();
    expect(innerOpener).toHaveFocus();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(opener).toHaveFocus();
  });

  it('keeps Tab focus in the dialog', async () => {
    const user = userEvent.setup();
    render(<Stack />);
    await user.click(screen.getByRole('button', { name: '打开外层' }));
    await user.tab({ shift: true });
    expect(screen.getByRole('button', { name: '打开内层' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: '关闭' })).toHaveFocus();
  });

  it('does not close after a drag starts inside, and closes once for repeated mask clicks', async () => {
    const onClose = vi.fn();
    render(<AppModal title="稿件" onClose={onClose}><textarea aria-label="稿件内容" /></AppModal>);
    const mask = document.querySelector('.app-modal-mask')!;
    fireEvent.mouseDown(screen.getByRole('textbox'));
    fireEvent.mouseUp(mask);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.mouseDown(mask); fireEvent.mouseUp(mask);
    fireEvent.mouseDown(mask); fireEvent.mouseUp(mask);
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  });

  it('blocks Escape and mask dismissal while a protected operation runs', async () => {
    const onClose = vi.fn();
    render(<AppModal title="导入中" closeDisabled onClose={onClose}>导入中</AppModal>);
    await userEvent.keyboard('{Escape}');
    const mask = document.querySelector('.app-modal-mask')!;
    fireEvent.mouseDown(mask); fireEvent.mouseUp(mask);
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: '关闭' })).toBeDisabled();
  });
});
