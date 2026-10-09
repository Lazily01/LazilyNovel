import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MemoryUpgradePanel from '../MemoryUpgradePanel';
import { getMemoryUpgradePlan, startMemoryUpgrade, listMemoryRevisions, getMemoryRevision } from '../../../lib/api/graph';

vi.mock('../../../lib/api/graph', async (original) => ({
  ...await original<typeof import('../../../lib/api/graph')>(),
  getMemoryUpgradePlan: vi.fn(), startMemoryUpgrade: vi.fn(), listMemoryRevisions: vi.fn(), getMemoryRevision: vi.fn(),
}));

describe('旧记忆升级与恢复', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getMemoryUpgradePlan).mockResolvedValue({ upgrade_count: 2, active_task: null,
      chapters: [{ chapter_id: 30, chapter_number: 3, title: '本章', status: 'legacy', needs_upgrade: true, source_digest: 'a'.repeat(64) }] });
  });

  it('只升级当前选中的旧版章节，不扩大为全书付费提取', async () => {
    vi.mocked(startMemoryUpgrade).mockResolvedValue({ started: false, total: 0, message: '已是新版' });
    render(<MemoryUpgradePanel storyId={1} chapterId={30} chapterNumber={3} status="legacy" onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: '查看升级' }));
    await screen.findByText('本书有 2 章需要升级。');
    fireEvent.click(screen.getByRole('button', { name: '开始升级' }));
    await waitFor(() => expect(startMemoryUpgrade).toHaveBeenCalledWith(1, [30]));
  });

  it('付费候选可查看，但不能恢复为已确认记忆', async () => {
    vi.mocked(listMemoryRevisions).mockResolvedValue({ revisions: [{ id: 7, kind: 'candidate',
      source_digest: 'a'.repeat(64), created_at: '2026-10-04T00:00:00Z' }] });
    vi.mocked(getMemoryRevision).mockResolvedValue({ kind: 'candidate', source_digest: 'a'.repeat(64),
      snapshot_json: { fact_json: { characters: [{ name: '宁安', appearance: '尚待复核' }] } } });
    render(<MemoryUpgradePanel storyId={1} chapterId={30} chapterNumber={3} sourceDigest={'a'.repeat(64)} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: '历史与恢复' }));
    fireEvent.click(await screen.findByRole('button', { name: /待复核候选/ }));
    await screen.findByText('尚待复核', { exact: false });
    expect(screen.getByRole('button', { name: '恢复此版本' })).toBeDisabled();
    expect(screen.getByText('这个候选尚未通过完整复核。请继续升级，复用已付费提取。')).toBeInTheDocument();
  });
});
