import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ConfirmDialog from '../ConfirmDialog';

describe('ConfirmDialog', () => {
  it('renders nothing when closed', () => {
    const { container } = render(
      <ConfirmDialog open={false} message="test" onConfirm={vi.fn()} onCancel={vi.fn()} />,
    );
    expect(container.innerHTML).toBe('');
  });

  it('renders dialog when open', () => {
    render(
      <ConfirmDialog open message="确定删除吗？" onConfirm={vi.fn()} onCancel={vi.fn()} />,
    );
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText('确定删除吗？')).toBeInTheDocument();
  });

  it('shows default title', () => {
    render(
      <ConfirmDialog open message="test" onConfirm={vi.fn()} onCancel={vi.fn()} />,
    );
    expect(screen.getByText('请确认')).toBeInTheDocument();
  });

  it('shows custom title', () => {
    render(
      <ConfirmDialog open title="删除角色" message="test" onConfirm={vi.fn()} onCancel={vi.fn()} />,
    );
    expect(screen.getByText('删除角色')).toBeInTheDocument();
  });

  it('calls onConfirm when confirm button clicked', async () => {
    const onConfirm = vi.fn();
    render(
      <ConfirmDialog open message="test" onConfirm={onConfirm} onCancel={vi.fn()} />,
    );
    await userEvent.click(screen.getByText('确定'));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it('calls onCancel when cancel button clicked', async () => {
    const onCancel = vi.fn();
    render(
      <ConfirmDialog open message="test" onConfirm={vi.fn()} onCancel={onCancel} />,
    );
    await userEvent.click(screen.getByText('取消'));
    expect(onCancel).toHaveBeenCalledOnce();
  });

  it('calls onCancel on Escape key', async () => {
    const onCancel = vi.fn();
    render(
      <ConfirmDialog open message="test" onConfirm={vi.fn()} onCancel={onCancel} />,
    );
    fireEvent.keyDown(window, { key: 'Escape' });
    // AppModal 带 180ms 退场动画，实际 onCancel 在动画触发后调用
    await waitFor(() => expect(onCancel).toHaveBeenCalledOnce());
  });

  it('calls onConfirm on Enter key', () => {
    const onConfirm = vi.fn();
    render(
      <ConfirmDialog open message="test" onConfirm={onConfirm} onCancel={vi.fn()} />,
    );
    fireEvent.keyDown(window, { key: 'Enter' });
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it('uses danger styling when danger=true', () => {
    render(
      <ConfirmDialog open danger message="test" onConfirm={vi.fn()} onCancel={vi.fn()} />,
    );
    const button = screen.getByText('确定');
    expect(button.className).toContain('rose');
  });

  it('uses default styling when danger=false', () => {
    render(
      <ConfirmDialog open message="test" onConfirm={vi.fn()} onCancel={vi.fn()} />,
    );
    const button = screen.getByText('确定');
    expect(button.className).toContain('emerald');
  });
});