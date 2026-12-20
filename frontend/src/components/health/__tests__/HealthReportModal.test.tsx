import { describe, expect, it, vi, beforeEach } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { getHealthReport, type HealthReport } from '../../../lib/api/health';
import HealthReportModal from '../HealthReportModal';
vi.mock('../../../lib/api/health', () => ({ getHealthReport: vi.fn() }));
const getReport = vi.mocked(getHealthReport);
const empty: HealthReport = { foreshadowing: [], characters: [], chapters: [], gaps: [], summary: { red: 0, yellow: 0, green: 0, total: 0, written: 0, target_words: 2000 } };
beforeEach(() => vi.resetAllMocks());
describe('HealthReportModal', () => {
  it('does not show an empty manuscript or request failure as a successful check', async () => {
    getReport.mockRejectedValueOnce(new Error('网络断开')).mockResolvedValueOnce(empty);
    render(<HealthReportModal open storyId={1} onClose={vi.fn()} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('这次检查没有完成');
    expect(screen.queryByText('本次检查未发现预警')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '重新检查' }));
    await screen.findByText('先有正文，再做检查');
    expect(screen.queryByText('本次检查未发现预警')).not.toBeInTheDocument();
  });
  it('ignores a late response belonging to the previous story', async () => {
    let oldResolve!: (value: HealthReport) => void;
    getReport.mockReturnValueOnce(new Promise((r) => { oldResolve = r; })).mockResolvedValueOnce(empty);
    const view = render(<HealthReportModal open storyId={1} onClose={vi.fn()} />);
    view.rerender(<HealthReportModal open storyId={2} onClose={vi.fn()} />);
    await screen.findByText('先有正文，再做检查');
    await act(async () => oldResolve({ ...empty, summary: { ...empty.summary, written: 3, red: 99 } }));
    expect(screen.getByText('先有正文，再做检查')).toBeInTheDocument();
    expect(screen.queryByText('99')).not.toBeInTheDocument();
  });
});
