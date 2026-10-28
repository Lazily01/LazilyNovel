import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import RestoreBackupDialog from '../RestoreBackupDialog';
import { importStoryPackage } from '../../lib/api/importExport';
import type { Story } from '../../lib/api';

vi.mock('../../lib/api/importExport', () => ({ importStoryPackage: vi.fn() }));
beforeEach(() => vi.clearAllMocks());

it('restores a selected ZIP as a new story through the real import API boundary', async () => {
  const story = { id: 12, title: '恢复的作品' } as Story;
  vi.mocked(importStoryPackage).mockResolvedValue(story);
  const onRestored = vi.fn(); const onClose = vi.fn();
  render(<RestoreBackupDialog onRestored={onRestored} onClose={onClose} />);
  const file = new File(['backup'], '作品.zip', { type: 'application/zip' });
  await userEvent.upload(screen.getByLabelText('作品备份包'), file);
  await userEvent.click(screen.getByRole('button', { name: '恢复为新作品' }));
  await waitFor(() => expect(onRestored).toHaveBeenCalledWith(story));
  expect(importStoryPackage).toHaveBeenCalledWith(file, expect.any(Function));
  expect(onClose).toHaveBeenCalledOnce();
});

it('keeps the chosen file and offers retry after a failed restore', async () => {
  vi.mocked(importStoryPackage).mockRejectedValue(new Error('备份清单格式无效'));
  render(<RestoreBackupDialog onRestored={vi.fn()} onClose={vi.fn()} />);
  const file = new File(['backup'], '作品.zip', { type: 'application/zip' });
  await userEvent.upload(screen.getByLabelText('作品备份包'), file);
  await userEvent.click(screen.getByRole('button', { name: '恢复为新作品' }));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('备份清单格式无效'));
  expect((screen.getByLabelText('作品备份包') as HTMLInputElement).files?.[0]).toBe(file);
  expect(screen.getByRole('button', { name: '恢复为新作品' })).toBeEnabled();
});

it('rejects a non-ZIP selection before uploading', async () => {
  render(<RestoreBackupDialog onRestored={vi.fn()} onClose={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('作品备份包'), { target: { files: [new File(['text'], '稿件.txt')] } });
  await userEvent.click(screen.getByRole('button', { name: '恢复为新作品' }));
  expect(importStoryPackage).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent('ZIP');
});

it('explains when a large local restore is still processing', async () => {
  vi.useFakeTimers();
  let resolve!: (story: Story) => void;
  vi.mocked(importStoryPackage).mockImplementation(() => new Promise((done) => { resolve = done; }));
  try {
    render(<RestoreBackupDialog onRestored={vi.fn()} onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('作品备份包'), { target: { files: [new File(['zip'], 'book.zip')] } });
    fireEvent.click(screen.getByRole('button', { name: '恢复为新作品' }));
    await act(async () => { vi.advanceTimersByTime(15_000); });
    expect(screen.getByRole('status')).toHaveTextContent('作品较大，仍在恢复中');
    await act(async () => { resolve({ id:12,title:'恢复的作品' } as Story); });
  } finally {
    vi.useRealTimers();
  }
});
