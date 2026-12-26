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

it('reviews chapter excerpts, separates drafts and allows undo without saving', async () => {
  const user = userEvent.setup();
  const evidence = [
    { number: 1, title: '初遇', key: '苏晴', times: 1, context: '夜深了。苏晴' + '向前走。'.repeat(25) + '到了。' },
    { number: 2, title: '归途', key: '苏晴', times: 2, context: '苏晴回过头，有人喊苏晴。' },
  ];
  getReport.mockResolvedValueOnce({
    ...empty, summary: { ...empty.summary, written: 2, total: 1, yellow: 1 },
    characters: [{ name: '医生苏晴', candidate: '苏晴', level: 'yellow', label: '可能使用了简称', evidence }],
    drafts: [{ number: 3, title: '再见', chars: 3, evidence: [{ number: 3, title: '再见', context: '123', key: '', times: 0 }] }],
  });
  render(<HealthReportModal open storyId={1} storyTitle="旧事" onClose={vi.fn()} />);
  await screen.findByText('正文里有 3 处“苏晴”');
  await user.click(screen.getByText('查看上下文'));
  expect(screen.getByText(/到了。/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '第 2 章 · 2 次' }));
  expect(screen.getByText(/回过头/)).toBeInTheDocument();
  await user.click(screen.getByText('标记已核对'));
  await user.click(screen.getByRole('button', { name: /已核对.*1/ }));
  await user.click(screen.getByText('撤销标记'));
  expect(screen.getByText('0 项已核对')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('检查范围'), 'drafts');
  expect(screen.getByText('123')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('检查范围'), 'written');
  expect(screen.queryByText('123')).not.toBeInTheDocument();
  expect(getReport).toHaveBeenCalledTimes(1);
});
