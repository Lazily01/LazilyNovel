import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { getGraphStatus } from '../../../lib/api/stories';
import GraphStatusBar from '../GraphStatusBar';

vi.mock('../../../lib/api/stories', () => ({
  buildChapterGraph: vi.fn(),
  buildStoryGraph: vi.fn(),
  buildVolumeGraph: vi.fn(),
  cancelGraphBuild: vi.fn(),
  getGraphStatus: vi.fn(),
  getTaskStatus: vi.fn(),
}));

const getGraphStatusMock = vi.mocked(getGraphStatus);

describe('GraphStatusBar relationship network entry', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows the entry when story memory contains entities', async () => {
    const onOpenGraph = vi.fn();
    getGraphStatusMock.mockResolvedValue({
      built: true,
      character_count: 3,
      foreshadowing_count: 2,
      total_entities: 5,
      edge_count: 4,
      synced_chapter_numbers: [1, 2],
    });

    render(<GraphStatusBar storyId={1} onOpenGraph={onOpenGraph} />);

    await screen.findByText('作品记忆已同步');
    fireEvent.click(screen.getByRole('button', { name: '关系网络' }));
    expect(onOpenGraph).toHaveBeenCalledOnce();
  });

  it('hides the entry until story memory has data', async () => {
    getGraphStatusMock.mockResolvedValue({
      built: false,
      character_count: 0,
      foreshadowing_count: 0,
      total_entities: 0,
      edge_count: 0,
      synced_chapter_numbers: [],
    });

    render(<GraphStatusBar storyId={1} onOpenGraph={vi.fn()} />);

    await screen.findByText('作品记忆待同步');
    expect(screen.queryByRole('button', { name: '关系网络' })).not.toBeInTheDocument();
  });
});
