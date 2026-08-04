import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { RightAssistant } from '../AssistantPanels';

vi.mock('../GraphStatusBar', () => ({
  default: ({ onOpenGraph }: { onOpenGraph: () => void }) => (
    <button onClick={onOpenGraph}>关系网络</button>
  ),
}));

vi.mock('../../GraphOverlay', () => ({
  default: ({ open }: { open: boolean }) => (
    open ? <div role="dialog" aria-label="关系网络视图" /> : null
  ),
}));

vi.mock('../../../lib/api/stories', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/api/stories')>();
  return {
    ...actual,
    listAnalysisResults: vi.fn().mockResolvedValue({ results: [] }),
    listGraphEntities: vi.fn().mockResolvedValue({}),
  };
});

const baseProps = {
  collapsed: false,
  onToggle: vi.fn(),
  storyId: 1,
  storyTitle: '测试作品',
  getChapterContent: () => '',
};

describe('RightAssistant actions', () => {
  it('keeps story-memory actions out of the AI chat footer', () => {
    render(<RightAssistant {...baseProps} />);

    expect(screen.queryByText('添加写作笔记')).not.toBeInTheDocument();
  });

  it('opens the relationship network from the analysis tab', () => {
    render(<RightAssistant {...baseProps} />);

    fireEvent.click(screen.getByRole('button', { name: '分析' }));
    fireEvent.click(screen.getByRole('button', { name: '关系网络' }));

    expect(screen.getByRole('dialog', { name: '关系网络视图' })).toBeInTheDocument();
  });

  it('shows the real-time analysis toggle', () => {
    render(<RightAssistant {...baseProps} />);

    expect(screen.getByRole('button', { name: /实时/ })).toBeInTheDocument();
  });

  it('shows only the content for the selected assistant tab', () => {
    render(<RightAssistant {...baseProps} />);

    expect(screen.queryByRole('button', { name: /一致性检查/ })).not.toBeInTheDocument();
    expect(screen.getByRole('textbox')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '分析' }));

    expect(screen.getByRole('button', { name: /一致性检查/ })).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'AI 对话' }));

    expect(screen.queryByRole('button', { name: /一致性检查/ })).not.toBeInTheDocument();
    expect(screen.getByRole('textbox')).toBeInTheDocument();
  });
});
