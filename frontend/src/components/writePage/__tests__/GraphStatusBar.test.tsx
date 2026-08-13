import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { buildVolumeGraph, getGraphStatus } from '../../../lib/api/stories';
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
const buildVolumeGraphMock = vi.mocked(buildVolumeGraph);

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

  it('syncs the volume selected by the user', async () => {
    getGraphStatusMock.mockResolvedValue({
      built: true,
      character_count: 1,
      foreshadowing_count: 0,
      total_entities: 1,
      edge_count: 0,
      synced_chapter_numbers: [],
    });
    buildVolumeGraphMock.mockResolvedValue({ task_id: 'task-volume-2', status: 'processing' });

    render(
      <GraphStatusBar
        storyId={7}
        currentVolumeId={1}
        volumes={[
          { id: 1, story_id: 7, volume_number: 1, title: '开端', created_at: '' },
          { id: 2, story_id: 7, volume_number: 2, title: '转折', created_at: '' },
        ]}
      />,
    );

    await screen.findByText('作品记忆已同步');
    fireEvent.click(screen.getByRole('button', { name: /更新/ }));
    fireEvent.change(screen.getByRole('combobox', { name: '选择同步卷' }), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: /同步选择的卷/ }));

    expect(buildVolumeGraphMock).toHaveBeenCalledWith(7, 2, 1);
  });
});
