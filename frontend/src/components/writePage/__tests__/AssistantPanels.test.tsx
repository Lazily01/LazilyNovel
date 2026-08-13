import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { RightAssistant } from '../AssistantPanels';

vi.mock('../../GraphOverlay', () => ({
  default: ({ open }: { open: boolean }) => (
    open ? <div role="dialog" aria-label="关系网络视图" /> : null
  ),
}));

vi.mock('../AssistantChatPanel', () => ({
  default: () => <div data-testid="chat-panel" />,
}));

vi.mock('../../../lib/api/stories', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/api/stories')>();
  return {
    ...actual,
    getGraphStatus: vi.fn().mockResolvedValue({
      built: true, character_count: 5, foreshadowing_count: 2,
      total_entities: 10, edge_count: 8, synced_chapter_numbers: [1, 2, 3],
    }),
    getWritingContext: vi.fn().mockResolvedValue({
      chapter_id: 1, chapter_title: '测试', recent_chapters: [], current_characters: [], pending_foreshadowing: [],
    }),
    listForeshadowing: vi.fn().mockResolvedValue({ foreshadowing: [] }),
    listAnalysisResults: vi.fn().mockResolvedValue({ results: [] }),
    getCharacterPresence: vi.fn().mockResolvedValue({ characters: [], current_chapter: null }),
    consistencyCheck: vi.fn().mockResolvedValue({ findings: [], can_check: true }),
  };
});

const baseProps = {
  collapsed: false,
  onToggle: vi.fn(),
  storyId: 1,
  storyTitle: '测试作品',
  getChapterContent: () => '',
};

describe('RightAssistant', () => {
  it('shows analysis tab by default with memory dashboard', () => {
    render(<RightAssistant {...baseProps} />);
    expect(screen.getByText('作品记忆')).toBeInTheDocument();
  });

  it('renders relationship network button in dashboard', async () => {
    render(<RightAssistant {...baseProps} />);
    // MemoryDashboard renders the tool buttons including 关系网络
    const label = await screen.findByText('关系网络');
    expect(label).toBeInTheDocument();
    const btn = label.closest('button');
    expect(btn).not.toBeNull();
  });

  it('switches to chat tab', () => {
    render(<RightAssistant {...baseProps} />);
    const chatTab = screen.getByText('AI 对话');
    fireEvent.click(chatTab);
    expect(screen.getByTestId('chat-panel')).toBeInTheDocument();
  });
});
