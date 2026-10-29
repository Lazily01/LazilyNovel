import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { RightAssistant } from '../AssistantPanels';
import { resetAssistantStore, useAssistantStore } from '../assistantStore';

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
    getCharacterPresence: vi.fn().mockResolvedValue({ characters: [], current_chapter: null }),
  };
});

const baseProps = {
  collapsed: false,
  onToggle: vi.fn(),
};

describe('RightAssistant', () => {
  beforeEach(() => {
    resetAssistantStore();
    useAssistantStore.getState().setSession({ storyId: 1, getChapterContent: () => '' });
  });

  it('renders all assistant tabs and opens chat by default', () => {
    render(<RightAssistant {...baseProps} />);
    expect(screen.getByRole('tab', { name: '对话' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: '作品记忆' })).toHaveAttribute('aria-selected', 'false');
  });

  it('does not render thinking-time tools in the write panel', async () => {
    render(<RightAssistant {...baseProps} />);
    // 大纲偏离/时间线/情节脑图/关系网络 已统一收进设定页，写时面板不再提供入口
    await screen.findByRole('tab', { name: '作品记忆' });
    expect(screen.queryByText('更多分析')).not.toBeInTheDocument();
    expect(screen.queryByText('大纲偏离')).not.toBeInTheDocument();
    expect(screen.queryByText('关系网络')).not.toBeInTheDocument();
  });

  it('keeps chat mounted while switching tabs', () => {
    render(<RightAssistant {...baseProps} />);
    const chatTab = screen.getByRole('tab', { name: '对话' });
    const memoryTab = screen.getByRole('tab', { name: '作品记忆' });
    fireEvent.click(memoryTab);
    expect(memoryTab).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('chat-panel')).toBeInTheDocument();
    fireEvent.click(chatTab);
    expect(chatTab).toHaveAttribute('aria-selected', 'true');
  });
});
